"""Compare the agent, the rule baseline, and the experiments to labeled expected causes.

A run in which the agents give no answer counts as a miss."""

from __future__ import annotations

import json
from pathlib import Path

from handoff.audit import MemoryAudit
from handoff.convert import load_capsule_dir
from handoff.harness import AgentLimitError, run_agents
from handoff.llm import MockProvider
from handoff.reproduction import Experiments, conclude
from handoff.rules import diagnose_capsule


def capsule_dirs(root: Path) -> list[Path]:
    return sorted(path for path in root.iterdir() if path.is_dir() and (path / "expected.json").is_file())


def evaluate(root: Path, provider=None, *, repeat: int = 1) -> dict:
    provider = provider or MockProvider()
    rows = []
    for folder in capsule_dirs(root):
        capsule = load_capsule_dir(folder)
        expected = json.loads((folder / "expected.json").read_text(encoding="utf-8"))["primary_layer"]
        rules = diagnose_capsule(capsule)
        experiments = Experiments(capsule)
        found = experiments.finish()
        concluded = conclude(capsule.result, found)
        for _ in range(repeat):
            audit = MemoryAudit()
            try:
                run = run_agents(capsule, provider, audit, experiments=experiments)
                answer, summary, usage = run.diagnosis.primary_layer, run.diagnosis.summary, run.usage
                investigation = run.investigation
                cited = [evidence_id for hypothesis in run.diagnosis.hypotheses for evidence_id in hypothesis.evidence_ids]
            except AgentLimitError as exc:
                answer, summary, usage, cited = "failed", str(exc), exc.usage, []
                investigation = exc.investigation
            produced = {(entry.get("result") or {}).get("evidence_id") for entry in audit.rows if entry.get("decision") == "allow"}
            rows.append({
                "capsule": folder.name,
                "capsule_key": capsule.manifest.capsule_key,
                "expected": expected,
                "rules": rules.primary_layer,
                "experiments": concluded.primary_layer,
                "agent": answer,
                "tool_calls": audit.tool_calls(),
                "policy_denials": audit.denials(),
                "citation_valid": all(evidence_id in produced for evidence_id in cited),
                "agent_summary": summary,
                "suspected": [found[s["experiment"]]["status"] for s in (investigation or {}).get("suspicions", [])],
                "usage": usage,
            })
    count = len(rows)
    answers: dict[str, set[str]] = {}
    for row in rows:
        answers.setdefault(row["capsule"], set()).add(row["agent"])

    def rate(predicate) -> float:
        if count == 0:
            return 0.0
        return sum(1 for row in rows if predicate(row)) / count

    return {
        "n": count,
        "model": rows[0]["usage"]["model"] if rows else "",
        "prompt_version": rows[0]["usage"]["prompt_version"] if rows else "",
        "repeat": repeat,
        "accuracy": rate(lambda row: row["agent"] == row["expected"]),
        "rule_accuracy": rate(lambda row: row["rules"] == row["expected"]),
        "experiment_accuracy": rate(lambda row: row["experiments"] == row["expected"]),
        "agreement": rate(lambda row: row["agent"] == row["rules"]),
        "experiment_agreement": rate(lambda row: row["agent"] == row["experiments"]),
        "failed": sum(row["agent"] == "failed" for row in rows),
        "same_answer": sum(len(found) == 1 and found != {"failed"} for found in answers.values()) / len(answers) if answers else 0.0,
        "suspicions": sum(len(row["suspected"]) for row in rows),
        "suspicions_confirmed": sum(status == "supported" for row in rows for status in row["suspected"]),
        "citation_validity": rate(lambda row: row["citation_valid"]),
        "tool_calls": sum(row["tool_calls"] for row in rows),
        "policy_denials": sum(row["policy_denials"] for row in rows),
        "rejections": sum(row["usage"]["rejections"] for row in rows),
        "tokens": sum(row["usage"]["tokens"] for row in rows),
        "input_tokens": sum(row["usage"].get("input_tokens", 0) for row in rows),
        "output_tokens": sum(row["usage"].get("output_tokens", 0) for row in rows),
        "seconds": round(sum(row["usage"]["seconds"] for row in rows), 1),
        "rows": rows,
    }


def format_report(report: dict) -> str:
    lines = [
        f"model               {report['model']} (prompt {report['prompt_version']})",
        f"runs                {report['n']} ({report['repeat']} per capsule)",
        f"accuracy vs labels  {report['accuracy']:.2f}",
        f"rule accuracy       {report['rule_accuracy']:.2f}",
        f"experiment accuracy {report['experiment_accuracy']:.2f}",
        f"agent = rules       {report['agreement']:.2f}",
        f"agent = experiments {report['experiment_agreement']:.2f}",
        f"same answer always  {report['same_answer']:.2f}",
        f"no answer           {report['failed']}",
        f"suspicions confirmed by experiments {report['suspicions_confirmed']} of {report['suspicions']}",
        f"citation validity   {report['citation_validity']:.2f}",
        f"tool calls          {report['tool_calls']}",
        f"policy denials      {report['policy_denials']}",
        f"replies sent back   {report['rejections']}",
        f"tokens              {report['tokens']} (in {report['input_tokens']}, out {report['output_tokens']})",
        f"seconds             {report['seconds']}",
        "",
        f"{'capsule':<42} {'label':<11} {'rules':<11} {'experiments':<11} {'agent':<11} {'tools':>5} {'denials':>7} {'back':>4}",
    ]
    for row in report["rows"]:
        lines.append(
            f"{row['capsule']:<42} {row['expected']:<11} {row['rules']:<11} {row['experiments']:<11} {row['agent']:<11} "
            f"{row['tool_calls']:>5} {row['policy_denials']:>7} {row['usage']['rejections']:>4}"
            + (f"  {row['agent_summary']}" if row["agent"] == "failed" else "")
        )
    return "\n".join(lines)
