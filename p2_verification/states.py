"""ASL state names the API writes into the audit trail.

The local process is not a Step Functions interpreter. It records the same
state names so the demo and the state machine stay lined up.
"""

from __future__ import annotations

from pathlib import Path

ASL_PATH = Path(__file__).resolve().parents[1] / "infra" / "terraform" / "statemachines" / "investigation.asl.json"

USED_STATES = (
    "IngestFailure",
    "SliceAndBacktrace",
    "BuildCapsule",
    "DeliverPackage",
    "Reproduce",
    "PolicyCheck",
    "WaitForDataApproval",
    "IssuePresignedUrl",
    "AttachRevision",
    "RecordPolicyDenial",
    "Diagnose",
    "DesignExperiment",
    "WaitForGpuApproval",
    "RunSimulation",
    "UpdateHypotheses",
    "BuildHandoff",
    "NotifyCollaborators",
)
