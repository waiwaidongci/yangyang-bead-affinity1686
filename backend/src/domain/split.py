"""Deterministic training/holdout split shared by the fit and physical-card allocation.

The color-card posts must draw training beads only, so the split cannot drift
between the clustering job and the downstream card inventory.
"""
import numpy as np


HOLDOUT_STEP = 5
SPLIT_SEED = 75


def training_mask(ids):
    """Return a boolean array aligned with ``ids``: True for training rows.

    Rows are first ordered by observation id, then permuted with a fixed seed;
    every fifth permuted row is held out. Mirrors ``domain.algorithm.evaluate``.
    """
    ordered = np.array(sorted(range(len(ids)), key=lambda index: ids[index]))
    shuffled = np.random.default_rng(SPLIT_SEED).permutation(ordered)
    holdout = np.zeros(len(ids), dtype=bool)
    holdout[shuffled[::HOLDOUT_STEP]] = True
    return ~holdout
