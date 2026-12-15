"""The canonical data every adapter produces: what the Canonical Investigation Capsule is made of.

Signals have one name and one SI unit whatever simulator produced them. The capsule already keeps
telemetry in this form (handoff.models.Tick: t, ego_speed, request, visible, sensor_frame, cars{gap,
lateral, speed}); this module names those columns, gives their units, converts foreign units into
them, and holds the canonical scenario and verdict the analysis reads. Nothing here imports a
simulator.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from handoff.models import AdapterStamp, SideResult, Tick

CANONICAL_SCHEMA_VERSION = "1.0"


class Signal(BaseModel):
    name: str  # canonical name
    unit: str  # SI unit ("" for flags and lists)
    column: str  # where it lives in a capsule Tick / telemetry CSV
    description: str


# The canonical signal dictionary. Per-target signals repeat for every other car (target = its name).
SIGNALS: dict[str, Signal] = {s.name: s for s in [
    Signal(name="time", unit="s", column="t", description="시뮬레이션 시간 (스텝 0에서 0)"),
    Signal(name="ego.speed", unit="m/s", column="ego_speed", description="자차 종방향 속도"),
    Signal(name="ego.accel_request", unit="m/s^2", column="request", description="스택이 낸 가속도 요청 (음수 = 제동)"),
    Signal(name="perception.visible", unit="", column="visible", description="이번 스텝에 센서에 보인 대상 이름"),
    Signal(name="perception.sensor_frame", unit="", column="sensor_frame", description="이번 스텝에 새 센서 프레임이 왔는지"),
    Signal(name="target.gap", unit="m", column="cars.<name>.gap", description="자차 앞 범퍼 ~ 대상 뒤 범퍼 거리 (음수 = 겹침)"),
    Signal(name="target.lateral", unit="m", column="cars.<name>.lateral", description="대상 중심의 자차 기준 횡방향 거리"),
    Signal(name="target.speed", unit="m/s", column="cars.<name>.speed", description="대상 종방향 속도"),
]}

# Canonical KPI of one run (simulator-independent, handoff.kpi_eval).
METRICS: dict[str, str] = {
    "verdict": "PASS/FAIL (충돌 여부 + 이유 없는 조기 제동이면 FAIL)",
    "contact_s": "충돌 시각 [s]",
    "contact_speed_mps": "충돌 직전 상대속도 [m/s]",
    "min_gap_m": "내 차로 안의 대상과의 최소 간격 [m]",
    "min_ttc_s": "최소 TTC [s] (내 차로 안, 접근 중일 때 gap / 상대속도)",
    "brake_request_s": "처음 제동을 요청한 시각 [s]",
    "phantom_brake": "사건 전에 제동했는지 (그런 PASS는 운)",
}

# Foreign unit -> (canonical unit, factor). value_canonical = value * factor.
UNITS: dict[str, tuple[str, float]] = {
    "s": ("s", 1.0), "ms": ("s", 1e-3), "us": ("s", 1e-6),
    "m": ("m", 1.0), "cm": ("m", 1e-2), "mm": ("m", 1e-3), "km": ("m", 1e3),
    "m/s": ("m/s", 1.0), "km/h": ("m/s", 1 / 3.6), "kph": ("m/s", 1 / 3.6), "mph": ("m/s", 0.44704),
    "m/s^2": ("m/s^2", 1.0), "m/s2": ("m/s^2", 1.0), "g": ("m/s^2", 9.80665),
}


def to_canonical_unit(value: float, unit: str) -> tuple[float, str]:
    """A value in a simulator's unit, in the canonical SI unit. Unknown units are an error, never guessed."""
    try:
        target, factor = UNITS[unit.strip()]
    except KeyError as exc:
        raise ValueError(f"모르는 단위예요: {unit!r} (canonical 변환표: {', '.join(sorted(UNITS))})") from exc
    return value * factor, target


class CanonicalScenario(BaseModel):
    """What the platform asks a simulator to run: an OpenSCENARIO scene at one parameter value, one seed, one condition set."""

    key: str  # cut_in, hidden_stopped_car
    parameter: str = ""
    parameter_value: float | None = None
    seed: int = 0
    level: Literal["local", "sil"] = "sil"  # local = ideal conditions, sil = the test team's realism (fidelity.realism)
    overrides: dict[str, str] = Field(default_factory=dict)  # edited stack files (repo path -> source), served by handoff.sandbox
    openscenario: str | None = None  # .xosc text (fidelity.openscenario.render) when it was asked for
    opendrive: list[str] = Field(default_factory=list)  # road files the .xosc points at


class CanonicalTelemetry(BaseModel):
    simulator: str
    adapter: AdapterStamp
    dt_s: float | None = None
    signals: list[str] = Field(default_factory=lambda: list(SIGNALS))
    ticks: list[Tick]


class CanonicalResult(BaseModel):
    """One run's outcome in the canonical form. verdict follows kpi_eval (the same rule the server and the local package use)."""

    verdict: Literal["PASS", "FAIL"]
    raw_verdict: str | None = None  # the simulator run's own collision verdict
    collision: bool
    contact_s: float | None = None
    contact_speed_mps: float | None = None
    min_gap_m: float | None = None
    min_ttc_s: float | None = None
    min_ttc_at_s: float | None = None
    brake_request_s: float | None = None
    phantom_brake: bool = False
    simulator: str = ""
    ticks: int = 0
    adapter: AdapterStamp

    def side(self, mode: Literal["local", "sil"], run: dict[str, Any]) -> SideResult:
        """The capsule's SideResult (the collision verdict, as the capsule has always stored it)."""
        return SideResult(mode=mode, verdict=run["verdict"], collision=run["verdict"] == "FAIL", contact_s=run.get("contact_s"),
                          contact_speed_mps=run.get("contact_speed_mps"), min_gap_m=run.get("min_gap_m"), brake_request_s=run.get("brake_request_s"),
                          phantom_brake=bool(run.get("phantom_brake")), first_seen_s={k: float(v) for k, v in (run.get("first_seen_s") or {}).items()},
                          simulator=str(run.get("simulator") or ""), notes=run.get("notes") or {})


def tick_of(row: dict) -> Tick:
    """A fidelity tick (already canonical names and SI units) as a capsule Tick. Same conversion as handoff.convert._tick."""
    cars = {name: {"gap": float(car["gap"]), "lateral": float(car["lateral"]), "speed": float(car["speed"])} for name, car in (row.get("cars") or {}).items()}
    return Tick(t=float(row["t"]), ego_speed=float(row["ego_speed"]), request=float(row["request"]), visible=list(row.get("visible") or []),
                sensor_frame=bool(row.get("sensor_frame")), cars=cars)
