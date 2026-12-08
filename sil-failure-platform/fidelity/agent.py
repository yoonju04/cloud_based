"""재현 에이전트. A language model drives `reproduce.Lab` and explains what it found.

The model chooses which simulator runs to make, gives its verdict, and writes the
explanation. It does not decide the outcome: `reproduced` and the needed conditions come
from the numbers (`Lab.reproduce`, `needed`). After its verdict the model gets the facts
the numbers give, and only then writes. A verdict that differs is reported as such. Without OPENAI_API_KEY the same procedure runs without the explanation.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from dataclasses import asdict

from fidelity.reproduce import CONDITIONS, NAMES, Lab, avoids, investigate, needed

DEFAULT_MODEL = "gpt-5.4-mini"
API_URL = "https://api.openai.com/v1/chat/completions"
MAX_TURNS = 14

SYSTEM = """너는 개발자 노트북에서 테스트팀의 SIL 충돌을 재현하는 에이전트다. 개발자 노트북에는 CARLA가 없고 esmini만 있다.
받은 것은 SIL 실행 기록 하나다. 기록에서 측정한 조건은 세 가지다.
- sight: 매 순간 어떤 차가 센서에 보였는지 (다른 차에 가려지면 안 보인다)
- sensor: 라이다 주기와 위치 노이즈
- brake: 브레이크가 반응하기까지의 지연, 감속이 커지는 속도, 실제로 나온 감속
할 일: (1) 이상적인 로컬에서는 왜 안 부딪히는지 확인한다. (2) 측정한 조건을 모두 넣어 같은 충돌이 나는지 본다.
(3) 조건을 하나씩 빼서 어느 조건이 없으면 충돌이 사라지는지 찾는다.
규칙:
- 숫자는 도구 결과에서만 인용한다.
- 먼저 judge로 판정하고, 돌려받은 확정된 사실만 근거로 explain을 쓴다.
- needed_conditions에는 뺐을 때 충돌이 한 번도 없었던 조건만 넣는다. 빼도 부딪힌 조건은 원인이 아니다.
- braked_for_no_reason은 헛브레이크다. 헛브레이크로 안 부딪힌 것은 안전한 통과가 아니다.
- 코드의 어느 줄이 잘못인지는 이 도구로 알 수 없으니 단정하지 않는다.
- 왜 통과하고 왜 부딪혔는지는 시각으로 설명한다: 언제 차가 보였고, 언제 제동을 요청했고, 언제 실제로 느려지기 시작했는지.
- 한국어로, 자동차 전문가가 아닌 사람도 알아듣게 쓴다. 각 글은 3문장 이내."""


def _tool(name: str, description: str, properties: dict | None = None) -> dict:
    return {"type": "function", "function": {"name": name, "description": description, "parameters": {
        "type": "object", "properties": properties or {}, "required": list(properties or {}), "additionalProperties": False}}}


_CONDITION = {"condition": {"type": "string", "enum": list(CONDITIONS)}}
TOOLS = [
    _tool("read_record", "SIL 기록: 장면, 충돌 시각과 속도, 기록에서 측정한 조건"),
    _tool("run_local", "같은 장면을 이상적인 로컬 조건으로 실행한다"),
    _tool("reproduce", "측정한 조건을 모두 넣어 실행하고 SIL 기록과 비교한다"),
    _tool("remove_condition", "조건 하나만 빼고 실행한다. 노이즈가 있으면 여러 노이즈로 반복한다", _CONDITION),
    _tool("only_condition", "이상적인 로컬에 조건 하나만 넣고 실행한다", _CONDITION),
    _tool("judge", "판정을 제출하고 확정된 사실을 돌려받는다", {
        "reproduced": {"type": "boolean"},
        "needed_conditions": {"type": "array", "items": {"type": "string", "enum": list(CONDITIONS)},
                              "description": "빼면 충돌이 사라진 조건 (collision_disappeared가 true). 여러 개일 수 있다"},
    }),
    _tool("explain", "judge 다음에 한 번, 설명을 제출한다", {
        "what_happened": {"type": "string", "description": "SIL에서 무슨 일이 있었고 이 노트북에서 재현됐는지"},
        "why_local_passed": {"type": "string", "description": "이상적인 로컬에서는 왜 통과했는지"},
        "look_at_next": {"type": "string", "description": "개발자가 다음에 확인할 것"},
    }),
]


def openai_post(body: dict, key: str) -> dict:
    request = urllib.request.Request(API_URL, json.dumps(body).encode(), {"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=90) as response:
        return json.load(response)


class Agent:
    def __init__(self, lab: Lab, on_step=lambda name, args, result: None) -> None:
        self.lab, self.on_step, self.done = lab, on_step, set()

    def call(self, name: str, args: dict) -> dict:
        lab, condition = self.lab, args.get("condition")
        if name in ("remove_condition", "only_condition") and condition not in CONDITIONS:
            return {"error": f"condition must be one of {CONDITIONS}"}
        calls = {
            "read_record": lambda: {"scene": lab.scene.title, "recorded_on": lab.record["simulator"], "contact_s": lab.record["contact_s"],
                                    "contact_speed_mps": lab.record["contact_speed_mps"], "brake_request_s": lab.record["brake_request_s"],
                                    "measured": asdict(lab.measured)},
            "run_local": lab.local, "reproduce": lab.reproduce,
            "remove_condition": lambda: {"removed": condition, "collision_disappeared": avoids(lab.without(condition)), **_plain(lab.without(condition))},
            "only_condition": lambda: {"only_condition_used": condition, **_plain(lab.only(condition))},
        }
        if name not in calls:
            return {"error": f"unknown tool {name}"}
        result = calls[name]()
        self.done.add((name, condition))
        self.on_step(name, args, result)
        return result

    def missing(self) -> str | None:
        todo = {("run_local", None), ("reproduce", None), *(("remove_condition", c) for c in CONDITIONS)} - self.done
        return ", ".join(sorted(f"{n}({c or ''})" for n, c in todo)) or None


def explain(lab: Lab, *, key: str, model: str | None = None, post=openai_post, on_step=lambda name, args, result: None) -> dict:
    """{"answer": ..., "error": ...}. One of the two is None."""
    agent, model = Agent(lab, on_step), model or os.environ.get("OPENAI_MODEL") or DEFAULT_MODEL
    messages = [{"role": "system", "content": SYSTEM},
                {"role": "user", "content": "SIL에서 충돌한 기록을 받았다. 이 노트북에서 재현하고 어느 조건 때문인지 찾아 judge로 판정하고 explain으로 설명하라."}]
    out = {"model": model, "answer": None, "error": None, "tokens": 0}
    verdict = None  # the first one counts, before the model has seen the facts
    try:
        for _ in range(MAX_TURNS):
            body = {"model": model, "messages": messages, "tools": TOOLS}
            if model.startswith(("gpt-5", "o")):
                body["reasoning_effort"] = "none"  # chat completions takes tools on gpt-5.x only without reasoning
            data = post(body, key)
            out["tokens"] += data.get("usage", {}).get("total_tokens", 0)
            message = data["choices"][0]["message"]
            messages.append({k: v for k, v in message.items() if k in ("role", "content", "tool_calls") and v is not None})
            if not message.get("tool_calls"):
                messages.append({"role": "user", "content": "judge와 explain을 호출해 끝내라."})
            for call in message.get("tool_calls") or []:
                name, args = call["function"]["name"], json.loads(call["function"]["arguments"] or "{}")
                missing = agent.missing() if name in ("judge", "explain") else None
                if missing:
                    result = {"rejected": f"아직 하지 않은 실행: {missing}"}
                elif name == "judge":
                    verdict = verdict or {"reproduced": args["reproduced"], "needed_conditions": [c for c in CONDITIONS if c in args["needed_conditions"]]}
                    result = {"facts": facts(investigate(lab))}
                elif name == "explain" and verdict is None:
                    result = {"rejected": "judge를 먼저 호출하라"}
                elif name == "explain":
                    out["answer"] = {**verdict, **{k: args[k] for k in ("what_happened", "why_local_passed", "look_at_next")}}
                    return out
                else:
                    result = agent.call(name, args)
                messages.append({"role": "tool", "tool_call_id": call["id"], "content": json.dumps(result, ensure_ascii=False)})
        out["error"] = f"{MAX_TURNS}번 안에 끝내지 못했다"
    except urllib.error.HTTPError as exc:
        out["error"] = f"HTTP {exc.code}: {exc.read().decode(errors='replace')[:200]}"
    except (OSError, KeyError, ValueError) as exc:
        out["error"] = f"{type(exc).__name__}: {exc}"
    return out


def work(lab: Lab, *, key: str | None = None, post=openai_post, on_step=lambda name, args, result: None) -> dict:
    """Numbers first, then the model's explanation checked against them."""
    key = os.environ.get("OPENAI_API_KEY", "") if key is None else key
    model = explain(lab, key=key, post=post, on_step=on_step) if key else {"model": None, "answer": None, "error": "OPENAI_API_KEY 없음", "tokens": 0}
    found = investigate(lab)  # runs the model already made are reused
    answer = model["answer"]
    model["agrees_with_numbers"] = None if answer is None else (
        answer["reproduced"] == found["reproduction"]["reproduced"] and answer["needed_conditions"] == needed(found))
    return {**found, "agent": model}


