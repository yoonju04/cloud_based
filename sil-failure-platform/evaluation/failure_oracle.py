"""Collision and minimum-TTC judge.

Evaluation only. `our_product` must not import this module. The product
observes gap and timing from the raw log and from its own replays.
"""

from __future__ import annotations

import math

from runtime.results import RunBundle

# Nominal fresh/50 ms runs sit near 1.9–2.8 m and min TTC ~0.7 s.
# A 200 ms stale object state crosses gap <= 0. The TTC floor also fails a
# near-miss (about 150 ms, min TTC ~0.26 s) that has not quite reached contact.
MIN_CLEARANCE_M = 0.50
MIN_TTC_S = 0.40


def judge(bundle: RunBundle) -> dict:
    collision = bundle.min_gap_m <= 0.0 or bundle.collision_time_s is not None
    min_ttc = bundle.min_ttc_s
    ttc_violation = (not math.isinf(min_ttc)) and min_ttc < MIN_TTC_S
    clearance_violation = bundle.min_gap_m < MIN_CLEARANCE_M
    passed = (not collision) and (not ttc_violation) and (not clearance_violation)
    reasons = []
    if collision:
        reasons.append(f"collision at t={bundle.collision_time_s}s min_gap={bundle.min_gap_m:.3f} m")
    if ttc_violation:
        reasons.append(f"min_ttc {min_ttc:.3f} s < {MIN_TTC_S:.2f} s")
    if clearance_violation and not collision:
        reasons.append(f"min_gap {bundle.min_gap_m:.3f} m < {MIN_CLEARANCE_M:.2f} m")
    if passed:
        reasons.append(
            f"stopped clear of the lead (min_gap={bundle.min_gap_m:.3f} m, min_ttc={min_ttc:.3f} s)"
        )
    return {
        "verdict": "PASS" if passed else "FAIL",
        "collision": collision,
        "ttc_violation": ttc_violation,
        "clearance_violation": clearance_violation,
        "min_gap_m": bundle.min_gap_m,
        "min_ttc_s": None if math.isinf(min_ttc) else min_ttc,
        "collision_time_s": bundle.collision_time_s,
        "brake_onset_s": bundle.brake_onset_s,
        "reasons": reasons,
    }
