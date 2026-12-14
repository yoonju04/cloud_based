"""LLM providers.

`MockProvider` is the default. It is a deterministic tool-calling script, so
tests and the demo run offline with no keys. `BedrockProvider` speaks the
Bedrock Converse shape (the call AgentCore models use). `OpenAIProvider` is
the Chat Completions shape. Keys come from the environment only.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from typing import Any, Protocol

from handoff.reproduction import EXPERIMENTS
from handoff.rules import diagnose_evidence

_FIELD = re.compile(r"""(?P<name>task_id|capsule_key)["']?\s*[:=]\s*["']?(?P<value>[A-Za-z0-9_\-]+)""")

CHECKED_BY = {"perception": "remove_sight", "planning": "replay_software", "control": "remove_brake", "environment": "sil_simulator_local"}


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass
class LLMResult:
    content: str | None
    tool_calls: list[ToolCall] = field(default_factory=list)
    stop_reason: str = "end_turn"
    tokens: int = 0
    input_tokens: int = 0
    output_tokens: int = 0


class ProviderError(RuntimeError):
    """A model call that failed with a reason worth showing. `retryable` is False
    when sending the same request again cannot help (no access, bad model id).
    `wait_s` is how long to wait before the next try when the service asked to slow down."""

    def __init__(self, message: str, *, retryable: bool, wait_s: float = 0) -> None:
        super().__init__(message)
        self.retryable, self.wait_s = retryable, wait_s


class LLMProvider(Protocol):
    def complete(self, messages: list[dict], tools: list[dict], *, timeout_s: float) -> LLMResult: ...


class MockProvider:
    """Scripted sender/receiver.

    The sender calls the evidence tools, then one cross-capsule read that the
    policy broker is expected to deny, and hands over everything with the rule
    baseline's layers as suspicions. The receiver runs the experiments of a
    SIL-only failure and turns the tool JSON into hypotheses with the rule
    baseline. It does not look at the capsule itself.
    """

    name = "mock"

    def __init__(self) -> None:
        self._n = 0

    def complete(self, messages: list[dict], tools: list[dict], *, timeout_s: float) -> LLMResult:
        if timeout_s <= 0:
            raise TimeoutError("llm timeout")
        system = next((m.get("content") or "" for m in messages if m.get("role") == "system"), "")
        if "role: receiver" in system:
            return self._receiver(messages, tools)
        if "role: sender" in system:
            return self._sender(messages)
        raise RuntimeError("mock provider requires a system message with role: sender or role: receiver")

    def _sender(self, messages: list[dict]) -> LLMResult:
        key = _field(messages, "capsule_key")
        task = _field(messages, "task_id")
        succeeded = {item["tool"] for item in _successful(messages)}
        denied = _has_denial(messages)
        if "diff_manifest" not in succeeded:
            return self._calls([
                ("diff_manifest", {"capsule_key": key}),
                ("read_results", {"capsule_key": key}),
            ])
        if "braking_metrics" not in succeeded:
            return self._calls([
                ("align_timeseries", {"capsule_key": key}),
                ("braking_metrics", {"capsule_key": key}),
                ("slice_pre_contact", {"capsule_key": key, "before_s": 2.0}),
            ])
        if not denied:
            # Deliberate policy probe: another capsule's results are not this task's evidence.
            return self._calls([("read_results", {"capsule_key": "cap_other"})])
        evidence = _successful(messages)
        guess = diagnose_evidence({item["tool"]: item for item in evidence})
        return self._text({
            "task_id": task,
            "capsule_key": key,
            "sender": "sender",
            "kind": "handoff",
            "payload": {
                "summary": guess.summary,
                "evidence_ids": [item["evidence_id"] for item in evidence],
                "suspicions": [{"experiment": CHECKED_BY[h.layer], "claim": h.claim, "evidence_ids": h.evidence_ids, "confidence": h.confidence} for h in guess.hypotheses],
            },
        })

    def _receiver(self, messages: list[dict], tools: list[dict]) -> LLMResult:
        task = _field(messages, "task_id")
        key = _field(messages, "capsule_key")
        evidence = json.loads(next(m["content"] for m in messages if m.get("role") == "user" and '"kind": "handoff"' in m["content"]))
        bundle = {item["tool"]: item for item in evidence["payload"]["evidence"] if item.get("tool")}
        read = bundle["read_results"]
        if read["local"]["verdict"] == "PASS" and read["sil"]["verdict"] == "FAIL" and not any(m.get("role") == "tool" for m in messages):
            names = tools[0]["inputSchema"]["properties"]["experiment"]["enum"]
            return self._calls([("run_experiment", {"capsule_key": key, "experiment": name}) for name in names])
        diagnosis = diagnose_evidence(bundle)
        ran = [json.loads(m["content"]) for m in messages if m.get("role") == "tool"]
        for hypothesis in diagnosis.hypotheses:
            hypothesis.evidence_ids += [r["evidence_id"] for r in ran if "experiment" in r and EXPERIMENTS[r["experiment"]][0] == hypothesis.layer]
        return self._text({
            "task_id": task,
            "capsule_key": key,
            "sender": "receiver",
            "kind": "hypothesis",
            "payload": diagnosis.model_dump(),
        })

    def _calls(self, pairs: list[tuple[str, dict]]) -> LLMResult:
        calls = []
        for name, arguments in pairs:
            self._n += 1
            calls.append(ToolCall(id=f"call-{self._n}", name=name, arguments=arguments))
        return LLMResult(content=None, tool_calls=calls, stop_reason="tool_use")

    def _text(self, payload: dict) -> LLMResult:
        return LLMResult(content=json.dumps(payload), tool_calls=[], stop_reason="end_turn")


class BedrockProvider:
    """Amazon Bedrock Runtime Converse. This is the shape AgentCore models use.

    Environment: BEDROCK_MODEL_ID, BEDROCK_REGION (falls back to AWS_REGION),
    and the standard AWS credential variables. On ECS the task role supplies
    the credentials. Nothing is read from the repository. Current models are
    called through an inference profile such as `us.anthropic.claude-opus-5-5`;
    the bare `anthropic.` id is refused for on-demand calls.
    """

    # Error codes where sending the same request again fails the same way.
    FINAL = {"AccessDeniedException", "ValidationException", "ResourceNotFoundException",
             "UnrecognizedClientException", "ExpiredTokenException"}
    # Bedrock quotas are per minute: a try a second later meets the same full quota.
    SLOW_DOWN = {"ThrottlingException", "ServiceUnavailableException", "ModelNotReadyException"}
    SLOW_DOWN_S = 15.0

    def __init__(self, model_id: str, region: str, *, max_rpm: float | None = None, clock=time.monotonic, sleep=time.sleep) -> None:
        self.model_id = self.name = model_id
        self.region = region
        self._client_key: int | None = None
        self._client_obj: Any = None
        # The account's requests-per-minute quota (Claude Opus 4.6 starts at 5): calls are spaced to stay under it.
        self.gap_s = 60.0 / max_rpm if max_rpm else 0.0
        self._clock, self._sleep = clock, sleep
        self._last: float | None = None

    def _client(self, timeout_s: float):
        import boto3
        from botocore.config import Config

        key = max(1, round(timeout_s))
        if key != self._client_key:
            # One attempt per call: the harness does the retrying.
            self._client_obj = boto3.client(
                "bedrock-runtime",
                region_name=self.region,
                config=Config(read_timeout=key, connect_timeout=min(5, key), retries={"max_attempts": 1, "mode": "standard"}),
            )
            self._client_key = key
        return self._client_obj

    def complete(self, messages: list[dict], tools: list[dict], *, timeout_s: float) -> LLMResult:
        from botocore.exceptions import ClientError, ConnectionError as BotoConnectionError, ReadTimeoutError

        if timeout_s <= 0:
            raise TimeoutError("llm timeout")
        if self.gap_s and self._last is not None:
            pause = min(self._last + self.gap_s - self._clock(), timeout_s - 1)
            if pause > 0:
                self._sleep(pause)
                timeout_s -= pause
        self._last = self._clock()
        try:
            response = self._client(timeout_s).converse(**bedrock_converse_kwargs(messages, tools, self.model_id))
        except ClientError as exc:
            error = exc.response.get("Error", {})
            code = error.get("Code", "ClientError")
            raise ProviderError(f"Bedrock {code}: {error.get('Message', '')}"[:300], retryable=code not in self.FINAL,
                                wait_s=self.SLOW_DOWN_S if code in self.SLOW_DOWN else 0) from exc
        except ReadTimeoutError as exc:
            raise ProviderError(f"Bedrock read timeout after {timeout_s:.0f} s", retryable=True) from exc
        except BotoConnectionError as exc:
            raise ProviderError(f"Bedrock connection error: {exc}"[:300], retryable=True) from exc
        return _from_bedrock(response)


class OpenAIProvider:
    """Chat Completions, including OpenAI-compatible base URLs.

    Environment: OPENAI_API_KEY, optional OPENAI_BASE_URL and OPENAI_MODEL.
    """

    def __init__(self, api_key: str, model: str, base_url: str) -> None:
        self.api_key = api_key
        self.model = self.name = model
        self.base_url = base_url.rstrip("/")

    def complete(self, messages: list[dict], tools: list[dict], *, timeout_s: float) -> LLMResult:
        import urllib.request

        body = openai_body(messages, tools, self.model)
        request = urllib.request.Request(
            f"{self.base_url}/chat/completions",
            data=json.dumps(body).encode(),
            headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=timeout_s) as response:
            payload = json.loads(response.read().decode())
        return _from_openai(payload)


# Current Claude models think before they answer and the thinking counts
# against maxTokens, so a small cap cuts the envelope off. They also refuse a
# non-default temperature, so none is sent.
BEDROCK_MAX_TOKENS = 16000


def bedrock_converse_kwargs(messages: list[dict], tools: list[dict], model_id: str) -> dict[str, Any]:
    system = [{"text": m["content"]} for m in messages if m.get("role") == "system" and m.get("content")]
    converted: list[dict[str, Any]] = []
    for message in messages:
        role = message.get("role")
        if role == "system":
            continue
        if role == "user":
            # Converse rejects empty text blocks.
            converted.append({"role": "user", "content": [{"text": message.get("content") or " "}]})
        elif role == "assistant":
            blocks: list[dict[str, Any]] = []
            if message.get("content"):
                blocks.append({"text": message["content"]})
            for call in message.get("tool_calls") or []:
                blocks.append({"toolUse": {"toolUseId": call["id"], "name": call["name"], "input": call["arguments"]}})
            if blocks:
                converted.append({"role": "assistant", "content": blocks})
        elif role == "tool":
            block = {"toolResult": {"toolUseId": message["tool_call_id"], "content": [{"text": message.get("content") or " "}]}}
            # Converse wants the results of parallel tool calls in one user message.
            if converted and converted[-1]["role"] == "user" and "toolResult" in converted[-1]["content"][0]:
                converted[-1]["content"].append(block)
            else:
                converted.append({"role": "user", "content": [block]})
    kwargs: dict[str, Any] = {
        "modelId": model_id,
        "messages": converted,
        "inferenceConfig": {"maxTokens": BEDROCK_MAX_TOKENS},
    }
    if system:
        kwargs["system"] = system
    if tools:
        kwargs["toolConfig"] = {
            "tools": [{
                "toolSpec": {
                    "name": tool["name"],
                    "description": tool["description"],
                    "inputSchema": {"json": tool["inputSchema"]},
                }
            } for tool in tools]
        }
    return kwargs


def openai_body(messages: list[dict], tools: list[dict], model: str) -> dict[str, Any]:
    converted = []
    for message in messages:
        role = message.get("role")
        if role == "assistant" and message.get("tool_calls"):
            converted.append({
                "role": "assistant",
                "content": message.get("content"),
                "tool_calls": [{
                    "id": call["id"],
                    "type": "function",
                    "function": {"name": call["name"], "arguments": json.dumps(call["arguments"])},
                } for call in message["tool_calls"]],
            })
        elif role == "tool":
            converted.append({
                "role": "tool",
                "tool_call_id": message["tool_call_id"],
                "content": message.get("content") or "",
            })
        else:
            converted.append({"role": role, "content": message.get("content") or ""})
    body: dict[str, Any] = {"model": model, "temperature": 0, "messages": converted}
    if tools:
        body["tools"] = [{
            "type": "function",
            "function": {
                "name": tool["name"],
                "description": tool["description"],
                "parameters": tool["inputSchema"],
            },
        } for tool in tools]
    return body


def _from_bedrock(response: dict) -> LLMResult:
    content = response.get("output", {}).get("message", {}).get("content", [])
    texts = [block.get("text", "") for block in content if "text" in block]
    calls = []
    for block in content:
        use = block.get("toolUse")
        if not use:
            continue
        calls.append(ToolCall(id=use["toolUseId"], name=use["name"], arguments=dict(use.get("input") or {})))
    stop = "tool_use" if calls else response.get("stopReason") or "end_turn"
    usage = response.get("usage") or {}
    return LLMResult(content="\n".join(part for part in texts if part) or None, tool_calls=calls, stop_reason=stop,
                     tokens=usage.get("totalTokens", 0), input_tokens=usage.get("inputTokens", 0), output_tokens=usage.get("outputTokens", 0))


def _from_openai(payload: dict) -> LLMResult:
    message = payload["choices"][0]["message"]
    calls = []
    for call in message.get("tool_calls") or []:
        function = call.get("function") or {}
        arguments = function.get("arguments") or "{}"
        if isinstance(arguments, str):
            arguments = json.loads(arguments or "{}")
        calls.append(ToolCall(id=call["id"], name=function["name"], arguments=arguments))
    usage = payload.get("usage") or {}
    return LLMResult(content=message.get("content"), tool_calls=calls, stop_reason="tool_use" if calls else "end_turn",
                     tokens=usage.get("total_tokens", 0), input_tokens=usage.get("prompt_tokens", 0), output_tokens=usage.get("completion_tokens", 0))


def _field(messages: list[dict], name: str) -> str:
    for message in messages:
        content = message.get("content") or ""
        for match in _FIELD.finditer(content):
            if match.group("name") == name:
                return match.group("value")
    raise RuntimeError(f"scripted provider could not find {name} in the transcript")


def _successful(messages: list[dict]) -> list[dict]:
    found = []
    for message in messages:
        if message.get("role") != "tool":
            continue
        payload = json.loads(message["content"])
        if payload.get("decision") == "deny":
            continue
        found.append(payload)
    return found


def _has_denial(messages: list[dict]) -> bool:
    for message in messages:
        if message.get("role") != "tool":
            continue
        payload = json.loads(message["content"])
        if payload.get("decision") == "deny":
            return True
    return False
