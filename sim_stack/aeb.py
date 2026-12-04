"""Deterministic AEB cut-in #137.

Concept draft: REQ-AEB-012, night cut-in, ego 60 km/h, gap 12 m,
lead decel 6 m/s^2, seed 4821. The planted bug is in planning: when the
lead is inside 15 m and braking hard, target decel stays 3.0 m/s^2
instead of the 6.5 m/s^2 the requirement needs.

The log is MCAP-like JSON, not a real MCAP file. TODO(P2): emit MCAP from
the CARLA Batch job.
"""

from __future__ import annotations

from dataclasses import dataclass, field

DT = 0.1
T_END = 16.0
TRIGGER_S = 9.7
EGO_SPEED_KMH = 60.0
EGO_SPEED_MPS = EGO_SPEED_KMH / 3.6
LEAD_DECEL = 6.0
REQUIRED_DECEL = 6.5
BUG_DECEL = 3.0
DISTANCE_GATE_M = 15.0
CUT_IN_DISTANCE_M = 12.0
FOLLOW_DISTANCE_M = 28.0
SENSOR_DELAY_S = 0.04
DELAY_NORMAL_MS = 40.0
DELAY_SPIKE_MS = 70.0
DELAY_SPIKE_S = 4.0
DELAY_NORMAL_LIMIT_MS = 150.0
PERCEPTION_TOLERANCE_M = 1.0
ACTUATOR_LAG_S = 0.1
PRE_S = 5.0
POST_S = 2.0
A2A_EXTRA_LOOKBACK_S = 10.0
SEED = 4821
# esmini stand-in: the local vehicle model sees a slightly larger gap, so the
# same bug collides at 12.5 s instead of the SIL log's 12.4 s.
REPLAY_CUT_IN_DISTANCE_M = 12.2
REQUIREMENT_ID = "REQ-AEB-012"
SCENARIO_ID = "AEB-CUTIN-137"
RUN_ID = "simphera-run-137"
TTC_LIMIT_S = 1.5

MAP_ID = "map-demo-intersection-v3"
VEHICLE_ID = "vehicle-demo-hatch-v1"
BUILD_HASH = "sha256:buggy-planning-aeb137"
IMAGE_DIGEST = "sha256:carla-stack-demo"
REFERENCE_DIGEST = "sha256:planning-reference"


def required_decel(distance_m: float, lead_decel: float) -> float:
    if distance_m < DISTANCE_GATE_M and lead_decel >= LEAD_DECEL:
        return REQUIRED_DECEL
    return 0.0


def planning_buggy(distance_m: float, lead_decel: float) -> float:
    """Planted bug. 15 m 미만 + 급감속이면 감속을 약하게 낸다."""
    if distance_m < DISTANCE_GATE_M and lead_decel >= LEAD_DECEL:
        return BUG_DECEL
    return 0.0


def planning_reference(distance_m: float, lead_decel: float) -> float:
    return required_decel(distance_m, lead_decel)


def sensor_delay_ms(t: float) -> float:
    if abs(t - DELAY_SPIKE_S) < 0.15:
        return DELAY_SPIKE_MS
    return DELAY_NORMAL_MS


def _lookup(history: list[tuple[float, float, float]], t_query: float):
    found = None
    for item in history:
        if item[0] <= t_query + 1e-9:
            found = item
        else:
            break
    return found


@dataclass
class GeneratedLog:
    messages: list[dict]
    failure_time_s: float | None
    duration_s: float
    channels: list[dict]
    manifest: dict
    format: str = "mcap-like-json"


@dataclass
class _State:
    distance: float
    ego_v: float
    lead_v: float
    cut_in: bool = False
    collided: bool = False
    collision_t: float | None = None
    history: list[tuple[float, float, float]] = field(default_factory=list)
    commands: list[tuple[float, float]] = field(default_factory=list)


