"""Compare the agent and the rule baseline to labeled expected causes."""

from __future__ import annotations

import json
from pathlib import Path

from handoff.audit import MemoryAudit
from handoff.convert import load_capsule_dir
from handoff.harness import run_agents
from handoff.llm import MockProvider
from handoff.rules import diagnose_capsule


def capsule_dirs(root: Path) -> list[Path]:
    return sorted(path for path in root.iterdir() if path.is_dir() and (path / "expected.json").is_file())


def evaluate(root: Path, provider=None) -> dict:
    provider = provider or MockProvider()
    rows = []
    for folder in capsule_dirs(root):
        capsule = load_capsule_dir(folder)
        expected = json.loads((folder / "expected.json").read_text(encoding="utf-8"))["primary_layer"]
        rules = diagnose_capsule(capsule)
        audit = MemoryAudit()
        agent_run = run_agents(capsule, provider, audit)
        agent = agent_run.diagnosis
        cited = [evidence_id for hypothesis in agent.hypotheses for evidence_id in hypothesis.evidence_ids]
        produced = set()
        for entry in audit.rows:
            result = entry.get("result") or {}
            if entry.get("decision") == "allow" and result.get("evidence_id"):
                produced.add(result["evidence_id"])
        rows.append({
            "capsule": folder.name,
            "capsule_key": capsule.manifest.capsule_key,
            "expected": expected,
            "rules": rules.primary_layer,
            "agent": agent.primary_layer,
            "tool_calls": audit.tool_calls(),
            "policy_denials": audit.denials(),
            "citation_valid": all(evidence_id in produced for evidence_id in cited),
            "agent_summary": agent.summary,
        })
    count = len(rows)

    def rate(predicate) -> float:
        if count == 0:
            return 0.0
        return sum(1 for row in rows if predicate(row)) / count

    return {
        "n": count,
        "accuracy": rate(lambda row: row["agent"] == row["expected"]),
        "rule_accuracy": rate(lambda row: row["rules"] == row["expected"]),
        "agreement": rate(lambda row: row["agent"] == row["rules"]),
        "citation_validity": rate(lambda row: row["citation_valid"]),
        "tool_calls": sum(row["tool_calls"] for row in rows),
        "policy_denials": sum(row["policy_denials"] for row in rows),
        "rows": rows,
    }


def format_report(report: dict) -> str:
    lines = [
        f"capsules            {report['n']}",
        f"accuracy vs labels  {report['accuracy']:.2f}",
        f"rule accuracy       {report['rule_accuracy']:.2f}",
        f"agent/rule agreement {report['agreement']:.2f}",
        f"citation validity   {report['citation_validity']:.2f}",
        f"tool calls          {report['tool_calls']}",
        f"policy denials      {report['policy_denials']}",
        "",
        f"{'capsule':<52} {'label':<14} {'rules':<14} {'agent':<14} {'tools':>5} {'denials':>7}",
    ]
    for row in report["rows"]:
        lines.append(
            f"{row['capsule']:<52} {row['expected']:<14} {row['rules']:<14} {row['agent']:<14} "
            f"{row['tool_calls']:>5} {row['policy_denials']:>7}"
        )
    return "\n".join(lines)
