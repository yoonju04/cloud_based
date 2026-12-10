"""Sender / receiver agent loop.

The receiver (diagnosis orchestrator) and the sender (evidence extraction)
exchange A2A-style envelopes. Tool calls from either side go through the
policy broker and the audit log. Turn count, tool-call count, and a deadline
bound the loop. The provider is injected, so the mock and a Bedrock model
share this code.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass

from handoff.audit import AuditLog, MemoryAudit
from handoff.evidence import FUNCTIONS, TOOL_SCHEMAS
from handoff.llm import LLMProvider, LLMResult
from handoff.models import Capsule, Diagnosis, Hypothesis
from handoff.policy import PolicyBroker

SENDER_SYSTEM = """role: sender
You are the evidence-extraction agent in a local/SIL failure handoff.
Call the evidence tools for every number. When you have the tool results, reply with one JSON object and no other text:
{"task_id":"...","capsule_key":"...","sender":"sender","kind":"evidence_response","payload":{"evidence":[ ...tool results... ]}}
Do not invent measurements. Do not request another capsule.
"""

RECEIVER_SYSTEM = """role: receiver
You are the diagnosis orchestrator. You and the evidence agent exchange JSON envelopes.
First ask for evidence:
{"task_id":"...","capsule_key":"...","sender":"receiver","kind":"evidence_request","payload":{"need":["diff_manifest","read_results","align_timeseries","braking_metrics","slice_pre_contact"]}}
After the evidence_response, reply with hypotheses grounded only in those tool results:
{"task_id":"...","capsule_key":"...","sender":"receiver","kind":"hypothesis","payload":{"primary_layer":"perception|planning|control|environment|none|shared","summary":"...","hypotheses":[{"layer":"control","claim":"...","evidence_ids":["ev-..."],"confidence":0.8}]}}
primary_layer is none when both modes pass and shared when both collide.
Cite only evidence_id values that appear in the tool results.
"""


class AgentLimitError(RuntimeError):
    pass


@dataclass
class Limits:
    max_turns: int = 8
    max_tool_calls: int = 12
    timeout_s: float = 20.0


@dataclass
class AgentRun:
    diagnosis: Diagnosis
    task_id: str
    audit: AuditLog


def run_agents(
    capsule: Capsule,
    provider: LLMProvider,
    audit: AuditLog | None = None,
    *,
    broker: PolicyBroker | None = None,
    limits: Limits | None = None,
    clock=None,
) -> AgentRun:
    import time

    now = clock or time.monotonic
    limits = limits or Limits()
    audit = audit or MemoryAudit()
    broker = broker or PolicyBroker()
    deadline = now() + limits.timeout_s
    task_id = "task_" + uuid.uuid4().hex[:12]
    text = (
        f"task_id: {task_id}\n"
        f"capsule_key: {capsule.manifest.capsule_key}\n"
        f"scenario: {capsule.manifest.scenario.key} parameter {capsule.manifest.scenario.parameter}"
        f"={capsule.manifest.scenario.parameter_value} seed {capsule.manifest.seed}\n"
        "Compare the local run with the SIL run of this capsule only.\n"
    )
    sender_messages: list[dict] = [
        {"role": "system", "content": SENDER_SYSTEM},
        {"role": "user", "content": text},
    ]
    receiver_messages: list[dict] = [
        {"role": "system", "content": RECEIVER_SYSTEM},
        {"role": "user", "content": text},
    ]
    executor = _Executor(capsule)
    spent = {"tools": 0, "turns": 0}

    def remaining() -> float:
        left = deadline - now()
        if left <= 0:
            raise AgentLimitError("timeout")
        return left

    def complete(messages: list[dict]) -> LLMResult:
        if spent["turns"] >= limits.max_turns:
            raise AgentLimitError("turn limit")
        spent["turns"] += 1
        return provider.complete(messages, TOOL_SCHEMAS, timeout_s=remaining())

    def execute(actor: str, call) -> dict:
        if spent["tools"] >= limits.max_tool_calls:
            raise AgentLimitError("tool-call limit")
        spent["tools"] += 1
        decision = broker.authorize(call.name, call.arguments, capsule.manifest.capsule_key)
        if not decision.allowed:
            audit.write(
                capsule_key=capsule.manifest.capsule_key,
                task_id=task_id,
                actor=actor,
                tool_name=call.name,
                arguments=call.arguments,
                decision="deny",
                reason=decision.reason,
                result=None,
                tenant_id=capsule.manifest.tenant_id,
            )
            return {"tool": call.name, "decision": "deny", "reason": decision.reason}
        result = executor(call.name, call.arguments)
        audit.write(
            capsule_key=capsule.manifest.capsule_key,
            task_id=task_id,
            actor=actor,
            tool_name=call.name,
            arguments=call.arguments,
            decision="allow",
            reason=decision.reason,
            result=result,
            tenant_id=capsule.manifest.tenant_id,
        )
        return result

    while True:
        receiver = complete(receiver_messages)
        if receiver.tool_calls:
            receiver_messages.append(_assistant(receiver))
            for call in receiver.tool_calls:
                receiver_messages.append(_tool_message(call, execute("receiver", call)))
            continue
        receiver_messages.append({"role": "assistant", "content": receiver.content or ""})
        envelope = parse_envelope(receiver.content or "")
        kind = envelope.get("kind")
        if kind == "hypothesis":
            return AgentRun(diagnosis=_diagnosis(envelope), task_id=task_id, audit=audit)
        if kind != "evidence_request":
            raise AgentLimitError(f"receiver returned {kind or 'unparsed text'}")
        sender_messages.append({"role": "user", "content": json.dumps(envelope)})
        while True:
            sender = complete(sender_messages)
            if sender.tool_calls:
                sender_messages.append(_assistant(sender))
                for call in sender.tool_calls:
                    sender_messages.append(_tool_message(call, execute("sender", call)))
                continue
            sender_messages.append({"role": "assistant", "content": sender.content or ""})
            reply = parse_envelope(sender.content or "")
            if reply.get("kind") != "evidence_response":
                raise AgentLimitError("sender did not return evidence_response")
            receiver_messages.append({"role": "user", "content": json.dumps(reply)})
            break


class _Executor:
    def __init__(self, capsule: Capsule) -> None:
        self.capsule = capsule
        self.n = 0

    def __call__(self, name: str, arguments: dict) -> dict:
        self.n += 1
        function = FUNCTIONS[name]
        result = function(self.capsule, arguments)
        result["tool"] = name
        result["evidence_id"] = f"ev-{name}-{self.n}"
        return result


def parse_envelope(content: str) -> dict:
    text = content.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1] if "\n" in text else text
        if "```" in text:
            text = text.rsplit("```", 1)[0]
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        raise AgentLimitError("model reply had no JSON envelope")
    try:
        payload = json.loads(text[start : end + 1])
    except json.JSONDecodeError as exc:
        raise AgentLimitError("model reply was not JSON") from exc
    if not isinstance(payload, dict) or "kind" not in payload:
        raise AgentLimitError("JSON reply is not an A2A envelope")
    for required in ("task_id", "capsule_key", "sender", "kind"):
        if required not in payload:
            raise AgentLimitError(f"envelope missing {required}")
    return payload


def _diagnosis(envelope: dict) -> Diagnosis:
    payload = envelope.get("payload") or {}
    hypotheses = [Hypothesis.model_validate(item) for item in payload.get("hypotheses") or []]
    return Diagnosis(
        primary_layer=payload.get("primary_layer") or "none",
        summary=payload.get("summary") or "",
        hypotheses=hypotheses,
    )


def _assistant(result: LLMResult) -> dict:
    return {
        "role": "assistant",
        "content": result.content,
        "tool_calls": [{"id": call.id, "name": call.name, "arguments": call.arguments} for call in result.tool_calls],
    }


def _tool_message(call, payload: dict) -> dict:
    return {"role": "tool", "tool_call_id": call.id, "name": call.name, "content": json.dumps(payload)}
