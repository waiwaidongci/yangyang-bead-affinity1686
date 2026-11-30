"""In-memory stand-ins for the card persistence layer and shared services.

The real SQL is exercised by migration review and the deployed Postgres; here we
verify the service orchestration (ordering, idempotency, damage re-planning,
read-back) against the same model-function call surface, without a database.
"""
from contextlib import contextmanager
from datetime import datetime, timezone
from uuid import uuid4

import src.services.cards as service
from src.domain import cards as allocation
from src.enums import Verdict


class MemoryCardsStore:
    def __init__(self, run, review_verdict=Verdict.APPROVE):
        self.run = run
        self.review_verdict = review_verdict
        self.beads = {}          # (run_id, bead_id) -> row
        self.claims = {}         # (run_id, station) -> claim
        self.claim_by_id = {}
        self.lines = {}          # claim_id -> {group_id: line}
        self.damage = {}         # (run_id, bead_id) -> row
        self.next_seq = 0
        self.audit = []

    # -- models.cards replacements -------------------------------------------
    def ensure_pool(self, conn, run_id, rows):
        if any(key[0] == run_id for key in self.beads):
            return False
        for row in rows:
            self.beads[(run_id, row["bead_id"])] = {**row, "status": "available"}
        return True

    def list_beads(self, conn, run_id):
        return [dict(row) for key, row in self.beads.items() if key[0] == run_id]

    def get_claim(self, conn, run_id, station, lock=False):
        return self.claims.get((run_id, station))

    def list_claims(self, conn, run_id, lock=False):
        return sorted((c for c in self.claims.values() if c["run_id"] == run_id),
                      key=lambda c: c["confirmation_seq"])

    def create_claim(self, conn, run_id, station, actor_id, request_key):
        if request_key is not None:
            for claim in self.claims.values():
                if claim["created_by"] == actor_id and claim["request_key"] == request_key:
                    return None
        self.next_seq += 1
        now = datetime.now(timezone.utc)
        claim = {"id": uuid4(), "run_id": run_id, "station": station,
                 "request_key": request_key, "confirmation_seq": self.next_seq,
                 "status": "open", "created_by": actor_id,
                 "created_at": now, "updated_at": now}
        self.claims[(run_id, station)] = claim
        self.claim_by_id[claim["id"]] = claim
        self.lines[claim["id"]] = {}
        return claim

    def get_claim_by_key(self, conn, actor_id, request_key):
        if request_key is None:
            return None
        for claim in self.claims.values():
            if claim["created_by"] == actor_id and claim["request_key"] == request_key:
                return claim
        return None

    def list_lines(self, conn, claim_id):
        return [dict(line) for line in self.lines[claim_id].values()]

    def replace_lines(self, conn, claim_id, run_id, lines):
        self.lines[claim_id] = {line["group_id"]: dict(line) for line in lines}

    def update_claim_status(self, conn, claim_id, status):
        self.claim_by_id[claim_id]["status"] = status
        self.claim_by_id[claim_id]["updated_at"] = datetime.now(timezone.utc)

    def sync_bead_statuses(self, conn, run_id):
        used = {line["bead_id"] for cid, group_lines in self.lines.items()
                for line in group_lines.values() if line["bead_id"]}
        for key, bead in self.beads.items():
            if key[0] != run_id or not bead["eligible"]:
                continue
            if bead["status"] == allocation.DAMAGED:
                continue
            bead["status"] = "issued" if bead["bead_id"] in used else "available"

    def get_bead(self, conn, run_id, bead_id, lock=False):
        return self.beads.get((run_id, bead_id))

    def mark_damaged(self, conn, run_id, bead_id):
        self.beads[(run_id, bead_id)]["status"] = allocation.DAMAGED

    def record_damage(self, conn, run_id, bead_id, actor_id, note):
        key = (run_id, bead_id)
        if key in self.damage:
            return None
        record = {"id": len(self.damage) + 1, "bead_id": bead_id, "note": note,
                  "reporter": "analyst"}
        self.damage[key] = record
        return record

    def list_damage(self, conn, run_id):
        return [dict(row) for key, row in self.damage.items() if key[0] == run_id]


class FakeConn:
    def execute(self, *args, **kwargs):
        # Advisory lock and any passthrough SQL are no-ops in the memory harness.
        return self

    def executemany(self, *args, **kwargs):
        return self

    def fetchone(self):
        return None

    def fetchall(self):
        return []


class FakePool:
    @contextmanager
    def connection(self):
        yield FakeConn()


def install(monkeypatch, run, review_verdict=Verdict.APPROVE):
    store = MemoryCardsStore(run, review_verdict)
    fake_pool = FakePool()
    monkeypatch.setattr(service, "pool", fake_pool)
    monkeypatch.setattr(service, "cards", store)
    monkeypatch.setattr(service, "runs", type("R", (), {
        "retrieve": staticmethod(lambda conn, run_id: run),
    }))
    monkeypatch.setattr(service, "reviews", type("V", (), {
        "retrieve": staticmethod(
            lambda conn, run_id: {"verdict": review_verdict} if review_verdict else None),
    }))
    monkeypatch.setattr(service.audit, "record",
                        lambda conn, actor, action, resource, details: store.audit.append((action, details)))
    return store
