"use client";

import { useEffect, useState } from "react";
import { call, formatTime } from "../lib/handoff";

/** One stored A2A task (pipeline/handoff/a2a.py): the JSON-RPC request and response exactly as exchanged. */
export type A2APart = { type?: string; kind?: string; text?: string; data?: Record<string, any>; file?: { name: string; mimeType: string; uri: string; bytes?: number } };
export type A2AArtifact = { name: string; description?: string; index?: number; parts: A2APart[] };
export type A2ATask = {
  id: string; capsule_key: string; from_agent: string; to_agent: string; skill: string; state: string; trigger: string; summary: string; created_at: string | null;
  request: { jsonrpc: string; id: unknown; method: string; params: { id?: string; sessionId?: string; message?: { role?: string; parts?: A2APart[] }; metadata?: Record<string, unknown> } };
  response: { jsonrpc: string; id: unknown; result?: { id: string; status: { state: string; message?: { parts?: A2APart[] }; timestamp?: string }; artifacts: A2AArtifact[]; metadata?: Record<string, any> }; error?: { code: number; message: string } };
};
type Claim = { text: string; source: { file: string; pointer: string } };

const AGENT: Record<string, { name: string; tone: string }> = {
  test: { name: "테스트팀 에이전트", tone: "test" },
  dev: { name: "개발팀 에이전트", tone: "dev" },
  external: { name: "외부 클라이언트", tone: "sys" },
};
const SKILL: Record<string, string> = { request_evidence: "증거 요청", explain_change: "변경 설명" };
const TRIGGER: Record<string, string> = {
  case_opened: "자동 · 실패 케이스가 열릴 때",
  rerun_failed: "자동 · 재실행이 FAIL일 때",
  version_sent: "자동 · 새 버전을 보냈을 때",
  code_uploaded: "자동 · 코드 파일을 올렸을 때",
  api: "직접 호출 (JSON-RPC)",
};
const STATE: Record<string, { label: string; tone: string }> = {
  completed: { label: "완료", tone: "success" }, failed: { label: "기록 없음", tone: "warning" }, working: { label: "처리 중", tone: "accent" },
};

function partsOf(task: A2ATask) {
  const req = task.request.params.message?.parts ?? [];
  const ask = req.filter((p) => (p.type ?? p.kind) === "text").map((p) => p.text).join(" ");
  const askData = req.find((p) => (p.type ?? p.kind) === "data")?.data ?? {};
  const result = task.response.result;
  const arts = result?.artifacts ?? [];
  const summary = arts.find((a) => a.name === "summary_ko");
  const claims: Claim[] = (summary?.parts.find((p) => (p.type ?? p.kind) === "data")?.data?.claims as Claim[]) ?? [];
  const reply = result?.status.message?.parts?.map((p) => p.text).join(" ") ?? task.response.error?.message ?? "";
  return { ask, askData, arts, claims, reply };
}

function askLine(skill: string, d: Record<string, any>) {
  if (skill === "request_evidence") {
    const w = d.window ?? {};
    const win = "from_s" in w ? w.from_s + "~" + w.to_s + "초" : (w.around === "brake_request" ? "제동 요청" : w.around === "min_gap" ? "최소 간격" : "충돌") + " " + (w.before_s ?? 2) + "초 전 ~ " + (w.after_s ?? 0.5) + "초 뒤";
    return (d.version ?? "지금 버전") + " · " + (d.run === "local" ? "로컬" : "SIL") + " 실행 · " + win + " · 신호 " + ((d.signals as string[] | undefined)?.join(", ") ?? "기본");
  }
  return d.upload_id ? "올린 파일 " + d.upload_id + "의 변경" : (d.from_version ?? "이전 버전") + " → " + (d.to_version ?? "지금 버전") + " 변경";
}

/** The real A2A exchanges of a case: who asked whom for what, the answer with its sources, artifacts, raw JSON. */
export function A2APanel({ capsuleKey, refresh, hideSkills }: { capsuleKey: string; refresh?: number; hideSkills?: string[] }) {
  const [all, setTasks] = useState<A2ATask[] | null>(null);
  const tasks = all && hideSkills ? all.filter((t) => !hideSkills.includes(t.skill)) : all;
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    const load = () => call<{ tasks: A2ATask[] }>("/v1/capsules/" + capsuleKey + "/a2a/tasks").then((d) => live && setTasks(d.tasks)).catch((e: Error) => live && setError(e.message));
    load();
    const timer = window.setInterval(load, 4000);
    return () => { live = false; window.clearInterval(timer); };
  }, [capsuleKey, refresh]);

  return (
    <div className="a2" data-testid="a2a-panel">
      <div className="a2a-cards">
        <span className="faint">에이전트 카드 (A2A Agent Card):</span>
        <a className="s-btn small" href="/v1/a2a/test/.well-known/agent.json" target="_blank" rel="noreferrer">테스트팀 SIL 증거 에이전트 · request_evidence</a>
        <a className="s-btn small" href="/v1/a2a/dev/.well-known/agent.json" target="_blank" rel="noreferrer">개발팀 코드 변경 에이전트 · explain_change</a>
        <span className="faint">엔드포인트: <span className="mono">POST /v1/a2a/test</span>, <span className="mono">POST /v1/a2a/dev</span> (JSON-RPC 2.0 · tasks/send, tasks/get)</span>
      </div>
      {error && !tasks && <p className="s-error">{error}</p>}
      {tasks && tasks.length === 0 && <p className="muted">아직 주고받은 작업이 없어요. 케이스가 열리면 개발팀 에이전트가 자동으로 증거를 요청해요.</p>}
      <ol className="a2-list a2a-list">
        {(tasks ?? []).slice().reverse().map((t) => <TaskRow key={t.id} task={t} />)}
      </ol>
    </div>
  );
}

