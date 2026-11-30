"""Allocate physical training beads into two non-overlapping color-card kits.

Pure functions only. Persistence and locking live in ``services.cards`` so the
allocation rule can be tested without a database.

Rules implemented here:
* each post gets exactly one training bead per approved color group;
* the two kits never share a bead (a bead is handed to at most one claim);
* claims are served in confirmation order, earlier claims take the closer bead;
* a bead already issued to a claim and still healthy is kept on retry/recompute;
* damaged or otherwise ineligible beads are skipped; a group that cannot be
  filled becomes a ``short`` line and its claim is stopped.
"""

ISSUED = "issued"
SHORT = "short"
FULFILLED = "fulfilled"
STOPPED = "stopped"
DAMAGED = "damaged"


def _healthy(bead, damaged_ids):
    return bead["eligible"] and bead["bead_id"] not in damaged_ids and bead["status"] != DAMAGED


def reallocate(groups, beads, claims):
    """Return fresh line assignments for every claim.

    ``groups``: ordered list of approved color-group ids.
    ``beads``: pool rows with bead_id, group_id, swatch_distance, eligible, status.
    ``claims``: dicts with claim_id, confirmation_seq and existing healthy
                ``lines`` (group_id -> bead_id) carried over from the last issue.
    """
    damaged_ids = {bead["bead_id"] for bead in beads if bead["status"] == DAMAGED}
    index = {bead["bead_id"]: bead for bead in beads}
    pool = {group: [] for group in groups}
    for bead in beads:
        if _healthy(bead, damaged_ids):
            pool[bead["group_id"]].append(bead)
    for candidates in pool.values():
        candidates.sort(key=lambda bead: (bead["swatch_distance"], bead["bead_id"]))

    ordered = sorted(claims, key=lambda claim: claim["confirmation_seq"])
    assignments = {claim["claim_id"]: {} for claim in ordered}

    # Allocate per group so the beads left after the first issue remain in the
    # same group and are reserved for the other post's matching line.
    for group in groups:
        occupied = set()
        cursor = 0
        # First keep every still-healthy issued bead; retries never re-take beads.
        for claim in ordered:
            previous = claim["lines"].get(group)
            bead = index.get(previous) if previous else None
            if (
                bead is not None
                and bead["group_id"] == group
                and _healthy(bead, damaged_ids)
                and previous not in occupied
            ):
                occupied.add(previous)
                assignments[claim["claim_id"]][group] = bead
        # Then fill claims that still need this group from the remaining pool.
        for claim in ordered:
            if group in assignments[claim["claim_id"]]:
                continue
            while cursor < len(pool[group]) and pool[group][cursor]["bead_id"] in occupied:
                cursor += 1
            if cursor < len(pool[group]):
                bead = pool[group][cursor]
                occupied.add(bead["bead_id"])
                cursor += 1
                assignments[claim["claim_id"]][group] = bead
            else:
                assignments[claim["claim_id"]][group] = None

    result = {}
    for claim in ordered:
        lines = []
        for group in groups:
            bead = assignments[claim["claim_id"]][group]
            if bead is None:
                lines.append({"group_id": group, "bead_id": None,
                              "swatch_distance": None, "state": SHORT})
            else:
                lines.append({"group_id": group, "bead_id": bead["bead_id"],
                              "swatch_distance": bead["swatch_distance"], "state": ISSUED})
        status = STOPPED if any(line["state"] == SHORT for line in lines) else FULFILLED
        result[claim["claim_id"]] = {"lines": lines, "status": status}
    return result


def coverage(lines, tolerance):
    """Card-level coverage-error summary for a single issued kit."""
    distances = [line["swatch_distance"] for line in lines if line["state"] == ISSUED]
    ordered = sorted(distances)
    if ordered:
        p90_index = min(len(ordered) - 1, int(round(0.9 * (len(ordered) - 1))))
        mean = sum(ordered) / len(ordered)
        p90 = ordered[p90_index]
        maximum = ordered[-1]
    else:
        mean = p90 = maximum = None
    return {
        "tolerance_line": tolerance,
        "group_total": len(lines),
        "issued_total": len(distances),
        "short_total": len(lines) - len(distances),
        "mean_swatch_distance": _round(mean),
        "p90_swatch_distance": _round(p90),
        "max_swatch_distance": _round(maximum),
        "within_tolerance": all(distance <= tolerance for distance in distances),
    }


def _round(value):
    return None if value is None else round(float(value), 6)
