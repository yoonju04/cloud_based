"""Logical closed-loop runner.

Same plant, planner, and PID as the realtime scheduler. Perception delay is a
number of milliseconds instead of a wall-clock process, so capsule replay and
the counterfactual finish without sleeping. `delay_ms=0` forces the latest
ObjectState. A timeline injects the consume schedule recorded from a SIL run.
"""

from __future__ import annotations

from adapters.kinematics import DT_MS, DT_S, KinematicState, step_kinematics
from adapters.replay_adapter import TimelineReplay
from adapters.scenario import ScenarioParams
from autonomy.control import LongitudinalPID
from autonomy.interfaces import ObjectState, PlanningInput
from autonomy.planning import PlannerState, plan
from runtime.results import RunBundle, apply_trajectory_metrics
from telemetry.trace_schema import make_record, snapshot_from_state


def initial_state(params: ScenarioParams) -> KinematicState:
    return KinematicState(
        sim_ms=0,
        ego_x=0.0,
        ego_v=params.ego_speed_mps,
        lead_x=params.lead_gap_m,
        lead_v=params.lead_speed_mps,
    )


def run_logical(
    params: ScenarioParams,
    *,
    delay_ms: int = 0,
    timeline: list[dict] | None = None,
    duration_ms: int = 8500,
    name: str = "logical",
    mode: str = "logical",
    simulator: str = "esmini-kinematic-fallback",
    seed: int = 147,
    backend: str = "kinematic",
) -> RunBundle:
    """`backend="esmini"` steps the world through EsminiAdapter (lead from the storyboard)."""
    delay_ms = max(0, int(delay_ms))
    state = initial_state(params)
    adapter = None
    if backend == "esmini":
        from adapters.esmini_adapter import EsminiAdapter

        adapter = EsminiAdapter(params=params)
        if adapter.lib is None:
            adapter.close()
            adapter = None
        else:
            state = adapter.reset(state)
            simulator = f"{simulator} · {adapter.detail}"
    history: dict[int, KinematicState] = {}
    replay = TimelineReplay(timeline) if timeline else None
    pid = LongitudinalPID()
    planner = PlannerState()
    applied = 0.0
    target = 0.0
    bundle = RunBundle(
        name=name,
        simulator=simulator,
        mode=mode,
        seed=seed,
        params=params.to_dict(),
        initial_state={
            "ego_x": state.ego_x,
            "ego_v": state.ego_v,
            "lead_x": state.lead_x,
            "lead_v": state.lead_v,
            "gap": state.gap_m,
            "params": params.to_dict(),
        },
        runtime_config={
            "delay_ms": delay_ms,
            "timeline": timeline is not None,
            "duration_ms": duration_ms,
            "dt_ms": DT_MS,
            "planning_period_ms": 50,
        },
    )

    # Bootstrap observation P100 is available immediately. The next sample is
    # held for `delay_ms`, which is what produces ages 50, 100, 150, ...
    published: list[dict] = []
    _publish(published, sequence=100, source_ms=0, available_ms=0, duration_s=0.001, state=state)
    job_source_ms = 0
    job_sequence = 100
    job_available_ms = delay_ms

    steps = duration_ms // DT_MS
    for step_index in range(steps):
        sim_ms = step_index * DT_MS
        history[sim_ms] = KinematicState(sim_ms, state.ego_x, state.ego_v, state.lead_x, state.lead_v)
        sim_s = sim_ms / 1000.0
        wall = 10_000.0 + sim_s

        while job_available_ms <= sim_ms:
            sample = history.get(job_source_ms, state)
            job_sequence += 1
            _publish(
                published,
                sequence=job_sequence,
                source_ms=job_source_ms,
                available_ms=job_available_ms,
                duration_s=delay_ms / 1000.0,
                state=sample,
            )
            bundle.perception_rows.append(
                {
                    "simulation_time": job_source_ms / 1000.0,
                    "message_id": f"P{job_sequence}",
                    "sequence_id": job_sequence,
                    "execution_start": wall - delay_ms / 1000.0,
                    "execution_end": wall,
                    "duration_s": delay_ms / 1000.0,
                    "publish_time": job_available_ms / 1000.0,
                    "overrun": delay_ms > DT_MS,
                    "data_age_ms": sim_ms - job_source_ms,
                }
            )
            bundle.perception_duration_s.append(delay_ms / 1000.0)
            bundle.records.append(
                make_record(
                    simulation_time=job_source_ms / 1000.0,
                    wall_clock_monotonic=wall,
                    scheduled_time=job_source_ms / 1000.0,
                    execution_start=wall - delay_ms / 1000.0,
                    execution_end=wall,
                    module="perception",
                    event="publish",
                    message_id=f"P{job_sequence}",
                    publish_time=job_available_ms / 1000.0,
                    receive_time=None,
                    consumed_message_id=None,
                    data_age_ms=sim_ms - job_source_ms,
                    input_payload={"ego_x": sample.ego_x, "lead_x": sample.lead_x},
                    output_payload={
                        "distance": sample.gap_m,
                        "relative_velocity": sample.relative_velocity_mps,
                        "sequence_id": job_sequence,
                    },
                    state_snapshot=snapshot_from_state(sample.ego_x, sample.ego_v, sample.lead_x, sample.lead_v),
                )
            )
            job_source_ms = sim_ms
            job_available_ms = sim_ms + delay_ms
            if delay_ms == 0 and published[-1]["simulation_time_ms"] == sim_ms:
                break

        if step_index % 2 == 0:
            if replay is not None:
                source_ms = replay.source_ms(sim_ms)
                if source_ms is None:
                    source_ms = sim_ms
                observed = replay.lookup(history, source_ms)
                message_id = f"T{source_ms}"
                for candidate in reversed(published):
                    if int(candidate["simulation_time_ms"]) == int(source_ms):
                        message_id = candidate["message_id"]
                        break
            else:
                current = published[-1]
                source_ms = int(current["simulation_time_ms"])
                observed = history.get(source_ms, state)
                message_id = current["message_id"]
            obj = ObjectState(
                timestamp=source_ms / 1000.0,
                sequence_id=_sequence_from_id(message_id, source_ms),
                distance=observed.gap_m,
                relative_velocity=observed.relative_velocity_mps,
            )
            planning_input = PlanningInput(
                timestamp=sim_s,
                ego_velocity=state.ego_v,
                object_state=obj,
            )
            output, planner = plan(planning_input, planner)
            target = output.target_acceleration
            age = sim_ms - source_ms
            row = {
                "simulation_time": sim_s,
                "simulation_time_ms": sim_ms,
                "ego_velocity": state.ego_v,
                "object_timestamp": obj.timestamp,
                "sequence_id": obj.sequence_id,
                "distance": obj.distance,
                "relative_velocity": obj.relative_velocity,
                "consumed_message_id": message_id,
                "source_simulation_time_ms": source_ms,
                "source_simulation_time_s": source_ms / 1000.0,
                "data_age_ms": age,
                "stale_reconsume": age > 0,
                "overrun": delay_ms > DT_MS or age > DT_MS,
                "target_acceleration": output.target_acceleration,
                "emergency_braking": output.emergency_braking,
            }
            bundle.planning_rows.append(row)
            bundle.timeline.append(
                {
                    "simulation_time_s": sim_s,
                    "simulation_time_ms": sim_ms,
                    "consumed_message_id": message_id,
                    "source_simulation_time_ms": source_ms,
                    "source_simulation_time_s": source_ms / 1000.0,
                    "data_age_ms": age,
                    "stale_reconsume": age > DT_MS,
                    "overrun": delay_ms > DT_MS or age > 50,
                    "input_payload": {
                        "distance": obj.distance,
                        "relative_velocity": obj.relative_velocity,
                        "ego_velocity": state.ego_v,
                        "sequence_id": obj.sequence_id,
                    },
                    "output_payload": output.to_dict(),
                }
            )
            snap = snapshot_from_state(state.ego_x, state.ego_v, state.lead_x, state.lead_v)
            bundle.records.append(
                make_record(
                    simulation_time=sim_s,
                    wall_clock_monotonic=wall,
                    scheduled_time=sim_s,
                    execution_start=wall,
                    execution_end=wall + 0.0002,
                    module="planning",
                    event="consume",
                    message_id=message_id,
                    publish_time=source_ms / 1000.0,
                    receive_time=sim_s,
                    consumed_message_id=message_id,
                    data_age_ms=age,
                    input_payload=planning_input.to_dict(),
                    output_payload=output.to_dict(),
                    state_snapshot=snap,
                )
            )

        command = pid.step(target, applied, DT_S)
        snap = snapshot_from_state(state.ego_x, state.ego_v, state.lead_x, state.lead_v)
        bundle.trajectory.append(
            {
                "simulation_time": sim_s,
                "gap": state.gap_m,
                "ego_v": state.ego_v,
                "lead_v": state.lead_v,
                "ego_x": state.ego_x,
                "lead_x": state.lead_x,
                "ego_accel": applied,
                "target_accel": target,
            }
        )
        bundle.records.append(
            make_record(
                simulation_time=sim_s,
                wall_clock_monotonic=wall,
                scheduled_time=sim_s,
                execution_start=wall,
                execution_end=wall + 0.0001,
                module="control",
                event="execute",
                message_id=None,
                publish_time=None,
                receive_time=None,
                consumed_message_id=None,
                data_age_ms=None,
                input_payload={"target_acceleration": target, "measured_acceleration": applied},
                output_payload=command.to_dict(),
                state_snapshot=snap,
            )
        )
        if adapter is not None:
            state = adapter.step(applied, DT_S)
        else:
            state = step_kinematics(
                state,
                applied,
                lead_brake_time_s=params.lead_brake_time_s,
                lead_decel_mps2=params.lead_decel_mps2,
                dt_s=DT_S,
            )
        applied = command.acceleration

    if adapter is not None:
        adapter.close()
    return apply_trajectory_metrics(bundle)


def _publish(
    published: list[dict],
    *,
    sequence: int,
    source_ms: int,
    available_ms: int,
    duration_s: float,
    state: KinematicState,
) -> None:
    published.append(
        {
            "message_id": f"P{sequence}",
            "sequence_id": sequence,
            "simulation_time_ms": int(source_ms),
            "simulation_time": source_ms / 1000.0,
            "available_ms": int(available_ms),
            "duration_s": duration_s,
            "distance": state.gap_m,
            "relative_velocity": state.relative_velocity_mps,
        }
    )


def _sequence_from_id(message_id: str, source_ms: int) -> int:
    if message_id.startswith("P") and message_id[1:].isdigit():
        return int(message_id[1:])
    return int(source_ms)
