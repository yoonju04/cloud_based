"""Hypothesis lifecycle and the root-cause guard.

The concept draft updates a hypothesis to 지지 / 기각 / 미정.
`proposed` is the draft's 검증 전 initial hypothesis, and `testing` covers
the time an experiment is actually running. Those two are taken from the
data-model note because the concept draft does not name them.

`root_cause` stays null until a person confirms a supported hypothesis.
Agents never call that confirmation.
"""

from __future__ import annotations

from sil_core.errors import PlatformError

# proposed: 검증 전, testing: 실험 중, supported: 지지,
# rejected: 기각, inconclusive: 미정
ALLOWED_TRANSITIONS: dict[str, set[str]] = {
    "proposed": {"testing", "rejected", "inconclusive"},
    "testing": {"supported", "rejected", "inconclusive"},
    "supported": set(),
    "rejected": set(),
    "inconclusive": {"testing", "rejected", "supported"},
}

STATE_LABELS = {
    "proposed": "검증 전",
    "testing": "실험 중",
    "supported": "지지",
    "rejected": "기각",
    "inconclusive": "미정",
}


def assert_transition(current: str, target: str) -> None:
    if target == current:
        return
    allowed = ALLOWED_TRANSITIONS.get(current, set())
    if target not in allowed:
        raise PlatformError(
            "invalid_transition",
            f"가설 상태를 {current}에서 {target}으로 바꿀 수 없다",
            status=409,
        )


def assert_can_confirm(*, state: str, acknowledge: bool) -> None:
    if not acknowledge:
        raise PlatformError(
            "acknowledge_required",
            "개발자 확인(acknowledge=true) 없이 root_cause를 기록할 수 없다",
            status=400,
        )
    if state != "supported":
        raise PlatformError(
            "hypothesis_not_supported",
            "지지(supported) 상태가 아닌 가설은 근본 원인으로 확정할 수 없다",
            status=409,
        )
