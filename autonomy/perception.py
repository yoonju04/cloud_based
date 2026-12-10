"""Perception: vehicle positions and speeds in, object distance and relative speed out."""

from __future__ import annotations

from autonomy.interfaces import ObjectState, WorldTruth

NOMINAL_COMPUTE_MS = 8.0


def perceive(truth: WorldTruth, sequence_id: int) -> ObjectState | None:
    if not truth.lead_in_lane:
        return None
    gap = truth.lead_s - truth.ego_s - truth.vehicle_length
    return ObjectState(
        timestamp=truth.t,
        sequence_id=sequence_id,
        distance=round(gap, 4),
        relative_velocity=round(truth.lead_v - truth.ego_v, 4),
    )
