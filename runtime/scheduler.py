"""Run Perception, Planning and Control on their own schedules against a world.

Perception runs every 50 ms, Planning every 50 ms (offset 20 ms), Control
every world step and applies the last valid Planning command. Each module
execution is recorded with when it was due, when it ran, which message it
produced and which message it actually consumed.

`consumption` decides what Planning reads:
  "runtime"  — whatever the workload's timing leaves visible (default)
  "recorded" — exactly the message the capsule says it consumed (replay)
  "latest"   — the newest received message at execution start (fix experiment)
  "relative" — keep the software's recorded choice relative to the newest message
               (used when the replayed timing itself is changed)
"""

from __future__ import annotations

from dataclasses import asdict

from autonomy.control import AccelPID, plant_acceleration
from autonomy.interfaces import ControlOutput, PlanningInput, PlanningOutput
from autonomy.perception import perceive
from autonomy.planning import plan
from runtime.clock import SimClock
from runtime.message_bus import Message, MessageBus
from telemetry.recorder import TelemetryRecorder
from telemetry.trace_schema import TraceRecord

PERIOD_S = 0.05
PLANNING_OFFSET_S = 0.02
TOPIC = "perception/object_state"


def run(world, workload, *, duration: float, consumption: str = "runtime", staleness_guard: bool = False,
        recorder: TelemetryRecorder | None = None, on_step=None) -> TelemetryRecorder:
    rec = recorder or TelemetryRecorder()
    clock = SimClock()
    bus = MessageBus()
    pid = AccelPID()
    p_k = 0
    l_k = 0
    pending_planning = None  # (k, scheduled, timing)
    outputs: list[tuple[float, str, PlanningOutput]] = []
    applied = PlanningOutput(0.0, False)
    applied_id: str | None = None
    while clock.now <= duration + 1e-9:
        now = clock.now
        truth = world.truth(now)
        # Perception samples the world when it starts and publishes when it ends.
        while p_k * PERIOD_S <= now + 1e-9:
            scheduled = round(p_k * PERIOD_S, 6)
            timing = workload.perception(p_k, scheduled)
            obj = perceive(truth, p_k)
            mid = f"P{p_k:03d}"
            bus.publish(Message(mid, TOPIC, p_k, obj, round(timing.end, 6), round(timing.receive, 6)))
            rec.record(TraceRecord(
                "perception", now, clock.wall(), scheduled, round(timing.start, 6), round(timing.end, 6), mid,
                round(timing.end, 6), round(timing.receive, 6), None,
                {"ego_s": round(truth.ego_s, 3), "ego_v": round(truth.ego_v, 3), "lead_s": round(truth.lead_s, 3),
                 "lead_v": round(truth.lead_v, 3), "lead_in_lane": truth.lead_in_lane},
                asdict(obj) if obj else {}, {"compute_ms": round((timing.end - timing.start) * 1000, 2)}))
            p_k += 1
        # Planning is due every period; it runs when the workload lets it start.
        if pending_planning is None and PLANNING_OFFSET_S + l_k * PERIOD_S <= now + 1e-9:
            scheduled = round(PLANNING_OFFSET_S + l_k * PERIOD_S, 6)
            pending_planning = (l_k, scheduled, workload.planning(l_k, scheduled))
            l_k += 1
        if pending_planning is not None and pending_planning[2].start <= now + 1e-9:
            k, scheduled, timing = pending_planning
            pending_planning = None
            newest = bus.latest(TOPIC, timing.start)
            if consumption == "recorded" and timing.consumed_sequence is not None:
                consumed = bus.by_sequence(TOPIC, timing.consumed_sequence)
            elif consumption == "relative" and timing.skip_latest is not None and newest is not None:
                consumed = bus.by_sequence(TOPIC, max(0, newest.sequence_id - timing.skip_latest)) or newest
            elif consumption == "latest" or timing.snapshot_time is None:
                consumed = newest
            else:
                consumed = bus.latest(TOPIC, timing.snapshot_time)
            inp = PlanningInput(round(timing.start, 6), truth.ego_v, consumed.payload if consumed else None)
            out = plan(inp, staleness_guard=staleness_guard)
            lid = f"L{k:03d}"
            outputs.append((round(timing.end, 6), lid, out))
            age = (timing.start - consumed.payload.timestamp) if consumed and consumed.payload else None
            rec.record(TraceRecord(
                "planning", now, clock.wall(), scheduled, round(timing.start, 6), round(timing.end, 6), lid,
                round(timing.end, 6), None, consumed.message_id if consumed else None,
                {"ego_velocity": round(inp.ego_velocity, 4), "object_state": asdict(inp.object_state) if inp.object_state else None},
                asdict(out),
                {"latest_available_id": newest.message_id if newest else None,
                 "data_age_ms": round(age * 1000, 1) if age is not None else None,
                 "deadline_miss": timing.end > scheduled + PERIOD_S + 1e-9,
                 "consumption": consumption, "staleness_guard": staleness_guard}))
        # Control applies the newest Planning command that has finished.
        for end, lid, out in outputs:
            if end <= now + 1e-9 and (applied_id is None or lid > applied_id):
                applied, applied_id = out, lid
        command: ControlOutput = pid(applied.target_acceleration, truth.ego_a, clock.step_s)
        accel = plant_acceleration(command)
        rec.world({"t": now, "ego_s": round(truth.ego_s, 4), "ego_v": round(truth.ego_v, 4), "ego_a": round(truth.ego_a, 4),
                   "lead_s": round(truth.lead_s, 4), "lead_v": round(truth.lead_v, 4), "lead_in_lane": truth.lead_in_lane,
                   "gap": round(truth.lead_s - truth.ego_s - truth.vehicle_length, 4),
                   "target_accel": applied.target_acceleration, "command_id": applied_id,
                   "throttle": round(command.throttle, 4), "brake": round(command.brake, 4)})
        world.apply(accel, clock.step_s)
        if on_step is not None and on_step(now) is False:
            break
        clock.advance()
    return rec
