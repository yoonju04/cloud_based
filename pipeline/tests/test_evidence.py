import statistics

from handoff.evidence import _windows
from handoff.models import Tick
from handoff.policy import PolicyBroker


def _brake_trace(decel: float, n: int = 40) -> list[Tick]:
    ticks = []
    for i in range(n):
        t = round(i * 0.025, 4)
        ticks.append(Tick(
            t=t,
            ego_speed=20 - decel * t,
            request=-decel,
            visible=["Other"],
            sensor_frame=True,
            cars={"Other": {"gap": 10 - t, "lateral": 0, "speed": 8}},
        ))
    return ticks


def test_sustained_deceleration_excludes_the_impact_sample():
    ticks = _brake_trace(4.0)
    contact = ticks[-1].t
    ticks[-1].ego_speed = 0.0
    pre = _windows(ticks, start_at=0.0, end_before=contact)
    whole = _windows(ticks, start_at=0.0, end_before=None)
    assert pre
    assert statistics.median(pre) == pytest_approx(4.0)
    assert max(whole) > statistics.median(pre) + 5


def test_policy_allows_own_capsule_and_denies_cross_capsule_and_unknown_tools():
    broker = PolicyBroker()
    assert broker.authorize("braking_metrics", {"capsule_key": "cap_a"}, "cap_a").allowed
    cross = broker.authorize("read_results", {"capsule_key": "cap_other"}, "cap_a")
    assert not cross.allowed
    assert "cross-capsule" in cross.reason
    unknown = broker.authorize("export_raw_capsule", {"capsule_key": "cap_a"}, "cap_a")
    assert not unknown.allowed
    long_slice = broker.authorize("slice_pre_contact", {"capsule_key": "cap_a", "before_s": 30}, "cap_a")
    assert not long_slice.allowed
    assert broker.authorize("slice_pre_contact", {"capsule_key": "cap_a", "before_s": 2}, "cap_a").allowed


def pytest_approx(value: float):
    import pytest
    return pytest.approx(value, abs=0.2)
