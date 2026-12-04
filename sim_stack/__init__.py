"""Local stand-in for the autonomy stack used by the AEB cut-in fixture.

P0 generates the SIL log from these functions. P1 replays them open-loop.
P2's local runner swaps the reference planning function. This is not CARLA.
"""

from sim_stack.aeb import (
    A2A_EXTRA_LOOKBACK_S,
    ACTUATOR_LAG_S,
    BUG_DECEL,
    CUT_IN_DISTANCE_M,
    DELAY_NORMAL_LIMIT_MS,
    DISTANCE_GATE_M,
    EGO_SPEED_KMH,
    LEAD_DECEL,
    PERCEPTION_TOLERANCE_M,
    POST_S,
    PRE_S,
    REQUIRED_DECEL,
    REQUIREMENT_ID,
    RUN_ID,
    SCENARIO_ID,
    REPLAY_CUT_IN_DISTANCE_M,
    SEED,
    SENSOR_DELAY_S,
    generate_log,
    planning_buggy,
    planning_reference,
    required_decel,
)

__all__ = [
    "A2A_EXTRA_LOOKBACK_S",
    "ACTUATOR_LAG_S",
    "BUG_DECEL",
    "CUT_IN_DISTANCE_M",
    "DELAY_NORMAL_LIMIT_MS",
    "DISTANCE_GATE_M",
    "EGO_SPEED_KMH",
    "LEAD_DECEL",
    "PERCEPTION_TOLERANCE_M",
    "POST_S",
    "PRE_S",
    "REQUIRED_DECEL",
    "REQUIREMENT_ID",
    "RUN_ID",
    "SCENARIO_ID",
    "REPLAY_CUT_IN_DISTANCE_M",
    "SEED",
    "SENSOR_DELAY_S",
    "generate_log",
    "planning_buggy",
    "planning_reference",
    "required_decel",
]