def generate_log(
    *,
    actuator_lag_s: float = 0.0,
    planning_fn=planning_buggy,
    cut_in_distance_m: float = CUT_IN_DISTANCE_M,
) -> GeneratedLog:
    """Integrate the cut-in and emit channel messages.

    Perception is stamped on the sensor clock (sim time + delay). Other
    channels are on the sim clock. Callers that build a capsule align
    sensor stamps back onto the sim clock.
    """
    st = _State(distance=FOLLOW_DISTANCE_M, ego_v=EGO_SPEED_MPS, lead_v=EGO_SPEED_MPS)
    messages: list[dict] = []
    t = 0.0
    steps = int(round(T_END / DT))
    for _ in range(steps + 1):
        t = round(t, 3)
        if not st.cut_in and t + 1e-9 >= TRIGGER_S:
            st.distance = cut_in_distance_m
            st.cut_in = True
        if st.distance <= 0 and not st.collided:
            st.collided = True
            st.collision_t = t
            st.distance = 0.0
            st.ego_v = 0.0
            st.lead_v = 0.0

        true_lead_decel = LEAD_DECEL if st.cut_in and not st.collided else 0.0
        delay_ms = sensor_delay_ms(t)
        delay_s = delay_ms / 1000.0
        past = _lookup(st.history, t - SENSOR_DELAY_S)
        if past is None:
            perceived_distance = st.distance
            perceived_decel = 0.0
            perceived_speed = st.lead_v
        else:
            perceived_distance = past[1]
            perceived_decel = past[2]
            # Speed is not stored separately; derive a stable perceived speed
            # from the same delayed sample's lead decel history via ego match
            # before the brake and the recorded lead speed proxy: follow speed.
            perceived_speed = EGO_SPEED_MPS if past[0] + 1e-9 < TRIGGER_S else max(
                0.0, EGO_SPEED_MPS - LEAD_DECEL * max(0.0, past[0] - TRIGGER_S)
            )

        planned = float(planning_fn(perceived_distance, perceived_decel))
        required = required_decel(st.distance, true_lead_decel)
        # Lag 0 applies this tick's command. A positive lag replays an older
        # command so the local stand-in can show the concept's 0.1 s shift.
        if actuator_lag_s <= 1e-12:
            applied = planned if not st.collided else 0.0
        else:
            applied = _lookup_command(st.commands, t - actuator_lag_s)
        closing = st.ego_v - st.lead_v
        if st.collided:
            ttc = 0.0
        elif closing <= 0.05:
            ttc = 99.0
        else:
            ttc = st.distance / closing

        _emit_sim(messages, t, "sim.gt.lead_distance_m", round(st.distance, 6), "m", "ground_truth")
        _emit_sim(messages, t, "sim.gt.lead_decel_mps2", true_lead_decel, "m/s^2", "ground_truth")
        _emit_sim(messages, t, "sim.required_decel_mps2", required, "m/s^2", "ground_truth")
        _emit_sim(messages, t, "planning.target_decel_mps2", planned, "m/s^2", "planning")
        _emit_sim(messages, t, "planning.path_id", "cut-in-yield" if st.cut_in else "follow", "enum", "planning")
        _emit_sim(messages, t, "control.brake_decel_mps2", planned, "m/s^2", "control")
        _emit_sim(messages, t, "control.steer_rad", 0.0, "rad", "control")
        _emit_sim(messages, t, "vehicle.accel_mps2", -applied if not st.collided else 0.0, "m/s^2", "vehicle")
        _emit_sim(messages, t, "vehicle.speed_mps", round(st.ego_v, 6), "m/s", "vehicle")
        _emit_sim(messages, t, "environment.sensor_delay_ms", delay_ms, "ms", "environment")
        _emit_sim(messages, t, "environment.map_id", MAP_ID, "id", "environment")
        _emit_sim(messages, t, "sensor.frame_ref", int(round(t / DT)), "index", "sensor")
        _emit_sim(messages, t, "requirement.collision", 1.0 if st.collided else 0.0, "bool", "requirement")
        _emit_sim(messages, t, "requirement.ttc_s", round(ttc, 6), "s", "requirement")
        messages.append(
            {
                "t": round(t + delay_s, 6),
                "topic": "perception.lead_distance_m",
                "value": round(perceived_distance, 6),
                "unit": "m",
                "module": "perception",
                "clock_domain": "sensor",
                "alignment_offset_s": round(delay_s, 6),
            }
        )
        messages.append(
            {
                "t": round(t + delay_s, 6),
                "topic": "perception.lead_decel_mps2",
                "value": perceived_decel,
                "unit": "m/s^2",
                "module": "perception",
                "clock_domain": "sensor",
                "alignment_offset_s": round(delay_s, 6),
            }
        )
        messages.append(
            {
                "t": round(t + delay_s, 6),
                "topic": "perception.lead_speed_mps",
                "value": round(perceived_speed, 6),
                "unit": "m/s",
                "module": "perception",
                "clock_domain": "sensor",
                "alignment_offset_s": round(delay_s, 6),
            }
        )

        st.history.append((t, st.distance, true_lead_decel))
        st.commands.append((t, planned))

        if not st.collided:
            next_ego = max(0.0, st.ego_v - applied * DT)
            next_lead = max(0.0, st.lead_v - true_lead_decel * DT)
            st.distance = st.distance + (next_lead - next_ego) * DT
            st.ego_v = next_ego
            st.lead_v = next_lead
        t = round(t + DT, 3)

    channels = [
        {"topic": "perception.lead_distance_m", "clock_domain": "sensor", "unit": "m"},
        {"topic": "planning.target_decel_mps2", "clock_domain": "sim", "unit": "m/s^2"},
        {"topic": "control.brake_decel_mps2", "clock_domain": "sim", "unit": "m/s^2"},
        {"topic": "requirement.collision", "clock_domain": "sim", "unit": "bool"},
        {"topic": "environment.sensor_delay_ms", "clock_domain": "sim", "unit": "ms"},
    ]
    manifest = {
        "scenario_id": SCENARIO_ID,
        "requirement_id": REQUIREMENT_ID,
        "baseline_run_id": RUN_ID,
        "seed": SEED,
        "simulator": "carla-synthetic-stand-in",
        "scenario_format": "OpenSCENARIO",
        "ego_speed_kmh": EGO_SPEED_KMH,
        "cut_in_distance_m": cut_in_distance_m,
        "lead_decel_mps2": LEAD_DECEL,
        "map_hash": MAP_ID,
        "vehicle_hash": VEHICLE_ID,
        "build_hash": BUILD_HASH,
        "image_digest": IMAGE_DIGEST,
        "reference_planning_digest": REFERENCE_DIGEST,
        "module_digests": {
            "perception": "sha256:perception-demo",
            "planning": BUILD_HASH,
            "control": "sha256:control-demo",
            "environment": "sha256:env-demo",
        },
        "hardware": {"gpu": "none-local-demo", "instance_type": "local"},
        "timing": {"dt_s": DT, "sensor_delay_s": SENSOR_DELAY_S},
        "actuator_lag_s": actuator_lag_s,
        "expected_behavior": "끼어든 차와 충돌하지 않을 것",
        "ttc_limit_s": TTC_LIMIT_S,
    }
    return GeneratedLog(
        messages=messages,
        failure_time_s=st.collision_t,
        duration_s=T_END,
        channels=channels,
        manifest=manifest,
    )


def _lookup_command(commands: list[tuple[float, float]], t_query: float) -> float:
    found = 0.0
    seen = False
    for ts, value in commands:
        if ts <= t_query + 1e-9:
            found = value
            seen = True
        else:
            break
    return found if seen else 0.0


def _emit_sim(messages: list[dict], t: float, topic: str, value, unit: str, module: str) -> None:
    messages.append(
        {
            "t": t,
            "topic": topic,
            "value": value,
            "unit": unit,
            "module": module,
            "clock_domain": "sim",
            "alignment_offset_s": 0.0,
        }
    )
