"""Failure capsule: one local run paired with the SIL run of the same scenario.

A capsule is a folder (manifest, result, telemetry). The JSON Schema exported
from `CapsuleFile` is `schema/capsule.schema.json`. Telemetry is CSV and
Parquet today. MCAP is a later encoding of the same columns.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, model_validator

SCHEMA_VERSION = "1.0"
Outcome = Literal["perception", "planning", "control", "environment", "none", "shared"]
Layer = Literal["perception", "planning", "control", "environment"]


class RealismSettings(BaseModel):
    name: str
    line_of_sight: bool = False
    lidar_hz: float = 40.0
    position_noise_m: float = 0.0
    brake_dead_time_s: float = 0.0
    brake_jerk_mps3: float | None = None
    friction_g: float | None = None


class SensorSettings(BaseModel):
    line_of_sight: bool
    lidar_hz: float
    position_noise_m: float


class Vehicle(BaseModel):
    length_m: float
    width_m: float
    ego_speed_mps: float
    mass_kg: float | None = None


class ScenarioInfo(BaseModel):
    key: str
    title: str = ""
    title_en: str = ""
    parameter: str
    parameter_value: float
    event_s: float | None = None


class CodeVersions(BaseModel):
    stack: str
    fidelity_revision: str
    converter: str
    telemetry: str = "csv+parquet (mcap later)"


class AdapterStamp(BaseModel):
    """Which simulator adapter produced a run (handoff.simadapters): simulator id + adapter version."""

    simulator_id: str
    adapter: str
    adapter_version: str
    simulator_label: str = ""
    canonical_schema: str = "1.0"


class Manifest(BaseModel):
    schema_version: str = SCHEMA_VERSION
    capsule_key: str
    idempotency_key: str
    tenant_id: str = "demo"
    scenario: ScenarioInfo
    seed: int
    local_seed: int
    backend: str
    simulator: str
    modes: list[Literal["local", "sil"]] = Field(default_factory=lambda: ["local", "sil"])
    vehicle: Vehicle
    sensor: dict[str, SensorSettings]
    realism: dict[str, RealismSettings]
    code_versions: CodeVersions
    sources: dict[str, str]
    # local/sil -> the adapter that produced that side (empty on capsules made before the adapter layer)
    adapters: dict[str, AdapterStamp] = Field(default_factory=dict)


class SideResult(BaseModel):
    mode: Literal["local", "sil"]
    verdict: Literal["PASS", "FAIL"]
    collision: bool
    contact_s: float | None = None
    contact_speed_mps: float | None = None
    min_gap_m: float | None = None
    brake_request_s: float | None = None
    phantom_brake: bool = False
    first_seen_s: dict[str, float] = Field(default_factory=dict)
    simulator: str = ""
    notes: dict = Field(default_factory=dict)

    @model_validator(mode="after")
    def collision_matches_verdict(self) -> "SideResult":
        self.collision = self.verdict == "FAIL"
        return self


class PairedResult(BaseModel):
    local: SideResult
    sil: SideResult


class CarSample(BaseModel):
    gap: float
    lateral: float
    speed: float


class Tick(BaseModel):
    t: float
    ego_speed: float
    request: float
    visible: list[str]
    sensor_frame: bool
    cars: dict[str, CarSample]


class Capsule(BaseModel):
    """A capsule loaded into memory: manifest, both outcomes, both traces."""

    manifest: Manifest
    result: PairedResult
    local_ticks: list[Tick]
    sil_ticks: list[Tick]

    def ticks(self, mode: str) -> list[Tick]:
        if mode == "local":
            return self.local_ticks
        if mode == "sil":
            return self.sil_ticks
        raise KeyError(mode)


class CapsuleFile(BaseModel):
    """On-disk capsule. Telemetry bytes live in the files named here."""

    manifest: Manifest
    result: PairedResult
    telemetry_files: list[str] = Field(
        default_factory=lambda: [
            "telemetry/local.csv",
            "telemetry/sil.csv",
            "telemetry/local.parquet",
            "telemetry/sil.parquet",
        ]
    )


class Hypothesis(BaseModel):
    layer: Layer
    claim: str
    evidence_ids: list[str]
    confidence: float = Field(ge=0.0, le=1.0)


class Diagnosis(BaseModel):
    primary_layer: Outcome
    summary: str
    hypotheses: list[Hypothesis] = Field(default_factory=list)


class Suspicion(BaseModel):
    """A guess of the investigation agent, and the experiment that would check it."""

    experiment: Literal["remove_sight", "remove_sensor", "replay_software", "remove_brake", "sil_simulator_local"]
    claim: str
    evidence_ids: list[str]
    confidence: float = Field(ge=0.0, le=1.0)


class Investigation(BaseModel):
    """What the test team's side hands over: which evidence, and what it suspects."""

    summary: str
    evidence_ids: list[str]
    suspicions: list[Suspicion] = Field(default_factory=list)
