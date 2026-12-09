"""Audit log of tool calls. The database writer commits each row on its own."""

from __future__ import annotations

from typing import Any, Protocol


class AuditLog(Protocol):
    def write(
        self,
        *,
        capsule_key: str,
        task_id: str,
        actor: str,
        tool_name: str,
        arguments: dict,
        decision: str,
        reason: str,
        result: dict | None,
        tenant_id: str = "demo",
    ) -> None: ...


class MemoryAudit:
    def __init__(self) -> None:
        self.rows: list[dict[str, Any]] = []

    def write(self, **kwargs: Any) -> None:
        self.rows.append(kwargs)

    def denials(self) -> int:
        return sum(row.get("decision") == "deny" for row in self.rows)

    def tool_calls(self) -> int:
        return sum(row.get("actor") in {"sender", "receiver"} and row.get("decision") != "reject" for row in self.rows)