def _plain(result: dict) -> dict:
    return {k: v for k, v in result.items() if k != "conditions"}  # a list of what is left in reads like what was taken out


def counted(result: dict) -> str:
    if result["runs"] == 1:
        one = result["with_recorded_noise"]
        return "충돌" if one["verdict"] == "FAIL" else f"통과 ({one['min_gap_m']} m)"
    luck = f", 헛브레이크 {result['braked_for_no_reason']}번" if result["braked_for_no_reason"] else ""
    return f"{result['runs']}번 중 {result['collided']}번 충돌{luck}"


def facts(found: dict) -> str:
    m, r, local = found["measured"], found["reproduction"], found["local"]
    rec = r["recorded"]
    jerk = "즉시" if m["brake_jerk_mps3"] is None else f"{m['brake_jerk_mps3']} m/s³로 증가"
    long = {name: [(a, b) for a, b in spans if b - a > 0.11] for name, spans in m["hidden"].items()}
    hidden = "; ".join(f"{name} 안 보임 " + ", ".join(f"{a}–{b}초" for a, b in spans) for name, spans in long.items() if spans)
    mine = f"충돌 {r['contact_s']}초, 상대속도 {r['contact_speed_mps']} m/s" if r["verdict"] == "FAIL" else f"통과, 최소 간격 {r['min_gap_m']} m"
    return "\n".join([
        f"SIL 기록 ({found['recorded_on']}): 충돌 {rec['contact_s']}초, 상대속도 {rec['contact_speed_mps']} m/s",
        f"  제동 요청 {rec['brake_request_s']}초, 실제로 느려지기 시작 {round(rec['brake_request_s'] + m['brake_dead_time_s'], 3)}초",
        f"이상적인 로컬 ({local['simulator']}): 제동 요청 {local['brake_request_s']}초, 바로 느려짐, " + (f"통과, 최소 간격 {local['min_gap_m']} m" if local["verdict"] == "PASS" else f"충돌 {local['contact_s']}초"),
        "", "기록에서 측정한 조건",
        f"  가려짐: {hidden or '없음'}",
        f"  센서: {m['lidar_hz']:g} Hz, 위치 노이즈 {m['position_noise_m']} m",
        f"  브레이크: {m['brake_dead_time_s']}초 뒤 반응, {jerk}, 최대 {m['braking_mps2']} m/s² (기록 속도와 최대 {m['brake_fit_error_mps']} m/s 차이)",
        "", f"조건을 모두 넣은 {r['simulator']}: {mine}",
        f"  → {'재현됨' if r['reproduced'] else '재현 안 됨'}" + ("" if r["contact_shift_s"] is None else f" (충돌 시각 차이 {r['contact_shift_s']:+.3f}초)"),
        "", "조건을 바꿔 보면",
        f"  모두 넣음: {counted(found['all'])}",
        *(f"  {NAMES[c]} 빼면: {counted(found['without'][c])}   /  이것만 넣으면: {counted(found['only'][c])}" for c in CONDITIONS),
        "", "없으면 충돌이 사라지는 조건: " + (", ".join(NAMES[c] for c in found["needed"]) or "찾지 못함"),
    ])


def report(found: dict) -> str:
    lines = [facts(found)]
    agent = found["agent"]
    if agent["answer"] is None:
        return "\n".join(lines + ["", f"에이전트 설명 없음: {agent['error']}"])
    a = agent["answer"]
    lines += ["", f"에이전트 설명 ({agent['model']})", f"  무슨 일: {a['what_happened']}", f"  로컬이 통과한 이유: {a['why_local_passed']}", f"  다음에 볼 것: {a['look_at_next']}"]
    if not agent["agrees_with_numbers"]:
        lines.append(f"  주의: 에이전트의 판정(재현 {a['reproduced']}, 조건 {a['needed_conditions']})이 위 숫자와 다르다. 숫자가 맞다.")
    return "\n".join(lines)
