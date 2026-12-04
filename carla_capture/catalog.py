"""Declarative signal catalog.

The generic template (distance, perception, braking threshold, target speed,
brake command, per-module time) is kept so an engineer can ask for those
channels. The default lanes are the ones that exist on the MPC→LQR stack and
show the handover fault.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class SignalSpec:
    topic: str
    label: str
    unit: str
    template: str
    purpose: str
    classification: str = "standard"
    default_lane: bool = False


CATALOG: tuple[SignalSpec, ...] = (
    SignalSpec(
        "lane_offset_m",
        "실제 횡오차",
        "m",
        "actual_distance",
        "차선 중심에서 얼마나 벗어났나. 조향이 필요했는지를 본다.",
        default_lane=True,
    ),
    SignalSpec(
        "tracking_error_m",
        "제어기가 본 횡오차",
        "m",
        "perception_distance",
        "MPC가 경로 대비로 계산한 횡오차. 입력이 맞았는지 실제 횡오차와 비교한다.",
        default_lane=True,
    ),
    SignalSpec(
        "lead_distance_m",
        "선행차 실제 거리",
        "m",
        "actual_distance",
        "제동이 필요했나. 이 스택의 PDM 런에는 없는 채널이라 요청해야 한다.",
    ),
    SignalSpec(
        "perceived_lead_distance_m",
        "인지 거리",
        "m",
        "perception_distance",
        "인지 모듈이 보고한 거리. 특권 플래너에는 별도 인지 거리가 없다.",
    ),
    SignalSpec(
        "supervisor_threshold_m",
        "이탈 기준",
        "m",
        "braking_threshold",
        "감독기가 MPC를 버리는 횡오차 기준이 맞았나.",
    ),
    SignalSpec(
        "target_speed_mps",
        "목표 속도",
        "m/s",
        "target_speed",
        "종방향 조건이 낸 목표 속도.",
    ),
    SignalSpec(
        "brake",
        "브레이크 명령",
        "0-1",
        "brake_command",
        "제어가 제동 명령을 맞게 계산했나.",
        default_lane=True,
    ),
    SignalSpec(
        "steer_applied_rad",
        "적용 조향",
        "rad",
        "steer_command",
        "실제로 바퀴에 들어간 조향. MPC→LQR 인계 전후를 본다.",
        default_lane=True,
    ),
    SignalSpec(
        "mpc_elapsed_ms",
        "MPC 처리 시간",
        "ms",
        "module_timestamp",
        "MPC가 제어 주기 안에 끝났나.",
    ),
    SignalSpec(
        "step_time_s",
        "틱 처리 시간",
        "s",
        "module_timestamp",
        "그 틱의 모듈 전체가 걸린 시간.",
    ),
    SignalSpec(
        "measured_speed_mps",
        "실제 속력",
        "m/s",
        "target_speed",
        "그때 차의 속력.",
    ),
    SignalSpec(
        "raw.camera",
        "원본 카메라",
        "blob",
        "camera",
        "전방 영상 원본. 기밀로 두고 승인 후에만 연다.",
        classification="confidential",
    ),
)


def spec_for(topic: str) -> SignalSpec | None:
    for item in CATALOG:
        if item.topic == topic:
            return item
    return None


def default_lanes() -> list[str]:
    return [item.topic for item in CATALOG if item.default_lane]
