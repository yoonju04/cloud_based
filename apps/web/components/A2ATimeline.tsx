"use client";

import { useState } from "react";
import { formatTime, type AuditEntry } from "../lib/handoff";

const WHO: Record<string, { name: string; team: string; tone: string }> = {
  sender: { name: "조사 에이전트", team: "테스트팀 쪽", tone: "test" },
  receiver: { name: "재현 에이전트", team: "개발팀 쪽", tone: "dev" },
  analysis_agent: { name: "AI 분석 에이전트", team: "자동", tone: "ai" },
  orchestrator: { name: "오케스트레이터", team: "Step Functions", tone: "sys" },
  test_team: { name: "테스트팀", team: "사람", tone: "test" },
  dev_team: { name: "개발팀", team: "사람", tone: "dev" },
};

const KIND: Record<string, string> = {
  "a2a.handoff": "조사 에이전트 인계 메모 (의심 + 증거)",
  "a2a.hypothesis": "재현 에이전트 가설 메모 (실험 결과)",
  analysis: "AI 분석 결과",
  version: "새 코드 버전",
  rerun: "재실행 결과",
  run_experiment: "실험 요청",
};

type Filter = "messages" | "tools" | "all";

function recipient(a: AuditEntry): string {
  const to = (a.arguments as { to?: string } | undefined)?.to;
  if (to) return WHO[to]?.name ?? to;
  if (a.actor === "sender") return "증거 도구 (MCP)";
  if (a.actor === "receiver") return "개발자 시뮬레이터 (실험)";
  return "케이스 기록";
}

function isMessage(a: AuditEntry) {
  return a.decision === "sent";
}

/** Who sent what to whom: A2A envelopes between the agents, team handoffs, tool calls, and orchestrator steps. */
export function A2ATimeline({ audit }: { audit: AuditEntry[] }) {
  const pick: Filter = audit.some(isMessage) ? "messages" : "tools";
  const [chosen, setFilter] = useState<Filter | null>(null);
  const filter = chosen ?? pick;
  const rows = audit.filter((a) => filter === "all" || (filter === "messages" ? isMessage(a) : a.actor === "sender" || a.actor === "receiver"));
  const count = (f: Filter) => audit.filter((a) => f === "all" || (f === "messages" ? isMessage(a) : a.actor === "sender" || a.actor === "receiver")).length;
  return (
    <div className="a2">
      <div className="a2-filters">
        {([["messages", "메시지"], ["tools", "도구 호출"], ["all", "전체"]] as [Filter, string][]).map(([f, label]) => (
          <button key={f} className={"s-btn small" + (filter === f ? " primary" : "")} onClick={() => setFilter(f)}>{label} {count(f)}</button>
        ))}
      </div>
      {rows.length === 0 && <p className="muted">메시지 없음</p>}
      <ol className="a2-list">
        {rows.map((a) => {
          const who = WHO[a.actor] ?? { name: a.actor, team: "", tone: "sys" };
          const raw = { arguments: a.arguments, result: a.result, decision: a.decision, task_id: a.task_id };
          return (
            <li key={a.id} className={"a2-row " + who.tone}>
              <div className="a2-meta">
                <span className="faint mono">{formatTime(a.created_at)}</span>
                <span className={"a2-who " + who.tone}>{who.name}<small>{who.team}</small></span>
                <span className="a2-arrow">→</span>
                <span className="a2-to">{recipient(a)}</span>
                <span className="s-pill neutral">{KIND[a.tool_name] ?? (a.actor === "orchestrator" ? "단계: " + a.tool_name : "도구: " + a.tool_name)}</span>
                {a.decision === "deny" && <span className="s-pill danger">정책이 막음</span>}
              </div>
              <div className="a2-summary">{a.reason && a.reason !== "allow" ? a.reason : summarize(a)}</div>
              <details>
                <summary className="faint">원본 JSON 보기</summary>
                <pre className="s-pre">{JSON.stringify(raw, null, 2)}</pre>
              </details>
            </li>
          );
        })}
      </ol>
    </div>
  );
}

function summarize(a: AuditEntry): string {
  const args = a.arguments ?? {};
  const keys = Object.entries(args).map(([k, v]) => k + "=" + (typeof v === "object" ? JSON.stringify(v) : String(v))).join(", ");
  return a.tool_name + (keys ? "(" + keys + ")" : "") + " 호출";
}
