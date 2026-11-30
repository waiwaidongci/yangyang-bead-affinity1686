"""Pure-domain tests for two-kit physical bead allocation."""
from src.domain import cards


def bead(bead_id, group, distance, eligible=True, status="available"):
    return {"bead_id": bead_id, "group_id": group, "swatch_distance": distance,
            "eligible": eligible, "status": status}


def claim(claim_id, seq, lines=None):
    return {"claim_id": claim_id, "confirmation_seq": seq, "lines": lines or {}}


def test_two_kits_never_share_beads_and_each_group_filled():
    groups = ["g1", "g2"]
    beads = [
        bead("a1", "g1", 0.10), bead("a2", "g1", 0.20), bead("a3", "g1", 0.30),
        bead("b1", "g2", 0.11), bead("b2", "g2", 0.21), bead("b3", "g2", 0.31),
    ]
    result = cards.reallocate(groups, beads, [claim("photo", 1), claim("qc", 2)])

    used = []
    for plan in result.values():
        assert plan["status"] == cards.FULFILLED
        assert {line["group_id"] for line in plan["lines"]} == set(groups)
        assert all(line["state"] == cards.ISSUED for line in plan["lines"])
        used += [line["bead_id"] for line in plan["lines"]]
    assert len(used) == len(set(used))


def test_confirmation_order_takes_closer_bead_per_group():
    groups = ["g1"]
    beads = [bead("near", "g1", 0.05), bead("far", "g1", 0.90)]
    result = cards.reallocate(groups, beads, [claim("photo", 1), claim("qc", 2)])

    photo = next(line for line in result["photo"]["lines"] if line["group_id"] == "g1")
    qc = next(line for line in result["qc"]["lines"] if line["group_id"] == "g1")
    assert photo["bead_id"] == "near"
    assert qc["bead_id"] == "far"


def test_retry_keeps_healthy_issued_beads():
    groups = ["g1"]
    beads = [bead("near", "g1", 0.05), bead("far", "g1", 0.90)]
    first = cards.reallocate(groups, beads, [claim("photo", 1), claim("qc", 2)])
    held = {line["group_id"]: line["bead_id"] for line in first["photo"]["lines"]}

    # Re-run with photo's existing lines; its bead must not be re-taken by qc.
    second = cards.reallocate(
        groups, beads,
        [claim("photo", 1, held), claim("qc", 2, {})],
    )
    again_held = {line["group_id"]: line["bead_id"] for line in second["photo"]["lines"]}
    assert again_held == held
    qc = next(line for line in second["qc"]["lines"] if line["group_id"] == "g1")
    assert qc["bead_id"] != held["g1"]


def test_damage_reallocates_only_uncovered_and_keeps_healthy_lines():
    groups = ["g1", "g2"]
    beads = [
        bead("a1", "g1", 0.10), bead("a2", "g1", 0.20),
        bead("b1", "g2", 0.11), bead("b2", "g2", 0.21), bead("b3", "g2", 0.31),
    ]
    first = cards.reallocate(groups, beads, [claim("photo", 1), claim("qc", 2)])
    photo_g2 = next(line for line in first["photo"]["lines"] if line["group_id"] == "g2")
    healthy_g1 = next(line for line in first["photo"]["lines"] if line["group_id"] == "g1")
    # Damage the bead photo used for g2.
    damaged = next(b for b in beads if b["bead_id"] == photo_g2["bead_id"])
    damaged["status"] = cards.DAMAGED
    held = {line["group_id"]: line["bead_id"] for line in first["photo"]["lines"]
            if line["bead_id"] != photo_g2["bead_id"]}

    replanned = cards.reallocate(
        groups, beads,
        [claim("photo", 1, held), claim("qc", 2,
         {line["group_id"]: line["bead_id"] for line in first["qc"]["lines"]})],
    )
    new_g2 = next(line for line in replanned["photo"]["lines"] if line["group_id"] == "g2")
    new_g1 = next(line for line in replanned["photo"]["lines"] if line["group_id"] == "g1")
    assert new_g2["state"] == cards.ISSUED
    assert new_g2["bead_id"] != photo_g2["bead_id"]
    assert new_g1["bead_id"] == healthy_g1["bead_id"]  # healthy line untouched
    all_beads = [line["bead_id"] for plan in replanned.values() for line in plan["lines"]]
    assert photo_g2["bead_id"] not in all_beads
    assert len(all_beads) == len(set(all_beads))

    # Exhausting the last spare turns the affected line short and stops that claim.
    for spare in beads:
        if spare["group_id"] == "g2" and spare["bead_id"] != new_g2["bead_id"] \
                and spare["status"] != cards.DAMAGED:
            spare["status"] = cards.DAMAGED
    exhausted = cards.reallocate(
        groups, beads,
        [claim("photo", 1, {line["group_id"]: line["bead_id"]
                            for line in replanned["photo"]["lines"] if line["state"] == cards.ISSUED}),
         claim("qc", 2, {line["group_id"]: line["bead_id"] for line in replanned["qc"]["lines"]})],
    )
    assert any(line["state"] == cards.SHORT for line in exhausted["qc"]["lines"])
    assert exhausted["qc"]["status"] == cards.STOPPED
    assert exhausted["photo"]["status"] == cards.FULFILLED


def test_short_group_stops_claim_when_pool_exhausted():
    groups = ["g1"]
    beads = [bead("only", "g1", 0.10)]  # one bead for two posts
    result = cards.reallocate(groups, beads, [claim("photo", 1), claim("qc", 2)])

    assert result["photo"]["status"] == cards.FULFILLED
    assert result["qc"]["status"] == cards.STOPPED
    short = result["qc"]["lines"][0]
    assert short["state"] == cards.SHORT and short["bead_id"] is None


def test_ineligible_and_damaged_beads_are_skipped():
    groups = ["g1"]
    beads = [
        bead("held", "g1", 0.05, eligible=False),
        bead("broken", "g1", 0.06, status=cards.DAMAGED),
        bead("good", "g1", 0.40),
        bead("spare", "g1", 0.50),
    ]
    result = cards.reallocate(groups, beads, [claim("photo", 1), claim("qc", 2)])
    issued = {line["bead_id"] for plan in result.values() for line in plan["lines"]}
    assert issued == {"good", "spare"}


def test_coverage_summary_uses_original_tolerance():
    lines = [
        {"group_id": "g1", "bead_id": "a", "swatch_distance": 0.10, "state": cards.ISSUED},
        {"group_id": "g2", "bead_id": "b", "swatch_distance": 0.30, "state": cards.ISSUED},
        {"group_id": "g3", "bead_id": None, "swatch_distance": None, "state": cards.SHORT},
    ]
    summary = cards.coverage(lines, tolerance=0.65)
    assert summary["group_total"] == 3
    assert summary["issued_total"] == 2
    assert summary["short_total"] == 1
    assert summary["max_swatch_distance"] == 0.30
    assert summary["within_tolerance"] is True
    assert cards.coverage(lines, tolerance=0.20)["within_tolerance"] is False
