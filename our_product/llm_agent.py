"""Shared OpenAI tool-calling loop for the product's LLM agents.

The model sees a system prompt, a task and tool schemas. Each tool call runs
locally and its result goes back to the model. The loop ends when the model
calls the submit tool with an answer that `check` accepts; a rejected answer
goes back to the model with the reason. HTTP is plain httpx against the
Chat Completions API.
"""

from __future__ import annotations

import json
import os
import time

import httpx

DEFAULT_MODEL = "gpt-5.4-mini"
API_URL = "https://api.openai.com/v1/chat/completions"


def tool(name: str, description: str, properties: dict | None = None, required: list[str] | None = None) -> dict:
    return {"type": "function", "function": {"name": name, "description": description, "parameters": {
        "type": "object", "properties": properties or {}, "required": required or [], "additionalProperties": False}}}


def run_tool_agent(*, system: str, task: str, tools: list[dict], call_tool, short, submit: str, check,
                   api_key: str | None = None, model: str | None = None, client: httpx.Client | None = None,
                   max_turns: int = 10) -> dict:
    """Returns {"ok", "model", "answer", "steps", "usage", "seconds", "error"}."""
    key = os.getenv("OPENAI_API_KEY") if api_key is None else api_key
    model = model or os.getenv("OPENAI_MODEL") or DEFAULT_MODEL
    out = {"ok": False, "model": model if key else None, "answer": None, "steps": [], "error": None,
           "usage": {"prompt_tokens": 0, "completion_tokens": 0}, "seconds": 0.0}
    if not key:
        out["error"] = "OPENAI_API_KEY 없음"
        return out
    messages = [{"role": "system", "content": system}, {"role": "user", "content": task}]
    http = client or httpx.Client(timeout=90)
    started = time.perf_counter()
    try:
        for _ in range(max_turns):
            body = {"model": model, "messages": messages, "tools": tools, "tool_choice": "auto"}
            if model.startswith(("gpt-5", "o")):
                # chat completions takes function tools on gpt-5.x only without reasoning
                body["reasoning_effort"] = "none"
            resp = http.post(API_URL, headers={"Authorization": f"Bearer {key}"}, json=body)
            if resp.status_code != 200:
                out["error"] = f"HTTP {resp.status_code}: {resp.text[:200]}"
                return out
            data = resp.json()
            for k in out["usage"]:
                out["usage"][k] += data.get("usage", {}).get(k, 0)
            msg = data["choices"][0]["message"]
            messages.append({k: v for k, v in msg.items() if k in ("role", "content", "tool_calls") and v is not None})
            calls = msg.get("tool_calls") or []
            if not calls:
                messages.append({"role": "user", "content": f"끝났으면 {submit}를 호출하라."})
                continue
            for call in calls:
                name = call["function"]["name"]
                args = json.loads(call["function"]["arguments"] or "{}")
                if name == submit:
                    problem = check(args, out["steps"])
                    if problem is None:
                        out.update(ok=True, answer=args)
                        return out
                    out["steps"].append({"tool": submit, "args": {}, "summary": "반려: " + problem})
                    messages.append({"role": "tool", "tool_call_id": call["id"],
                                     "content": json.dumps({"rejected": problem}, ensure_ascii=False)})
                    continue
                result = call_tool(name, args)
                out["steps"].append({"tool": name, "args": args, "summary": short(name, result)})
                messages.append({"role": "tool", "tool_call_id": call["id"],
                                 "content": json.dumps(result, ensure_ascii=False)[:6000]})
        out["error"] = f"{max_turns}턴 안에 {submit}가 없었다"
        return out
    except (httpx.HTTPError, KeyError, ValueError) as exc:
        out["error"] = f"{type(exc).__name__}: {exc}"
        return out
    finally:
        out["seconds"] = round(time.perf_counter() - started, 1)
        if client is None:
            http.close()
