"""Simulator Adapter Layer: the platform talks to every simulator through four adapters.

    CARLA (현재 PoC) · esmini (현재 PoC) · VEOS (통합 후보) · SIMPHERA (통합 후보)
                              │
          Simulator Adapter Layer: Scenario · Execution · Telemetry · Result
                              │
          Canonical Investigation Capsule (handoff.models: Manifest/SideResult/Tick)
                              │
          Failure Handoff Platform (rules, experiments, AI analysis, A2A: simulator-independent)

esmini, CARLA and the internal Python world are real adapters that wrap the code paths the
server already uses (fidelity.run.run through handoff.sandbox, handoff.render/record_esmini,
the CARLA job queue in handoff.carla_jobs and runner/carla_runner.py). VEOS (ASAM XIL MAPort)
and SIMPHERA (REST) are mapped and documented but not connected: every call raises NotConnected.
See docs/simulator-adapter-layer.md.
"""

from handoff.simadapters.base import (
    Capabilities,
    ExecutionAdapter,
    NotConnected,
    NotSupported,
    ResultAdapter,
    RunContext,
    RunHandle,
    ScenarioAdapter,
    SimulatorAdapter,
    TelemetryAdapter,
)
from handoff.simadapters.canonical import CanonicalResult, CanonicalScenario, CanonicalTelemetry
from handoff.simadapters.registry import all_adapters, describe, get, provenance, resolve, stamp

__all__ = [
    "Capabilities", "ExecutionAdapter", "NotConnected", "NotSupported", "ResultAdapter", "RunContext", "RunHandle", "ScenarioAdapter",
    "SimulatorAdapter", "TelemetryAdapter", "CanonicalResult", "CanonicalScenario", "CanonicalTelemetry",
    "all_adapters", "describe", "get", "provenance", "resolve", "stamp",
]
