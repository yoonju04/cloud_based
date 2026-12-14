"""The case agent's chat: questions about one case, answered from that case's own record.

A real model (Bedrock or OpenAI) gets the case facts as context and answers in Korean. The mock
answers from the same facts by topic, so the demo and the tests run offline. Every reply may carry
actions the page can run for the user (open the code, apply the suggestion, rerun).
"""

from __future__ import annotations

import json
import re

from handoff.resources import Services

ROLE_NAME = {"dev": "개발팀", "test": "테스트팀"}
MAX_TURNS = 20


def _facts(view: dict) -> dict:
    flow = view.get("flow") or {}
    analysis = (flow.get("analyses") or [None])[-1] or {}
    sil, local = view["result"]["sil"], view["result"]["local"]
    return {
        "case": {"title": view["title"], "scenario": view["scenario"], "parameter": f"{view['parameter']}={view['parameter_value']}", "seed": view["seed"]},
        "stage": view["stage"],
        "first_run": {
            "local": {k: local.get(k) for k in ("verdict", "simulator", "min_gap_m", "brake_request_s", "contact_s")},
            "cloud_sil": {k: sil.get(k) for k in ("verdict", "simulator", "min_gap_m", "brake_request_s", "contact_s", "contact_speed_mps")},
        },
        "analysis": {k: analysis.get(k) for k in ("version", "headline", "timeline", "conditions", "cause", "proofs", "suspect", "narrative")} if analysis else None,
        "suggestion": {k: (analysis.get("suggestion") or {}).get(k) for k in ("path", "name", "from", "to", "why", "passes", "verified", "carla")} if analysis.get("suggestion") else None,
        "alternatives": analysis.get("alternatives") or [],
        "current_version": flow.get("current"),
        "versions": [{k: v.get(k) for k in ("version", "by", "why", "changed")} for v in flow.get("versions", [])],
        "reruns": [{"version": r.get("version"), "verdict": r.get("verdict"), "source": r.get("source"), "sil": (r.get("kpi") or {}).get("sil")} for r in flow.get("reruns", [])],
    }


SYSTEM = (
    "You are the failure-handoff agent inside SIMPHERA. You talk with an engineer about ONE failed SIL case. "
    "Answer in Korean, short and direct like a colleague in a chat (2-5 sentences, or a short list). "
    "Use only the facts in the CASE JSON; say so when something is not in it. Quote numbers with units, and name files, symbols and lines. "
    "Plain text: **bold** for the one or two numbers that matter and `code` for file and symbol names, no headings or tables. "
    "The user is on the {team}. Current stage: {stage}."
)


def answer(services: Services, view: dict, messages: list[dict], role: str) -> dict:
    turns = [m for m in messages if m.get("role") in ("user", "assistant") and str(m.get("content", "")).strip()][-MAX_TURNS:]
    facts = _facts(view)
    provider = services.provider
    if provider is not None and type(provider).__name__ != "MockProvider" and turns:
        system = SYSTEM.format(team=ROLE_NAME.get(role, role), stage=view["stage"]["label"]) + "\n\nCASE JSON:\n" + json.dumps(facts, ensure_ascii=False)
        try:
            out = provider.complete([{"role": "system", "content": system}, *turns], [], timeout_s=40)
            text = (out.content or "").strip()
            if text:
                return {"reply": text, "actions": _actions(turns[-1]["content"], view, role), "model": getattr(provider, "name", "model")}
        except Exception as exc:  # the mock below still answers; say why the model did not
            reply = _mock(turns, view, facts, role)
            reply["reply"] += f"\n\n(모델 호출 실패: {str(exc)[:120]})"
            return reply
    return _mock(turns, view, facts, role)


# ---------------------------------------------------------------- mock: answers by topic from the same facts

TOPICS = [
    ("fix", r"고치|고쳐|고칠|수정|제안|바꾸|바꿔|어떻게 해|해결|패치|변경"),
    ("code", r"코드|파일|어디|줄|라인|함수|변수|상수"),
    ("cause", r"왜|원인|이유|무슨 일|뭐가 문제|문제"),
    ("numbers", r"결과|수치|간격|속도|충돌|kpi|몇|언제"),
    ("conditions", r"조건|차이|로컬|현실|sil|carla|esmini|시뮬"),
    ("next", r"다음|뭐 해|할 일|상태|진행|차례|재실행|기다"),
    ("alternatives", r"다른|대안|후보|또"),
]


def _topic(text: str) -> str | None:
    low = text.lower()
    for name, pattern in TOPICS:
        if re.search(pattern, low):
            return name
    return None


