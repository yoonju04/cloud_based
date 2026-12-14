"""The four adapter interfaces of the Simulator Adapter Layer, and what a simulator declares about itself.

Names follow the two dSPACE-side references (docs/simulator-adapter-layer.md):
* ASAM XIL Testbench, MAPort: LoadConfiguration/Configure, StartSimulation/StopSimulation, getState
  (eDISCONNECTED, eSIMULATION_STOPPED, eSIMULATION_RUNNING), Read/Write of model variables,
  CreateCapture -> setVariables -> Start -> Fetch/getCaptureResult.
* SIMPHERA REST: items addressed by identifier in a project (scenarios, test suites with parameter
  variation into concrete test cases, executions, results).

ScenarioAdapter  canonical scenario (OpenSCENARIO + parameter + seed + conditions) -> the simulator's input
ExecutionAdapter start / status / stop of one run, synchronous or through a job queue (RunHandle)
TelemetryAdapter the simulator's signals -> canonical time series (canonical names, SI units)
ResultAdapter    the simulator's outcome -> canonical verdict and metrics (contact, min gap, TTC)
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Literal

from handoff.models import AdapterStamp
from handoff.simadapters.canonical import CANONICAL_SCHEMA_VERSION, CanonicalResult, CanonicalScenario, CanonicalTelemetry

Status = Literal["poc_connected", "internal", "integration_candidate"]
RunState = Literal["queued", "running", "done", "failed"]
STATUS_LABEL: dict[str, str] = {"poc_connected": "현재 PoC · 연결됨", "internal": "내부 기준 월드", "integration_candidate": "통합 후보 · 미연결"}


class NotConnected(RuntimeError):
    """The simulator is mapped but not connected to this platform. Nothing ran; no result exists."""

    code = "not_connected"

    def __init__(self, simulator_id: str, operation: str, why: str) -> None:
        self.simulator_id, self.operation, self.why = simulator_id, operation, why
        super().__init__(f"{simulator_id}: {operation} — 연결되지 않았어요 ({why}). 실행도 결과도 만들지 않았어요.")


class NotSupported(RuntimeError):
    """The connected simulator's adapter does not offer this operation (for example stopping a queued CARLA job)."""


@dataclass
class Capabilities:
    scenario_formats: list[str]
    execution: list[Literal["sync", "queue"]]
    can_stop: bool
    telemetry: str
    video: str
    conditions: list[str] = field(default_factory=lambda: ["local", "sil"])
    sensors: str = ""

    def as_dict(self) -> dict:
        return asdict(self)


@dataclass
class RunContext:
    """Where a run lands: the server's services and tenant, who asked, and for which case/version (None for handovers)."""

    services: Any = None
    tenant: str = "demo"
    by: str = "platform"
    capsule_key: str | None = None
    version: str | None = None
    origin: str = "handover"
    extra: dict = field(default_factory=dict)


@dataclass
class RunHandle:
    simulator_id: str
    run_id: str
    mode: Literal["sync", "queue"]
    state: RunState
    message: str = ""
    native: dict = field(default_factory=dict)  # the simulator's own run record (job row, run JSON)

    def as_dict(self) -> dict:
        return asdict(self)


class ScenarioAdapter(ABC):
    formats: tuple[str, ...] = ()

    @abstractmethod
    def prepare(self, scenario: CanonicalScenario) -> dict:
        """The simulator's input for this scenario (what it loads before StartSimulation / what a job carries)."""


class ExecutionAdapter(ABC):
    modes: tuple[str, ...] = ()

    @abstractmethod
    def start(self, scenario: CanonicalScenario, ctx: RunContext) -> RunHandle:
        """Start one run. sync adapters return a finished handle; queue adapters return the queued job."""

    @abstractmethod
    def status(self, run_id: str, ctx: RunContext) -> RunHandle:
        ...

    def stop(self, run_id: str, ctx: RunContext) -> RunHandle:
        raise NotSupported("이 시뮬레이터 어댑터는 실행 중단을 지원하지 않아요")


class TelemetryAdapter(ABC):
    # simulator signal -> canonical signal name (handoff.simadapters.canonical.SIGNALS)
    signal_map: dict[str, str] = {}

    @abstractmethod
    def to_canonical(self, run: dict) -> CanonicalTelemetry:
        ...


class ResultAdapter(ABC):
    @abstractmethod
    def to_canonical(self, run: dict) -> CanonicalResult:
        ...


@dataclass
class SimulatorAdapter:
    """One simulator as the platform sees it: identity, status, the four adapters, and where its interface comes from."""

    id: str
    name: str
    version: str  # adapter version (bumped when an adapter's mapping changes)
    status: Status
    role: str  # what it is for in this platform
    interface: str  # how the platform reaches it
    scenario: ScenarioAdapter
    execution: ExecutionAdapter
    telemetry: TelemetryAdapter
    result: ResultAdapter
    capabilities: Capabilities
    matches: tuple[str, ...] = ()  # simulator label prefixes (fidelity Result.simulator) this adapter produced
    mapping: list[dict] = field(default_factory=list)  # adapter -> reference interface rows (docs + UI)
    references: list[dict] = field(default_factory=list)  # {"title", "url"}
    notes: list[str] = field(default_factory=list)
    live: Callable[[Any, str], dict] | None = None  # live status for the UI (services, tenant) -> {"ok", "label", ...}
    module: str = ""  # the module that implements it (defaults to handoff.simadapters.<id>)

    @property
    def status_label(self) -> str:
        return STATUS_LABEL[self.status]

    def stamp(self, simulator_label: str = "") -> AdapterStamp:
        return AdapterStamp(simulator_id=self.id, adapter=self.module or f"handoff.simadapters.{self.id}", adapter_version=self.version,
                            simulator_label=simulator_label, canonical_schema=CANONICAL_SCHEMA_VERSION)

    def card(self, services=None, tenant: str = "demo") -> dict:
        live = None
        if self.live is not None:
            try:
                live = self.live(services, tenant)
            except Exception as exc:  # a status probe must never break the page
                live = {"ok": False, "label": f"상태를 확인하지 못했어요: {type(exc).__name__}"}
        return {
            "id": self.id, "name": self.name, "adapter_version": self.version, "status": self.status, "status_label": self.status_label,
            "connected": self.status != "integration_candidate", "role": self.role, "interface": self.interface,
            "capabilities": self.capabilities.as_dict(), "mapping": self.mapping, "references": self.references, "notes": self.notes,
            "adapters": {k: type(getattr(self, k)).__name__ for k in ("scenario", "execution", "telemetry", "result")},
            "signal_map": getattr(self.telemetry, "signal_map", {}), "live": live,
        }
