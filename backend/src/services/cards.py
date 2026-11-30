"""Color-card kit issuance: approval gate, allocation, damage handling, read-back."""
from src.database import pool
from src.domain import cards as allocation
from src.domain.split import training_mask
from src.enums import Verdict
from src.errors import Problem
from src.models import audit, cards, reviews, runs


def _lock_run_cards(conn, run_id):
    # Serialize concurrent claims/damage on the same run without blocking other runs.
    conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (str(run_id),))


def _approved_run(conn, run_id):
    run = runs.retrieve(conn, run_id)
    if run is None:
        raise Problem(404, "run_missing", "Run was not found.")
    review = reviews.retrieve(conn, run_id)
    if review is None or review["verdict"] != Verdict.APPROVE:
        raise Problem(409, "release_not_approved", "Color cards require an approved run.")
    return run


def _tolerance(run):
    return float(run["report"]["diagnostics"]["reserve_new_card_at"])


def _groups(run):
    return [swatch["id"] for swatch in run["report"]["diagnostics"]["swatches"]]


def _pool_rows(run):
    """Derive the card bead pool from the approved artifact and fixed split."""
    report = run["report"]
    tolerance = float(report["diagnostics"]["reserve_new_card_at"])
    records = report["artifact"]["records"]
    is_training = training_mask([record["id"] for record in records])
    rows = []
    for record, training in zip(records, is_training):
        distance = float(record["swatch_distance"])
        rows.append({
            "bead_id": record["id"],
            "group_id": record["exemplar_id"],
            "swatch_distance": distance,
            "is_training": bool(training),
            "eligible": bool(training and distance <= tolerance),
        })
    return rows


def _apply_allocation(conn, run_id, groups, tolerance):
    claim_rows = cards.list_claims(conn, run_id, lock=True)
    beads = cards.list_beads(conn, run_id)
    claim_inputs = []
    for claim in claim_rows:
        existing = {line["group_id"]: line["bead_id"] for line in cards.list_lines(conn, claim["id"])
                    if line["bead_id"] is not None}
        claim_inputs.append({"claim_id": claim["id"],
                             "confirmation_seq": claim["confirmation_seq"],
                             "lines": existing})
    planned = allocation.reallocate(groups, beads, claim_inputs)
    for claim in claim_rows:
        result = planned[claim["id"]]
        cards.replace_lines(conn, claim["id"], run_id, result["lines"])
        cards.update_claim_status(conn, claim["id"], result["status"])
    cards.sync_bead_statuses(conn, run_id)


def _kits_view(conn, run_id, run):
    tolerance = _tolerance(run)
    claim_rows = cards.list_claims(conn, run_id)
    stations = []
    for claim in claim_rows:
        lines = cards.list_lines(conn, claim["id"])
        stations.append({
            "claim_id": claim["id"], "run_id": run_id, "station": claim["station"],
            "confirmation_seq": claim["confirmation_seq"], "status": claim["status"],
            "created_at": claim["created_at"], "updated_at": claim["updated_at"],
            "coverage": allocation.coverage(lines, tolerance), "lines": lines,
        })
    return {
        "run_id": run_id, "dataset_sha256": run["report"]["dataset_sha256"],
        "tolerance_line": tolerance, "stations": stations,
        "damage_reports": cards.list_damage(conn, run_id),
    }


def claim(run_id, station, actor_id, request_key):
    with pool.connection() as conn:
        _lock_run_cards(conn, run_id)
        run = _approved_run(conn, run_id)
        groups = _groups(run)
        cards.ensure_pool(conn, run_id, _pool_rows(run))

        # Idempotent replay: the same key always returns the original claim.
        keyed = cards.get_claim_by_key(conn, actor_id, request_key)
        if keyed is not None:
            if keyed["run_id"] != run_id or keyed["station"] != station.value:
                raise Problem(409, "request_key_conflict",
                              "Use a different idempotency key for this card claim.")
            audit.record(conn, actor_id, "card.claim.replayed", keyed["id"],
                         {"station": station.value})
            return _kits_view(conn, run_id, run)

        existing = cards.get_claim(conn, run_id, station, lock=True)
        if existing is not None:
            # Same post, no key: re-read the current kit; healthy beads are never re-taken.
            audit.record(conn, actor_id, "card.claim.replayed", existing["id"],
                         {"station": station.value})
            return _kits_view(conn, run_id, run)

        created = cards.create_claim(conn, run_id, station.value, actor_id, request_key)
        if created is None:  # raced with another request carrying the same key
            raise Problem(409, "request_key_conflict",
                          "Use a different idempotency key for this card claim.")
        _apply_allocation(conn, run_id, groups, _tolerance(run))
        audit.record(conn, actor_id, "card.claimed", created["id"],
                     {"station": station.value, "run_id": str(run_id)})
        view = _kits_view(conn, run_id, run)
    return view


def read_kits(run_id):
    with pool.connection() as conn:
        run = _approved_run(conn, run_id)
        return _kits_view(conn, run_id, run)


def report_damage(run_id, bead_id, actor_id, note):
    with pool.connection() as conn:
        _lock_run_cards(conn, run_id)
        run = _approved_run(conn, run_id)
        if cards.get_claim(conn, run_id, "photography") is None and \
                cards.get_claim(conn, run_id, "incoming_qc") is None:
            raise Problem(409, "card_claim_missing", "No color-card claim exists for this run.")
        bead = cards.get_bead(conn, run_id, bead_id, lock=True)
        if bead is None:
            raise Problem(404, "card_bead_missing", "That bead is not in this run's card pool.")
        if bead["status"] == allocation.DAMAGED:
            raise Problem(409, "card_bead_damaged", "This bead already has a damage report.")
        recorded = cards.record_damage(conn, run_id, bead_id, actor_id, note)
        if recorded is None:
            raise Problem(409, "card_bead_damaged", "This bead already has a damage report.")
        cards.mark_damaged(conn, run_id, bead_id)
        # Re-plan only the still-uncovered portion; healthy issued beads stay in place.
        _apply_allocation(conn, run_id, _groups(run), _tolerance(run))
        audit.record(conn, actor_id, "card.damaged", run_id,
                     {"bead_id": bead_id, "damage_id": recorded["id"]})
        view = _kits_view(conn, run_id, run)
    return view