def _mock(turns: list[dict], view: dict, facts: dict, role: str) -> dict:
    a = facts["analysis"]
    s = facts["suggestion"]
    sil = facts["first_run"]["cloud_sil"]
    local = facts["first_run"]["local"]
    stage = view["stage"]
    if not turns:
        return {"reply": _greeting(view, facts, role), "actions": _actions("", view, role), "model": "mock"}
    question = turns[-1]["content"]
    topic = _topic(question)
    if a is None:
        reply = "아직 AI 분석이 끝나지 않았어요. SIL 기록과 로컬 실행을 비교하는 중이에요."
    elif topic == "cause":
        reply = f"{a['cause']['text']}"
        if a.get("proofs"):
            reply += "\n\n근거:\n" + "\n".join("· " + p for p in a["proofs"])
    elif topic == "code":
        sus = a.get("suspect")
        reply = (f"{sus['path']}의 {sus['symbol']}이에요 ({', '.join(str(n) for n in sus['lines'])}번째 줄)." if sus else "짚은 코드가 없어요.")
        if s:
            reply += f" {s['name']} {s['from']} → {s['to']}로 바꾸면 통과해요."
    elif topic == "fix":
        if s:
            reply = f"{s['path'].split('/')[-1]}에서 {s['name']}을 {s['from']} → {s['to']}로 바꾸세요. {s['why']}"
            check = ["사전 실행 " + ("PASS" if s.get("passes") else "FAIL")]
            if s.get("carla"):
                check.append("CARLA " + (s["carla"]["verdict"] if s["carla"]["verdict"] == "PASS" else f"{s['carla'].get('contact_s')}초 충돌"))
            reply += "\n\n검증: " + " · ".join(check)
        else:
            reply = "이번 분석에서는 바로 적용할 변경을 찾지 못했어요. 의심 코드부터 같이 볼까요?"
    elif topic == "numbers":
        reply = (f"처음 실행 결과예요.\n· 로컬({local['simulator']}): {local['verdict']}, 최소 간격 {local['min_gap_m']} m\n"
                 f"· 클라우드 SIL({sil['simulator']}): {sil['verdict']}"
                 + (f", {sil['contact_s']}초에 상대속도 {sil.get('contact_speed_mps')} m/s로 충돌" if sil.get("contact_s") is not None else f", 최소 간격 {sil['min_gap_m']} m"))
        for r in facts["reruns"]:
            if r.get("sil"):
                reply += f"\n· {r['version']} 재실행: {r['verdict']} (최소 간격 {r['sil'].get('min_gap_m')} m)"
    elif topic == "conditions":
        rows = a.get("conditions") or []
        reply = "로컬과 클라우드 SIL은 이 조건이 달라요.\n" + "\n".join(f"· {c['label']}: {c['local']} → {c['sil']}" for c in rows) if rows else "조건 차이 기록이 없어요."
    elif topic == "alternatives":
        alts = facts["alternatives"]
        reply = ("같이 시험한 다른 변경이에요.\n" + "\n".join(f"· {x['path'].split('/')[-1]} {x['name']} → {x['to']}: {'PASS' if x['passes'] else 'FAIL'}" for x in alts)) if alts else "다른 후보는 시험하지 않았어요."
    elif topic == "next":
        reply = _next(view, facts, role)
    else:
        reply = f"{a['headline']}\n\n원인, 고칠 코드, 수치, 조건 차이, 다음 할 일 중에 뭘 볼까요?"
    return {"reply": reply, "actions": _actions(question, view, role), "model": "mock"}


def _greeting(view: dict, facts: dict, role: str) -> str:
    a = facts["analysis"]
    sil = facts["first_run"]["cloud_sil"]
    if a is None:
        return f"{view['title']} 케이스를 분석하는 중이에요. 끝나면 여기서 바로 알려 드릴게요."
    head = f"{view['title']} — 클라우드 SIL에서 {sil['contact_s']}초에 충돌했어요." if sil.get("contact_s") is not None else f"{view['title']} 케이스예요."
    return head + f"\n\n{a['headline']}\n\n" + _next(view, facts, role)


def _next(view: dict, facts: dict, role: str) -> str:
    stage = view["stage"]
    v = facts["current_version"]
    if stage["state"] == "dev_fix":
        return f"지금은 개발팀이 {v}를 고칠 차례예요." + (" 제안을 코드에 적용하고 새 버전을 보내면 돼요." if role == "dev" else " 새 버전이 오면 알려 드릴게요.")
    if stage["state"] == "rerun":
        return f"{v}가 왔어요. 테스트팀이 재실행할 차례예요." + (" 지금 재실행할까요?" if role == "test" else " 결과가 나오면 알려 드릴게요.")
    if stage["state"] == "passed":
        return f"{v}가 같은 장면·seed에서 PASS했어요."
    return stage["label"]


def _actions(text: str, view: dict, role: str) -> list[dict]:
    stage = view["stage"]["state"]
    flow = view.get("flow") or {}
    has_suggestion = bool(((flow.get("analyses") or [{}])[-1] or {}).get("suggestion"))
    out: list[dict] = []
    if role == "dev" and stage == "dev_fix" and has_suggestion:
        out.append({"id": "apply", "label": "제안 적용"})
    if role == "test" and stage == "rerun":
        out.append({"id": "rerun", "label": f"{flow.get('current')} 재실행"})
    suspect = ((flow.get("analyses") or [{}])[-1] or {}).get("suspect")
    if role == "dev" and suspect:
        # Open the file at the line the analysis points to, and say so on the button.
        line = suspect.get("definition_line") or suspect["lines"][0]
        out.append({"id": "code", "label": f"{suspect['path'].split('/')[-1]} {line}줄 보기", "target": {"path": suspect["path"], "line": line}})
    elif role == "test" and len(flow.get("versions") or []) > 1:
        out.append({"id": "code", "label": "바뀐 줄 보기"})
    else:
        out.append({"id": "code", "label": "코드 열기"})
    if re.search(r"영상|리플레이|어떻게 부딪|장면", text):
        out.append({"id": "replay", "label": "리플레이 보기"})
    return out
