"""The page the next developer reads. Everything except the agent's own text is filled in from stored results."""

from __future__ import annotations

from handoff.reproduction import EXPERIMENTS, reproduced

STATUS = {"supported": "맞음", "rejected": "아님", "inconclusive": "판단 못 함", "waiting_for_approval": "승인 대기",
          "waiting_for_result": "결과 대기", "declined": "실행 안 함 (거절)"}
LAYER = {"perception": "인지", "planning": "판단", "control": "제어", "environment": "환경", "none": "찾지 못함 또는 해당 없음",
         "shared": "로컬과 SIL 공통", "failed": "답을 내지 못함"}


def ending(run: dict) -> str:
    if run["verdict"] == "FAIL":
        return f"충돌 {run['contact_s']}초, 상대속도 {run['contact_speed_mps']} m/s"
    luck = " (이유 없이 먼저 제동)" if run.get("phantom_brake") else ""
    return f"통과, 최소 간격 {run['min_gap_m']} m{luck}"


def proof(name: str, evidence: dict | None) -> str:
    if not evidence or "command" in evidence:
        return "-"
    if "not_run" in evidence:
        return f"실행하지 못함: {evidence['not_run']}"
    if name == "reproduce":
        again = evidence["sil_conditions"]
        shift = again["contact_shift_s"]
        return f"{again['simulator']}: {ending(again)}" + ("" if shift is None else f", 기록과 {shift:+.3f}초 차이")
    if name == "replay_software":
        return (f"기록된 입력 {evidence['ticks']}개: 제동 요청 {evidence['brake_request_s']}초 (기록 {evidence['recorded_brake_request_s']}초), "
                f"요청 감속 차이 최대 {evidence['largest_request_difference_mps2']} m/s²")
    if name == "sil_simulator_local":
        return f"{evidence['simulator']}: {'충돌' if evidence['verdict'] == 'FAIL' else '통과'}"
    luck = f", 이유 없는 제동 {evidence['braked_for_no_reason']}번" if evidence["braked_for_no_reason"] else ""
    return f"이 조건만 빼고 {evidence['runs']}번 실행, {evidence['collided']}번 충돌{luck}"


def todo(view: dict) -> list[str]:
    key, experiments = view["capsule_key"], view["experiments"]
    run = experiments.get("sil_simulator_local", {})
    out = []
    if run.get("status") == "waiting_for_approval":
        out.append(f"테스트팀 시뮬레이터 실행을 승인하거나 거절한다: `python -m handoff.cli decide {key} approve --by 이름` (거절은 `decline`)")
    if run.get("status") == "waiting_for_result":
        out.append(f"테스트팀 PC에서 `{run['evidence']['command']}`를 실행하고 결과를 넣는다: `python -m handoff.cli result {key} 파일.json`")
    if run.get("status") == "declined":
        out.append("SIL 조건 없이도 테스트팀 시뮬레이터에서 충돌하는지는 확인하지 않았다")
    if experiments:
        out.append("개발자가 근본 원인과 고칠 곳을 정한다")
    return out or ["없음"]


def markdown(view: dict) -> str:
    result, experiments = view["result"], view["experiments"]
    if "experiments" not in view["diagnoses"]:
        return f"# 인계: {view['scenario']}\n\n아직 조사가 끝나지 않았다 (상태: {view['status']}).\n"
    final, agent, rules = (view["diagnoses"][source] for source in ("experiments", "agent", "rules"))
    lines = [
        f"# 인계: {view['title']} ({view['parameter']} = {view['parameter_value']:g}, seed {view['seed']})", "",
        f"- 캡슐 `{view['capsule_key']}`",
        f"- 실험 결론: **{LAYER[final['primary_layer']]}**. {final['summary']}",
        "- 근본 원인: 개발자가 정한다", "",
        "## 실행 결과", "", "| 실행 | 결과 | 제동 요청 |", "|---|---|---|",
        *(f"| {name}, {side['simulator']} | {ending(side)} | {side['brake_request_s']}초 |" for name, side in (("로컬", result["local"]), ("SIL", result["sil"]))),
    ]
    if view["investigation"]:
        lines += ["", "## 테스트팀 조사 에이전트가 넘긴 것", "", view["investigation"]["summary"]]
        suspicions = view["investigation"]["suspicions"]
        if suspicions:
            lines += ["", "| 의심한 순서 | 추측 | 확인할 실험 | 실험 결과 |", "|---|---|---|---|"]
            for i, s in enumerate(suspicions, start=1):
                lines.append(f"| {i} | {s['claim']} | {EXPERIMENTS[s['experiment']][1]} | **{STATUS[experiments[s['experiment']]['status']]}** |")
            lines += ["", "> 추측은 실험 전에 쓴 것이고 결론에 쓰지 않았다. 추측에 없는 실험도 모두 실행했다."]
    if experiments:
        lines += ["", "## 실험", "", "| 확인한 문장 | 영역 | 판정 | 근거 |", "|---|---|---|---|"]
        for name in EXPERIMENTS:
            row = experiments[name]
            who = f" ({row['decided_by']})" if row["decided_by"] else ""
            lines.append(f"| {row['claim']} | {LAYER.get(EXPERIMENTS[name][0], '-')} | **{STATUS[row['status']]}**{who} | {proof(name, row['evidence'])} |")
        if not reproduced(experiments["reproduce"]["evidence"] or {}):
            lines += ["", "> 같은 충돌을 만들지 못했으므로 조건을 뺀 실험은 근거로 쓰지 않았다."]
    meta = agent["meta"]
    lines += ["", f"## 개발팀 재현 에이전트의 설명 ({meta.get('model', '-')})", ""]
    if agent["primary_layer"] == "failed":
        lines.append(f"에이전트가 답을 내지 못했다: {agent['summary']}. 위의 실험 결론은 에이전트 없이 나온 것이다.")
    else:
        lines += [f"**{LAYER[agent['primary_layer']]}**. {agent['summary']}", "", *(f"- {LAYER[h['layer']]}: {h['claim']}" for h in agent["hypotheses"])]
        if agent["primary_layer"] != final["primary_layer"]:
            lines += ["", f"> 실험 결론({LAYER[final['primary_layer']]})과 다르다. 실험 결론을 따른다."]
        lines += ["", "> 모델 없이 규칙이 만든 글이다 (mock)." if meta.get("model") == "mock" else "> 모델이 쓴 글이다. 도구 결과에 없는 숫자와 근거 번호는 걸러졌지만 문장의 뜻은 검사하지 않았다."]
    lines += ["", "## 남은 일", "", *(f"- {item}" for item in todo(view)), "", "## 기록", "",
              f"- 규칙 진단: {LAYER[rules['primary_layer']]}",
              f"- 프롬프트 {meta.get('prompt_version')}, 모델 호출 {meta.get('turns')}번, 도구 호출 {meta.get('tool_calls')}번, "
              f"반려 {meta.get('rejections')}번, 토큰 {meta.get('tokens')}, {meta.get('seconds')}초, 시뮬레이션 {final['meta'].get('simulations', 0)}번"]
    return "\n".join(lines) + "\n"