function TaskRow({ task }: { task: A2ATask }) {
  const { ask, askData, arts, claims, reply } = partsOf(task);
  const from = AGENT[task.from_agent] ?? AGENT.external;
  const to = AGENT[task.to_agent] ?? AGENT.external;
  const st = STATE[task.state] ?? { label: task.state, tone: "neutral" };
  const files = arts.flatMap((a) => a.parts.filter((p) => (p.type ?? p.kind) === "file" && p.file).map((p) => p.file!));
  const clip = arts.find((a) => a.name === "video_clip")?.parts[0]?.data;
  const params = arts.find((a) => a.name === "changed_parameters")?.parts[0]?.data;
  const trace = arts.find((a) => a.name === "trace_excerpt");
  return (
    <li className={"a2-row a2a-task " + from.tone} data-testid="a2a-task">
      <div className="a2-meta">
        <span className="faint mono">{formatTime(task.created_at)}</span>
        <span className={"a2-who " + from.tone}>{from.name}</span>
        <span className="a2-arrow">→</span>
        <span className={"a2-who " + to.tone}>{to.name}</span>
        <span className="s-pill accent">{SKILL[task.skill] ?? task.skill} <span className="mono">{task.skill}</span></span>
        <span className={"s-pill " + st.tone}>{st.label}</span>
        <span className="faint">{TRIGGER[task.trigger] ?? task.trigger}</span>
        <span className="faint mono">{task.id}</span>
      </div>
      <div className="a2a-plain">
        <div className="a2a-k">요청</div>
        <div>{ask || askLine(task.skill, askData)}<div className="faint">{askLine(task.skill, askData)}</div></div>
        <div className="a2a-k">답</div>
        <div>
          {claims.length > 0 ? (
            <ol className="a2a-claims">
              {claims.map((c, i) => (
                <li key={i}>{c.text} <span className="a2a-src" title="근거: 기록 파일 · 필드/행">{c.source.file} · {c.source.pointer}</span></li>
              ))}
            </ol>
          ) : <span className={task.state === "completed" ? "" : "warning-t"}>{reply}</span>}
        </div>
        {(files.length > 0 || clip) && <div className="a2a-k">결과물</div>}
        {(files.length > 0 || clip) && (
          <div className="a2a-files">
            {files.map((f) => <a key={f.uri} className="s-btn small" href={f.uri} download data-testid="a2a-artifact">⬇ {f.name}{f.bytes ? " (" + Math.max(1, Math.round(f.bytes / 1024)) + " KB)" : ""}</a>)}
            {clip && <a className="s-btn small" href={clip.url + "#t=" + clip.clip_from_s + "," + clip.clip_to_s} target="_blank" rel="noreferrer">▶ 영상 {clip.clip_from_s}~{clip.clip_to_s}초 ({clip.simulator_label})</a>}
            {trace && <span className="faint">트레이스 {String(trace.parts.find((p) => (p.type ?? p.kind) === "data")?.data?.rows_total ?? "")}행 · 출처 <span className="mono">{String(trace.parts.find((p) => (p.type ?? p.kind) === "data")?.data?.source ?? "")}</span></span>}
          </div>
        )}
        {params && (params.parameters as any[])?.length > 0 && (
          <>
            <div className="a2a-k">바뀐 값</div>
            <div className="a2a-files">
              {(params.parameters as any[]).map((p, i) => <span key={i} className="s-pill neutral mono">{String(p.path).split("/").at(-1)}:{p.line} {p.name} {p.from} → {p.to}</span>)}
            </div>
          </>
        )}
      </div>
      <details>
        <summary className="faint">원본 JSON — 요청 ({task.request.method})</summary>
        <pre className="s-pre">{JSON.stringify(task.request, null, 2)}</pre>
      </details>
      <details>
        <summary className="faint">원본 JSON — 응답 (Task · status · artifacts)</summary>
        <pre className="s-pre">{JSON.stringify(task.response, null, 2)}</pre>
      </details>
    </li>
  );
}
