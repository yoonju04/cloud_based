"""Deterministic sender-side policy broker.

This is not an LLM. The log-management agent calls it when an A2A data
request arrives. Standard topics inside the recorded window get a 15-minute
presigned URL. Confidential topics and anything that was not recorded wait
for a person. Tenant or role mismatches are denied.
"""

from __future__ import annotations

from dataclasses import dataclass

PRESIGN_TTL_SECONDS = 15 * 60
REQUIRED_ROLE = "evidence:read"


@dataclass(frozen=True)
class PolicyInput:
    tenant_id: str
    capsule_tenant_id: str
    actor_roles: tuple[str, ...]
    topic: str
    t_start: float
    t_end: float


@dataclass(frozen=True)
class CatalogEntry:
    topic: str
    classification: str
    t_start: float
    t_end: float


@dataclass(frozen=True)
class PolicyResult:
    decision: str
    reason: str
    ttl_seconds: int | None


def evaluate(request: PolicyInput, catalog: list[CatalogEntry]) -> PolicyResult:
    if request.t_end <= request.t_start:
        return PolicyResult("deny", "invalid_range", None)
    if request.tenant_id != request.capsule_tenant_id:
        return PolicyResult("deny", "tenant_mismatch", None)
    if REQUIRED_ROLE not in request.actor_roles:
        return PolicyResult("deny", "missing_role", None)
    entry = next((item for item in catalog if item.topic == request.topic), None)
    if entry is None:
        return PolicyResult("needs_approval", "unrecorded_topic", None)
    if entry.classification == "confidential":
        return PolicyResult("needs_approval", "confidential_topic", None)
    if request.t_start < entry.t_start - 1e-6 or request.t_end > entry.t_end + 1e-6:
        return PolicyResult("needs_approval", "outside_recorded_window", None)
    return PolicyResult("allow_presigned", "allowed", PRESIGN_TTL_SECONDS)


def catalog_from_document(document: dict) -> list[CatalogEntry]:
    rows = document.get("manifest", {}).get("recorded_catalog", [])
    return [
        CatalogEntry(
            topic=row["topic"],
            classification=row["classification"],
            t_start=float(row["t_start"]),
            t_end=float(row["t_end"]),
        )
        for row in rows
    ]
