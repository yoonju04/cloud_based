"""Telemetry record: the minimum fields from the 12-05 cloud experiment note.

Recording that Perception sent a message is not enough; the record must say
which message Planning actually consumed.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

FIELDS = (
    "module", "simulation_time", "wall_clock_monotonic", "scheduled_time", "execution_start", "execution_end",
    "message_id", "publish_time", "receive_time", "consumed_message_id", "input_payload", "output_payload",
    "state_snapshot",
)


@dataclass
class TraceRecord:
    module: str
    simulation_time: float  # world time when the record was written
    wall_clock_monotonic: float  # real time of this process
    scheduled_time: float  # when the task was due
    execution_start: float
    execution_end: float
    message_id: str | None  # message this execution produced
    publish_time: float | None
    receive_time: float | None
    consumed_message_id: str | None  # message this execution actually used
    input_payload: dict[str, Any] = field(default_factory=dict)
    output_payload: dict[str, Any] = field(default_factory=dict)
    state_snapshot: dict[str, Any] = field(default_factory=dict)
