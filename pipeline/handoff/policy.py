"""Deterministic policy broker.

Every evidence request is allowed or denied before the tool runs. The rules
are fixed: a task may read only its own capsule, each agent only has its own
tools, and only a short pre-contact slice. There is no model in this decision.
"""

from __future__ import annotations

from dataclasses import dataclass

from handoff.evidence import TOOL_SCHEMAS
from handoff.reproduction import HERE

# Longer than the pre-contact window the diagnosis needs, short of the whole log.
MAX_SLICE_S = 8.0
EXPERIMENT_SCHEMAS = [{
    "name": "run_experiment",
    "description": "Run one experiment on the developer's simulator and return its numbers.",
    "inputSchema": {
        "type": "object",
        "properties": {"capsule_key": {"type": "string"}, "experiment": {"type": "string", "enum": list(HERE)}},
        "required": ["capsule_key", "experiment"],
        "additionalProperties": False,
    },
}]
ALLOWED = {"sender": {schema["name"] for schema in TOOL_SCHEMAS}, "receiver": {schema["name"] for schema in EXPERIMENT_SCHEMAS}}


@dataclass(frozen=True)
class Decision:
    allowed: bool
    reason: str


class PolicyBroker:
    def authorize(self, tool_name: str, arguments: dict, task_capsule_key: str, *, actor: str = "sender") -> Decision:
        if tool_name not in ALLOWED[actor]:
            return Decision(False, f"unknown tool {tool_name} for the {actor}")
        requested = arguments.get("capsule_key")
        if not isinstance(requested, str) or not requested:
            return Decision(False, "capsule_key is required")
        if requested != task_capsule_key:
            return Decision(False, "cross-capsule access denied")
        if tool_name == "run_experiment" and arguments.get("experiment") not in HERE:
            return Decision(False, f"experiment must be one of {', '.join(HERE)}")
        if tool_name == "slice_pre_contact":
            before = arguments.get("before_s", 2.0)
            try:
                before_s = float(before)
            except (TypeError, ValueError):
                return Decision(False, "before_s must be a number")
            if before_s <= 0:
                return Decision(False, "before_s must be positive")
            if before_s > MAX_SLICE_S:
                return Decision(False, f"slice of {before_s}s exceeds the {MAX_SLICE_S}s evidence window")
        return Decision(True, "allow")
