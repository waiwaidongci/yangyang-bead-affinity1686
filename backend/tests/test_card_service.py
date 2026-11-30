"""Service-orchestration tests using an in-memory card store and a real run report."""
from threading import Thread
from uuid import uuid4

import pytest

from src.domain import algorithm, cards as allocation
from src.domain.contract import Parameters
from src.domain.fixture import sample_rows
from src.enums import CardStation
from src.services import cards as service

from . import fakes


@pytest.fixture()
def approved_run():
    rows = sample_rows()
    result = algorithm.evaluate(rows, Parameters())
    return {
        "id": uuid4(), "state": "succeeded",
        "report": {
            "dataset_sha256": "a" * 64,
            "diagnostics": result["diagnostics"],
            "artifact": {"records": result["records"]},
        },
    }


def _issued(view, station):
    kit = next(s for s in view["stations"] if s["station"] == station)
    return kit


def test_two_posts_get_disjoint_full_kits_in_confirmation_order(monkeypatch, approved_run):
    store = fakes.install(monkeypatch, approved_run)
    run_id = approved_run["id"]

    photo = service.claim(run_id, CardStation.PHOTOGRAPHY, "analyst-1", "key-photo")
    qc = service.claim(run_id, CardStation.INCOMING_QC, "analyst-1", "key-qc")

    photo_kit = _issued(photo, CardStation.PHOTOGRAPHY)
    qc_kit = _issued(qc, CardStation.INCOMING_QC)
    assert photo_kit["confirmation_seq"] < qc_kit["confirmation_seq"]

    group_total = photo_kit["coverage"]["group_total"]
    assert group_total == len(approved_run["report"]["diagnostics"]["swatches"])
    assert photo_kit["status"] == allocation.FULFILLED
    assert qc_kit["status"] == allocation.FULFILLED

    photo_beads = {line["bead_id"] for line in photo_kit["lines"]}
    qc_beads = {line["bead_id"] for line in qc_kit["lines"]}
    assert len(photo_beads) == group_total
    assert photo_beads.isdisjoint(qc_beads)
    # Every issued bead is a training bead within the original tolerance line.
    tolerance = photo["tolerance_line"]
    for line in photo_kit["lines"] + qc_kit["lines"]:
        assert line["state"] == allocation.ISSUED
        assert line["swatch_distance"] <= tolerance
    assert photo_kit["coverage"]["within_tolerance"] is True


def test_retry_is_idempotent_and_does_not_re_take_beads(monkeypatch, approved_run):
    store = fakes.install(monkeypatch, approved_run)
    run_id = approved_run["id"]

    first = service.claim(run_id, CardStation.PHOTOGRAPHY, "analyst-1", "k1")
    before = {line["group_id"]: line["bead_id"]
              for line in _issued(first, CardStation.PHOTOGRAPHY)["lines"]}

    # Same key replay returns the same claim without taking any new beads.
    replayed = service.claim(run_id, CardStation.PHOTOGRAPHY, "analyst-1", "k1")
    same = {line["group_id"]: line["bead_id"]
            for line in _issued(replayed, CardStation.PHOTOGRAPHY)["lines"]}
    assert same == before
    assert len(store.claims) == 1

    # Same post without a key also re-reads rather than creating a second claim.
    keyless = service.claim(run_id, CardStation.PHOTOGRAPHY, "analyst-1", None)
    again = {line["group_id"]: line["bead_id"]
             for line in _issued(keyless, CardStation.PHOTOGRAPHY)["lines"]}
    assert again == before
    assert len(store.claims) == 1


def test_same_key_across_different_station_conflicts(monkeypatch, approved_run):
    fakes.install(monkeypatch, approved_run)
    run_id = approved_run["id"]
    service.claim(run_id, CardStation.PHOTOGRAPHY, "analyst-1", "shared-key")
    from src.errors import Problem
    with pytest.raises(Problem) as exc:
        service.claim(run_id, CardStation.INCOMING_QC, "analyst-1", "shared-key")
    assert exc.value.status == 409


def test_damage_rebooks_and_replans_uncovered_portion(monkeypatch, approved_run):
    store = fakes.install(monkeypatch, approved_run)
    run_id = approved_run["id"]
    service.claim(run_id, CardStation.PHOTOGRAPHY, "analyst-1", "p")
    view = service.claim(run_id, CardStation.INCOMING_QC, "analyst-1", "q")

    photo_kit = _issued(view, CardStation.PHOTOGRAPHY)
    victim = photo_kit["lines"][0]
    healthy = photo_kit["lines"][1]

    updated = service.report_damage(run_id, victim["bead_id"], "analyst-1", "cracked bead")
    new_photo = _issued(updated, CardStation.PHOTOGRAPHY)
    new_line = next(line for line in new_photo["lines"] if line["group_id"] == victim["group_id"])
    kept_line = next(line for line in new_photo["lines"] if line["group_id"] == healthy["group_id"])

    assert new_line["bead_id"] != victim["bead_id"]
    assert kept_line["bead_id"] == healthy["bead_id"]
    assert store.beads[(run_id, victim["bead_id"])]["status"] == allocation.DAMAGED
    assert any(row["bead_id"] == victim["bead_id"] for row in updated["damage_reports"])

    # Kits remain disjoint and the damaged bead is no longer issued anywhere.
    all_issued = [line["bead_id"] for kit in updated["stations"] for line in kit["lines"]]
    assert victim["bead_id"] not in all_issued
    assert len(all_issued) == len(set(all_issued))


def test_concurrent_claims_yield_two_disjoint_kits(monkeypatch, approved_run):
    fakes.install(monkeypatch, approved_run)
    run_id = approved_run["id"]

    def worker(station, key):
        service.claim(run_id, station, "analyst-1", key)

    threads = [
        Thread(target=worker, args=(CardStation.PHOTOGRAPHY, "p")),
        Thread(target=worker, args=(CardStation.INCOMING_QC, "q")),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    view = service.read_kits(run_id)
    assert [kit["station"] for kit in sorted(
        view["stations"], key=lambda kit: kit["confirmation_seq"])] == [
        CardStation.PHOTOGRAPHY, CardStation.INCOMING_QC]
    issued = [line["bead_id"] for kit in view["stations"] for line in kit["lines"]]
    assert len(issued) == len(set(issued))
    assert all(kit["status"] == allocation.FULFILLED for kit in view["stations"])


def test_claim_requires_approved_run(monkeypatch, approved_run):
    fakes.install(monkeypatch, approved_run, review_verdict=None)
    from src.errors import Problem
    with pytest.raises(Problem) as exc:
        service.claim(approved_run["id"], CardStation.PHOTOGRAPHY, "a", "k")
    assert exc.value.status == 409


def test_readback_reports_coverage_for_both_kits(monkeypatch, approved_run):
    fakes.install(monkeypatch, approved_run)
    run_id = approved_run["id"]
    service.claim(run_id, CardStation.PHOTOGRAPHY, "analyst-1", "p")
    service.claim(run_id, CardStation.INCOMING_QC, "analyst-1", "q")

    view = service.read_kits(run_id)
    assert len(view["stations"]) == 2
    assert view["dataset_sha256"] == "a" * 64
    for kit in view["stations"]:
        cov = kit["coverage"]
        assert cov["issued_total"] == cov["group_total"]
        assert cov["short_total"] == 0
        assert cov["max_swatch_distance"] <= view["tolerance_line"]
