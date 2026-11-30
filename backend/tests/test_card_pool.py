"""Pool derivation must honor the fixed training split and original tolerance line."""
from uuid import uuid4

from src.domain import algorithm
from src.domain.contract import Parameters
from src.domain.fixture import sample_rows
from src.domain.split import training_mask
from src.services import cards as service


def _run_report():
    rows = sample_rows()
    result = algorithm.evaluate(rows, Parameters())
    return rows, {
        "id": uuid4(), "state": "succeeded",
        "report": {
            "dataset_sha256": "b" * 64,
            "diagnostics": result["diagnostics"],
            "artifact": {"records": result["records"]},
        },
    }


def test_pool_only_contains_training_beads_within_tolerance():
    rows, run = _run_report()
    tolerance = float(run["report"]["diagnostics"]["reserve_new_card_at"])
    is_training = training_mask([row["id"] for row in rows])
    holdout_ids = {row["id"] for row, training in zip(rows, is_training) if not training}

    pool = service._pool_rows(run)
    assert len(pool) == len(rows)

    for entry, record, training in zip(pool, run["report"]["artifact"]["records"], is_training):
        assert entry["bead_id"] == record["id"]
        assert entry["is_training"] == bool(training)
        expected_eligible = bool(training and record["swatch_distance"] <= tolerance)
        assert entry["eligible"] == expected_eligible
        if not training:
            # Holdout (retained-sample) beads are never eligible for a physical card.
            assert entry["bead_id"] in holdout_ids
            assert entry["eligible"] is False
        if record["swatch_distance"] > tolerance:
            assert entry["eligible"] is False

    # The demo data leaves at least two eligible training beads per group, so two
    # disjoint kits can always be built.
    from collections import defaultdict
    per_group = defaultdict(int)
    for entry in pool:
        if entry["eligible"]:
            per_group[entry["group_id"]] += 1
    assert per_group and all(count >= 2 for count in per_group.values())


def test_groups_match_approved_exemplars():
    _, run = _run_report()
    expected = [swatch["id"] for swatch in run["report"]["diagnostics"]["swatches"]]
    assert service._groups(run) == expected
    assert service._tolerance(run) == run["report"]["diagnostics"]["reserve_new_card_at"]
