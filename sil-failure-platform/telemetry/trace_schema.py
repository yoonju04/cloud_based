"""One record shape for module execution and for publish/consume events."""

from __future__ import annotations

import math


TRACE_FIELDS = (
    "simulation_time",
    "wall_clock_monotonic",
    "scheduled_time",
    "execution_start",
    "execution_end",
    "module",
    "event",
    "message_id",
    "publish_time",
    "receive_time",
    "consumed_message_id",
    "data_age_ms",
    "input_payload",
    "output_payload",
    "state_snapshot",
)


def make_record(**fields) -> dict:
    record = {
        "simulation_time": None,
        "wall_clock_monotonic": None,
        "scheduled_time": None,
        "execution_start": None,
        "execution_end": None,
        "module": None,
        "event": None,
        "message_id": None,
        "publish_time": None,
        "receive_time": None,
        "consumed_message_id": None,
        "data_age_ms": None,
        "input_payload": {},
        "output_payload": {},
        "state_snapshot": {},
    }
    record.update(fields)
    return record


def snapshot_from_state(
    ego_x: float,
    ego_v: float,
    lead_x: float,
    lead_v: float,
) -> dict:
    gap = lead_x - ego_x
    relative = lead_v - ego_v
    if gap > 0.0 and relative < -1e-6:
        ttc: float | None = gap / (-relative)
    elif gap <= 0.0:
        ttc = 0.0
    else:
        ttc = None
    if ttc is not None and math.isinf(ttc):
        ttc = None
    return {
        "ego_x": ego_x,
        "ego_v": ego_v,
        "lead_x": lead_x,
        "lead_v": lead_v,
        "gap": gap,
        "ttc": ttc,
    }
