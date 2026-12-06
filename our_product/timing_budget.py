"""Timing budget of the target vehicle computer, and the check against it.

A cloud SIL failure caused by timing is one of two things:

* the timing was within what the vehicle's ECU can also produce, so the
  software must survive it: a **code defect**, for the development team;
* the timing was worse than the vehicle can ever produce (for example a
  cloud-only logger starving the node), so the test environment is not
  realistic: an **environment problem**, back to the SIL team.

The budget is the line between them. The defaults below are a placeholder
ECU spec for the demo; a project replaces them with its own.

Delays the environment imposes (Perception latency, Planning start jitter,
Planning execution time) are compared with the budget. Data age is not:
when a newer message had already arrived, the age comes from the software
choosing an old one, not from the environment.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

from our_product import signal_analyzer as sa


@dataclass(frozen=True)
class TimingBudget:
    source: str = "target ECU timing spec (demo placeholder)"
    perception_latency_ms: float = 100.0  # sensor sample to result available
    planning_start_jitter_ms: float = 50.0  # due time to actual start
    planning_execution_ms: float = 40.0  # start to output
    planning_input_age_ms: float = 150.0  # newest consumed state must be younger than this


DEFAULT_BUDGET = TimingBudget()


def check(perception: list[dict], planning: list[dict], budget: TimingBudget = DEFAULT_BUDGET) -> dict:
    perc = [(r["receive_time"] - r["scheduled_time"]) * 1000 for r in perception]
    jitter = [(r["execution_start"] - r["scheduled_time"]) * 1000 for r in planning]
    execution = [(r["execution_end"] - r["execution_start"]) * 1000 for r in planning]
    stale = sa.stale_consumption(planning)
    ages = [r["state_snapshot"]["data_age_ms"] for r in planning if r["state_snapshot"]["data_age_ms"] is not None]
    # Age that the environment alone would produce: age of the newest message available at start.
    env_age = [_newest_age(r, perception) for r in planning]
    env_age = [a for a in env_age if a is not None]
    rows = [
        _row("perception_latency_ms", "Perception 결과 도착 지연", budget.perception_latency_ms, max(perc, default=0.0), "environment"),
        _row("planning_start_jitter_ms", "Planning 시작 지연", budget.planning_start_jitter_ms, max(jitter, default=0.0), "environment"),
        _row("planning_execution_ms", "Planning 실행 시간", budget.planning_execution_ms, max(execution, default=0.0), "environment"),
        _row("available_input_age_ms", "도착해 있던 최신 입력의 나이", budget.planning_input_age_ms, max(env_age, default=0.0), "environment"),
        _row("consumed_input_age_ms", "Planning이 실제 소비한 입력의 나이", budget.planning_input_age_ms, max(ages, default=0.0), "software"),
    ]
    env_over = [r for r in rows if r["side"] == "environment" and not r["within"]]
    if env_over:
        classification, route = "environment_problem", "SIL 팀 (테스트 환경)"
        reason = ("클라우드가 만든 지연이 차량 ECU 예산을 넘었다: " + ", ".join(f"{r['label']} {r['observed']:.0f}/{r['budget']:.0f} ms" for r in env_over)
                  + ". 실제 차에서는 생기지 않을 조건이라 테스트 환경을 먼저 고쳐야 한다.")
    elif stale:
        classification, route = "code_defect", "개발팀"
        reason = ("환경 지연은 모두 ECU 예산 안이었다. 그런데 Planning은 새 메시지가 도착해 있는데도 "
                  f"{max(ages):.0f} ms 지난 입력을 썼다. 실제 차에서도 생길 수 있는 지연에 소프트웨어가 견디지 못했다.")
    else:
        classification, route = "undetermined", "개발팀"
        reason = "환경 지연은 예산 안이고 오래된 입력 소비도 없다. 타이밍 밖의 원인을 봐야 한다."
    return {"budget": asdict(budget), "rows": rows, "classification": classification, "route_to": route, "reason": reason}


def _row(key, label, budget, observed, side):
    return {"key": key, "label": label, "budget": budget, "observed": round(observed, 1), "within": observed <= budget + 1e-6, "side": side}


def _newest_age(planning_row: dict, perception: list[dict]) -> float | None:
    start = planning_row["execution_start"]
    arrived = [p for p in perception if p["receive_time"] <= start + 1e-9]
    if not arrived:
        return None
    newest = max(arrived, key=lambda p: p["scheduled_time"])
    return (start - newest["scheduled_time"]) * 1000
