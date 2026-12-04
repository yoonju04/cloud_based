"""근거 검증·인계 카드.

Assembles confirmed facts, uncertainties, and remaining work from the
records already stored. It does not decide the root cause and it does
not call Jira.
"""

from __future__ import annotations

from sil_core.rules import STATE_LABELS


MODULE_LABELS = {
    "perception": "인지",
    "planning": "판단",
    "control": "제어",
    "environment": "환경/시스템 SW",
}


def assemble_card(*, document: dict, hypotheses: list, experiments: list) -> dict:
    context = document["failure_context"]
    facts = [
        f"{context['requirement_id']} · {context['observed_behavior']}",
        "기대 동작: " + context["expected_behavior"],
    ]
    for experiment in experiments:
        result = experiment.result or {}
        if experiment.dedupe_key == "repro:aeb-137":
            facts.append(result.get("summary") or "재현 실험을 기록했다.")
        if experiment.dedupe_key == "compare:planning-reference" and experiment.verdict == "pass":
            facts.append("판단 모듈만 참조 버전으로 교체한 실험은 요구사항 PASS.")
        if experiment.dedupe_key == "compare:planning-reference" and experiment.verdict == "fail":
            facts.append("판단 모듈 교체 실험도 요구사항 FAIL.")
    for hypothesis in hypotheses:
        if hypothesis.dedupe_key == "initial:signal":
            continue
        label = MODULE_LABELS.get(hypothesis.target_module, hypothesis.target_module)
        facts.append(f"{label} — {STATE_LABELS.get(hypothesis.state, hypothesis.state)}: {hypothesis.rationale}")
    return {
        "phase": "P2",
        "implementation": "local-stub",
        "requirement_id": context["requirement_id"],
        "scenario_id": context["scenario_id"],
        "revision": document["revision"],
        "to_team": "판단팀",
        "to_module": "planning",
        "from_team": document.get("owner") or "sil-team",
        "confirmed_facts": facts,
        "uncertainties": [
            "root_cause는 개발자가 확정하기 전까지 null이다.",
            "참조 버전으로 바꿔 PASS가 나와도 판단 결함으로 확정하지 않는다. 상호작용은 아직 나누지 않았다.",
            "닫힌 루프 재실행은 로컬 기구학 스탠드인이며 CARLA·esmini 재실행이 아니다.",
        ],
        "remaining_work": [
            "판단 모듈의 15m 미만·급감속 분기를 개발자가 검토한다.",
            "다른 시드에서 같은 교체 실험을 반복한다.",
            "원인 확정과 코드 수정은 에이전트가 하지 않는다.",
        ],
        "root_cause": None,
        "acceptance_status": "pending",
    }
