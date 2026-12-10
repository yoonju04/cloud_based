"""Requirement check, independent of the stack: no contact with the cut-in car."""

from __future__ import annotations

REQUIREMENT_ID = "REQ-AEB-012"
TTC_LIMIT_S = 1.5


def assess(truth: list[dict]) -> dict:
    contact = next((row for row in truth if row["lead_in_lane"] and row["gap"] <= 0.0), None)
    in_lane = [row for row in truth if row["lead_in_lane"]]
    min_gap = min((row["gap"] for row in in_lane), default=None)
    ttcs = [row["gap"] / (row["ego_v"] - row["lead_v"]) for row in in_lane
            if row["ego_v"] - row["lead_v"] > 0.05 and row["gap"] > 0]
    return {
        "requirement_id": REQUIREMENT_ID,
        "assertion": "끼어든 차와 접촉하지 않는다 (gap > 0)",
        "verdict": "FAIL" if contact else "PASS",
        "failure_time_s": round(contact["t"], 2) if contact else None,
        "min_gap_m": round(min_gap, 3) if min_gap is not None else None,
        "min_ttc_s": round(min(ttcs), 3) if ttcs else None,
        "ttc_limit_s": TTC_LIMIT_S,
        "impact_speed_mps": round(contact["ego_v"] - contact["lead_v"], 3) if contact else None,
    }
