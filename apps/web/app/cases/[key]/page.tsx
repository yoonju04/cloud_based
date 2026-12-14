"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { Shell } from "../../../components/Shell";
import { Replay, type Mark } from "../../../components/Replay";
import { CodePane, withConstant } from "../../../components/CodePane";
import { A2ATimeline } from "../../../components/A2ATimeline";
import { SimVideos, type VideoSlot } from "../../../components/SimVideos";
import { HOME, type Account } from "../../../lib/account";
import { downloadText, downloadZip } from "../../../lib/download";
import {
  call, caseName, formatTime, kpiText, shortSim, turnLabel,
  type Analysis, type AuditEntry, type CapsuleView, type CarlaCheck, type CaseVideos, type Flow, type Kpi, type ReplayRun, type Suggestion,
  type UploadResult, type VersionVideos,
} from "../../../lib/handoff";

type StepState = "done" | "now" | "todo";
type Owner = "dev" | "test" | "ai" | "result";
type Step = { label: string; owner: Owner; state: StepState; note: string };
type Tab = "overview" | "code" | "replay" | "rerun";

const OWNER_NAME: Record<Owner, string> = { dev: "개발팀", test: "테스트팀", ai: "AI", result: "결과" };
const TABS: [Tab, string][] = [["overview", "개요"], ["code", "코드"], ["replay", "리플레이"], ["rerun", "재실행"]];

function buildSteps(view: CapsuleView): Step[] {
  const s = view.stage;
  const flow = view.flow;
  const v = flow?.current ?? "v1";
  const passed = s.state === "passed";
  const at = (i: number): StepState => (passed || i < s.index ? "done" : i === s.index ? "now" : "todo");
  const sil = view.result.sil;
  const last = flow?.reruns.filter((r) => r.id !== "v1-server").at(-1);
  return [
    { label: "코드 인계", owner: "dev", state: "done", note: (flow?.package.version ?? "v1") + " · " + (flow?.package.commit ?? "") },
    { label: "클라우드 SIL", owner: "test", state: "done", note: shortSim(sil.simulator) + " · " + (sil.verdict === "FAIL" ? "FAIL " + sil.contact_s + "초" : sil.verdict) },
    { label: "AI 분석", owner: "ai", state: at(2), note: s.index === 2 && !passed ? (s.state === "failed" ? "실패" : "분석 중") : flow ? flow.analyses.length + "회" : "" },
    { label: "수정", owner: "dev", state: at(3), note: s.index === 3 && !passed ? v + " 수정 중" : flow && flow.versions.length > 1 ? "v" + flow.versions.length + "까지" : "" },
    { label: "재실행", owner: "test", state: at(4), note: s.index === 4 && !passed ? v + " 대기" : last ? last.version + " " + last.verdict : "" },
    { label: "결론", owner: "result", state: passed ? "done" : "todo", note: passed ? v + " PASS" : "" },
  ];
}

export default function CasePage() {
  const { key } = useParams<{ key: string }>();
  return (
    <Shell wide crumbs={<>Projects / NewEra-ADS / <b>Case</b></>}>
      {(account) => <Case id={key} account={account} />}
    </Shell>
  );
}

/** The agent panel stays open or closed across cases. */
function useAgentOpen(): [boolean, (open: boolean) => void] {
  const [open, setState] = useState(true);
  useEffect(() => {
    const saved = window.localStorage.getItem("case.agent");
    setState(saved ? saved === "1" : window.innerWidth > 1280);  // on a narrow screen it covers the page, so it starts closed
  }, []);
  const set = (value: boolean) => { setState(value); window.localStorage.setItem("case.agent", value ? "1" : "0"); };
  return [open, set];
}

function Case({ id, account }: { id: string; account: Account }) {
  const [view, setView] = useState<CapsuleView | null>(null);
  const [audit, setAudit] = useState<AuditEntry[]>([]);
  const [runs, setRuns] = useState<ReplayRun[]>([]);
  const [vids, setVids] = useState<CaseVideos | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tab, setTab] = useState<Tab | null>(null);
  const [agent, setAgent] = useAgentOpen();
  const [applyAsk, setApplyAsk] = useState(0);
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);

  const load = useCallback(() => {
    call<CapsuleView>("/v1/capsules/" + id).then(setView).catch((e: Error) => setError(e.message));
    call<{ entries: AuditEntry[] }>("/v1/capsules/" + id + "/audit").then((d) => setAudit(d.entries)).catch(() => undefined);
  }, [id]);
  const reruns = view?.flow?.reruns.length ?? -1;
  useEffect(() => {
    if (reruns < 0) return;
    call<{ runs: ReplayRun[] }>("/v1/capsules/" + id + "/replay").then((d) => setRuns(d.runs)).catch(() => undefined);
  }, [id, reruns]);

  const nVersions = view?.flow?.versions.length ?? 0;
  const nAudit = audit.length;
  useEffect(() => {
    call<CaseVideos>("/v1/capsules/" + id + "/videos").then(setVids).catch(() => undefined);
  }, [id, nVersions, reruns, nAudit]);  // new versions, reruns and "video saved" messages bring new videos
  const filming = (vids?.renderer.rendering.length ?? 0) > 0;
  useEffect(() => {
    if (!filming) return;
    const timer = window.setInterval(() => call<CaseVideos>("/v1/capsules/" + id + "/videos").then(setVids).catch(() => undefined), 4000);
    return () => window.clearInterval(timer);
  }, [id, filming]);

  useEffect(() => {
    load();
    const timer = window.setInterval(load, 3000);
    return () => window.clearInterval(timer);
  }, [load]);

  if (error && !view) return <p className="s-error">{error}</p>;
  if (!view) return <p className="muted">불러오는 중…</p>;

  const flow = view.flow;
  const passed = view.stage.state === "passed";
  const devNow = !passed && view.stage.index === 3 && account.role === "dev";
  const testNow = !passed && view.stage.index === 4 && account.role === "test";
  const shown: Tab = tab ?? (devNow ? "code" : testNow ? "rerun" : "overview");
  const turn = turnLabel(view.stage.turn, account.role);
  const steps = buildSteps(view);
  const done = () => load();

  async function rerun() {
    setBusy(true); setActionError(null);
    try {
      await call("/v1/capsules/" + view!.capsule_key + "/reruns", { method: "POST", body: JSON.stringify({ by: account.name }) });
      setTab("rerun");
      load();
    } catch (e) { setActionError(e instanceof Error ? e.message : "재실행하지 못했어요"); } finally { setBusy(false); }
  }

  return (
    <div className={"cs" + (agent ? " agent-open" : "")}>
      <div className="cs-main">
        <p style={{ margin: "0 0 6px" }}><Link className="faint" href={HOME[account.role]}>← 작업함</Link></p>
        <div className="s-titlerow">
          <h1>{view.title}</h1>
          <span className={"s-pill " + view.stage.tone}>{view.stage.label}</span>
          {turn && <span className={"s-pill " + (turn === "내 차례" ? "accent mine-big" : "neutral")}>{turn}</span>}
          <span className="s-spacer" />
          {devNow && shown !== "code" && <button className="s-btn primary small" onClick={() => setTab("code")}>코드 수정</button>}
          {testNow && <button className="s-btn primary small" data-testid="rerun-top" disabled={busy} onClick={rerun}>{busy ? "돌리는 중…" : flow?.current + " 재실행"}</button>}
          {!agent && <button className="s-btn small" onClick={() => setAgent(true)}>✦ 에이전트</button>}
        </div>
        <p className="faint mono cs-meta">
          {caseName(view)}{flow ? " · " + flow.current : ""}
          <button className="cs-copy" title={"케이스 ID 복사: " + view.capsule_key} onClick={() => navigator.clipboard?.writeText(view.capsule_key)}>ID 복사</button>
        </p>
        {actionError && <p className="s-error">{actionError}</p>}

        <ol className="s-hs static" aria-label="진행 단계">
          {steps.map((step, i) => (
            <li key={step.label} className={step.state}>
              <div className={"s-hs-step " + step.state} aria-current={step.state === "now" ? "step" : undefined}>
                <span className="dot" aria-hidden />
                <span className="nm">{step.label}</span>
                <span className="sub">{step.state === "now" ? <span className={"owner " + step.owner}>{OWNER_NAME[step.owner]}</span> : step.note || " "}</span>
                {step.state === "now" && step.note && <span className="sub">{step.note}</span>}
              </div>
              <span className="sr-only">{i + 1}단계</span>
            </li>
          ))}
        </ol>

        <div className="ct-tabs" role="tablist">
          {TABS.map(([t, label]) => (
            <button key={t} role="tab" aria-selected={shown === t} className={"ct-tab" + (shown === t ? " on" : "")} onClick={() => setTab(t)}>
              {label}
              {t === "code" && devNow && <span className="ct-dot" aria-label="내 차례" />}
              {t === "rerun" && testNow && <span className="ct-dot" aria-label="내 차례" />}
            </button>
          ))}
        </div>

        {shown === "overview" && <Overview view={view} vids={vids} />}
        <div hidden={shown !== "code"}>
          <CodeTab view={view} account={account} onDone={done} now={!passed && view.stage.index === 3} applyAsk={applyAsk} onApplied={() => setApplyAsk(0)} />
        </div>
        {shown === "replay" && <ReplayTab view={view} runs={runs} vids={vids} />}
        {shown === "rerun" && <RerunTab view={view} runs={runs} vids={vids} account={account} onRerun={rerun} busy={busy} onDone={done} now={!passed && view.stage.index === 4} />}
      </div>

      {agent && (
        <AgentPanel view={view} audit={audit} account={account} devNow={devNow} onClose={() => setAgent(false)}
          onOpenCode={() => setTab("code")}
          onApply={() => { setTab("code"); setApplyAsk((n) => n + 1); }} />
      )}
    </div>
  );
}

/* ───────────────────────── agent panel ───────────────────────── */

function AgentPanel({ view, audit, account, devNow, onClose, onOpenCode, onApply }: {
  view: CapsuleView; audit: AuditEntry[]; account: Account; devNow: boolean; onClose: () => void; onOpenCode: () => void; onApply: () => void;
}) {
  const flow = view.flow;
  const a = flow?.analyses.at(-1);
  const analysing = view.stage.index === 2 && view.stage.state !== "passed";
  return (
    <aside className="ag" aria-label="AI 에이전트">
      <div className="ag-head">
        <b>✦ AI 에이전트</b>
        <span className={"ag-state" + (analysing ? " busy" : "")}>{analysing ? (view.stage.state === "failed" ? "분석 실패" : "분석 중") : "대기"}</span>
        <span className="s-spacer" />
        <button className="s-btn ghost small" aria-label="에이전트 닫기" onClick={onClose}>✕</button>
      </div>

      <div className="ag-body">
        {a ? (
          <div className="ag-card">
            <div className="ag-k">{a.version} 분석 · {formatTime(a.at)}</div>
            <div className="ag-headline">{a.headline}</div>
            <div className="ag-pills">
              <span className="s-pill warning">{causeName(a.cause.kind)}</span>
              {a.suggestion && <SuggestionPills s={a.suggestion} />}
            </div>
            {a.suspect && (
              <button className="ag-link mono" onClick={onOpenCode}>{a.suspect.path.split("/").at(-1)} · {a.suspect.symbol} · L{a.suspect.lines.join(", L")}</button>
            )}
            {a.suggestion && (
              <pre className="s-pre diff ag-diff">{diffLines(a.suggestion.patch.split("\n").filter((l) => /^[+-][^+-]/.test(l)).join("\n"))}</pre>
            )}
            <div className="ag-actions">
              {devNow && a.suggestion && <button className="s-btn primary small" onClick={onApply}>제안 적용</button>}
              <button className="s-btn small" onClick={onOpenCode}>코드 열기</button>
            </div>
          </div>
        ) : (
          <div className="ag-card"><div className="muted">{analysing ? "SIL 기록과 로컬 실행을 비교하는 중…" : "분석 결과 없음"}</div></div>
        )}

        <div className="ag-sec">활동</div>
        <A2ATimeline audit={audit} />
      </div>
      <div className="ag-foot faint">{account.team} · {account.name}</div>
    </aside>
  );
}

function causeName(kind: string) {
  return kind === "code_robustness" ? "코드 견고성" : kind === "code_logic" ? "코드 로직" : kind;
}

/* ───────────────────────── overview ───────────────────────── */

function Overview({ view, vids }: { view: CapsuleView; vids: CaseVideos | null }) {
  const flow = view.flow;
  const s = view.stage;
  const passed = s.state === "passed";
  const r = view.result;
  const ok = flow?.reruns.filter((x) => x.verdict === "PASS").at(-1);
  // A real CARLA run of the same code outranks the server's PASS: then the case is not fixed yet.
  const carla = flow ? vids?.versions[flow.current]?.sil_carla : undefined;
  const doubt = passed && ok?.source !== "carla_pc" && carla?.verdict === "FAIL";
  const p = flow?.package;

  return (
    <>
      {doubt && <div className="s-callout" data-testid="carla-doubt"><b>미해결 · {flow?.current}</b> 서버 재실행 PASS, CARLA {carla!.contact_s}초 충돌</div>}
      {!doubt && passed && <div className="s-callout success"><b>{flow?.current} PASS</b> · 같은 장면·seed{ok?.source === "carla_pc" ? " · CARLA 확인" : ""}</div>}
      {s.index === 2 && !passed && <div className="s-callout accent">{s.state === "failed" ? "AI 분석 실패 — 에이전트 활동에서 마지막 단계 확인" : "AI 분석 중"}</div>}

      <div className="ov">
        <section className="s-card">
          <h2>AI 분석</h2>
          {flow && flow.analyses.length ? <AnalysisView flow={flow} /> : <p className="muted" style={{ margin: 0 }}>아직 없음</p>}
        </section>
        <div className="ov-side">
          <section className="s-card">
            <h2>결과</h2>
            <KpiTable rows={[
              { label: "v1 · 로컬", k: kpiOf(r.local) },
              { label: "v1 · 클라우드 SIL", k: kpiOf(r.sil) },
              ...(flow?.reruns.filter((x) => x.id !== "v1-server").map((x) => ({ label: x.version + " · " + (x.source === "carla_pc" ? "CARLA" : "재실행"), sub: shortSim(x.simulator), k: x.kpi.sil })) ?? []),
            ]} compact />
          </section>
          {flow && <Conditions flow={flow} />}
          {p && (
            <section className="s-card">
              <h2>패키지</h2>
              <dl className="s-dl">
                <dt>버전</dt><dd>{p.version} <span className="faint mono">{p.commit}</span></dd>
                <dt>시나리오</dt><dd>{p.title} <span className="faint mono">{p.scenario}</span></dd>
                <dt>파라미터</dt><dd className="mono">{p.parameter}={p.parameter_value} · seed {p.seed}</dd>
                <dt>로컬</dt><dd>{shortSim(p.simulators.local)}</dd>
                <dt>SIL</dt><dd>{shortSim(p.simulators.sil)}</dd>
              </dl>
            </section>
          )}
        </div>
      </div>
      {flow && flow.versions.length > 1 && <section className="s-card"><h2>버전</h2><Versions flow={flow} /></section>}
    </>
  );
}

function KpiTable({ rows, compact }: { rows: { label: string; sub?: string; k: Kpi | undefined }[]; compact?: boolean }) {
  return (
    <table className="s-table boxed">
      <thead><tr><th>실행</th><th>판정</th>{!compact && <th>충돌</th>}<th>최소 간격</th>{!compact && <th>제동 요청</th>}{!compact && <th>충돌 속도</th>}</tr></thead>
      <tbody>
        {rows.map((r) => r.k && (
          <tr key={r.label}>
            <td>{r.label}<div className="faint">{r.sub ?? shortSim(r.k.simulator)}</div></td>
            <td><span className={"s-pill " + (r.k.verdict === "PASS" && !r.k.phantom_brake ? "success" : "danger")}>{r.k.verdict}{r.k.collision && compact ? " " + r.k.contact_s + "초" : ""}{r.k.phantom_brake ? " (조기 제동)" : ""}</span></td>
            {!compact && <td>{r.k.collision ? r.k.contact_s + "초" : "-"}</td>}
            <td className="mono">{r.k.min_gap_m} m</td>
            {!compact && <td className="mono">{r.k.brake_request_s != null ? r.k.brake_request_s + "초" : "-"}</td>}
            {!compact && <td className="mono">{r.k.contact_speed_mps != null ? r.k.contact_speed_mps + " m/s" : "-"}</td>}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function kpiOf(r: CapsuleView["result"]["sil"]): Kpi {
  return { verdict: r.verdict, collision: r.verdict === "FAIL", contact_s: r.contact_s, contact_speed_mps: r.contact_speed_mps, min_gap_m: r.min_gap_m, brake_request_s: r.brake_request_s, phantom_brake: false, simulator: r.simulator };
}

function Conditions({ flow }: { flow: Flow }) {
  const a = flow.analyses[0];
  if (!a?.conditions.length) return null;
  return (
    <section className="s-card">
      <h2>조건 차이</h2>
      <table className="s-table boxed">
        <thead><tr><th>조건</th><th>로컬</th><th>SIL</th></tr></thead>
        <tbody>{a.conditions.map((c) => <tr key={c.key}><td>{c.label}</td><td className="mono">{c.local}</td><td className="mono">{c.sil}</td></tr>)}</tbody>
      </table>
    </section>
  );
}

function AnalysisView({ flow }: { flow: Flow }) {
  const [at, setAt] = useState(flow.analyses.length - 1);
  const a = flow.analyses[Math.min(at, flow.analyses.length - 1)];
  return (
    <div className="an">
      {flow.analyses.length > 1 && (
        <div className="an-tabs">
          {flow.analyses.map((x, i) => <button key={i} className={"s-btn small" + (i === at ? " primary" : "")} onClick={() => setAt(i)}>{x.version}</button>)}
        </div>
      )}
      <div className="an-head">{a.headline}</div>
      {a.narrative && <p style={{ margin: "6px 0 0" }}>{a.narrative}</p>}
      <h3 className="s-sub">타임라인</h3>
      <ul className="an-list">{a.timeline.map((l, i) => <li key={i}>{l}</li>)}</ul>
      <h3 className="s-sub">원인</h3>
      <p style={{ margin: 0 }}><span className="s-pill warning">{causeName(a.cause.kind)}</span> {a.cause.text}</p>
      {a.proofs.length > 0 && <><h3 className="s-sub">실험</h3><ul className="an-list">{a.proofs.map((l, i) => <li key={i}>{l}</li>)}</ul></>}
      {a.suspect && (
        <>
          <h3 className="s-sub">의심 코드</h3>
          <p className="mono" style={{ margin: 0 }}>{a.suspect.path} · {a.suspect.symbol} · L{a.suspect.lines.join(", L")}</p>
        </>
      )}
      {a.suggestion && (
        <>
          <h3 className="s-sub">제안 <SuggestionPills s={a.suggestion} /></h3>
          <p style={{ margin: "0 0 6px" }}>{a.suggestion.why}</p>
          <pre className="s-pre diff" title={a.suggestion.verified}>{diffLines(a.suggestion.patch)}</pre>
        </>
      )}
      {a.alternatives.length > 0 && (
        <>
          <h3 className="s-sub">다른 후보</h3>
          <table className="s-table boxed">
            <thead><tr><th>변경</th><th>SIL</th></tr></thead>
            <tbody>{a.alternatives.map((x, i) => <tr key={i}><td className="mono">{x.path.split("/").at(-1)} {x.name} → {x.to}</td><td><span className={"s-pill " + (x.passes ? "success" : "danger")}>{x.passes ? "PASS" : "FAIL"}</span> <span className="faint">{kpiText(x.sil)}</span></td></tr>)}</tbody>
          </table>
        </>
      )}
    </div>
  );
}

/** The server pre-run, and the real CARLA run of the same code when the runner has one. */
function SuggestionPills({ s }: { s: Suggestion & { carla?: CarlaCheck } }) {
  return (
    <span className="sp" title={s.verified}>
      {s.passes ? <span className="s-pill success">사전 실행 PASS</span> : <span className="s-pill danger">사전 실행 FAIL</span>}
      {s.carla && (s.carla.verdict === "PASS"
        ? <span className="s-pill success">CARLA PASS</span>
        : <span className="s-pill danger" data-testid="carla-fail">CARLA {s.carla.contact_s}초 충돌</span>)}
    </span>
  );
}

function Versions({ flow }: { flow: Flow }) {
  return (
    <>
      <table className="s-table boxed">
        <thead><tr><th>버전</th><th>작성</th><th>변경 이유</th><th>바뀐 곳</th><th>재실행</th></tr></thead>
        <tbody>
          {flow.versions.map((v) => {
            const r = flow.reruns.filter((x) => x.version === v.version && x.id !== "v1-server").at(-1);
            return (
              <tr key={v.version}>
                <td><b>{v.version}</b><div className="faint mono">{v.commit}</div></td>
                <td>{v.by}<div className="faint">{formatTime(v.at)}</div></td>
                <td>{v.why}</td>
                <td className="mono faint">{v.changed.length ? v.changed.map((c) => c.path.split("/").at(-1) + ":" + c.lines.join(",")).join(" ") : "기준"}</td>
                <td>{v.version === "v1" ? <span className="s-pill danger">SIL FAIL</span> : r ? <span className={"s-pill " + (r.verdict === "PASS" ? "success" : "danger")}>{r.verdict}</span> : <span className="faint">대기</span>}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
      {flow.versions.filter((v) => v.patch).map((v) => (
        <details key={v.version} style={{ marginTop: 6 }}>
          <summary className="faint">{v.version} 패치</summary>
          <pre className="s-pre diff">{diffLines(v.patch)}</pre>
        </details>
      ))}
    </>
  );
}

/* ───────────────────────── code ───────────────────────── */

function CodeTab({ view, account, onDone, now, applyAsk, onApplied }: {
  view: CapsuleView; account: Account; onDone: () => void; now: boolean; applyAsk: number; onApplied: () => void;
}) {
  const flow = view.flow;
  const a = flow?.analyses.at(-1);
  const current = flow?.current ?? "v1";
  const [version, setVersion] = useState<string | null>(null);
  const shownVersion = version ?? current;
  const [files, setFiles] = useState<Record<string, string> | null>(null);
  const [edited, setEdited] = useState<Record<string, string>>({});
  const [path, setPath] = useState<string | null>(null);
  const [why, setWhy] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [uploadOpen, setUploadOpen] = useState(false);

  useEffect(() => {
    call<{ files: Record<string, string> }>("/v1/capsules/" + view.capsule_key + "/code?version=" + shownVersion).then((d) => { setFiles(d.files); setEdited({}); }).catch(() => undefined);
  }, [view.capsule_key, shownVersion]);

  const editable = now && account.role === "dev" && shownVersion === current;
  const open = path && files?.[path] != null ? path : a?.suspect?.path && files?.[a.suspect.path] != null ? a.suspect.path : Object.keys(files ?? {})[0] ?? "";
  const source = edited[open] ?? files?.[open] ?? "";
  const dirty = Object.entries(edited).filter(([p, src]) => files && src !== files[p]);
  const changedHere = useMemo(() => {
    if (!files || !edited[open]) return [];
    const a1 = files[open].split("\n"), b1 = edited[open].split("\n");
    return b1.map((l, i) => (l !== a1[i] ? i + 1 : 0)).filter(Boolean);
  }, [files, edited, open]);
  const verInfo = flow?.versions.find((v) => v.version === shownVersion);
  const changedFiles = new Set(verInfo?.changed.map((c) => c.path) ?? []);
  const sha = (p: string) => flow?.package.files.find((f) => f.path === p)?.sha;

  const applySuggestion = useCallback(() => {
    const sug = a?.suggestion;
    if (!sug || !files || files[sug.path] == null) return false;
    setVersion(null);
    setPath(sug.path);
    setEdited((e) => ({ ...e, [sug.path]: withConstant(e[sug.path] ?? files[sug.path], sug.name, sug.to) }));
    setWhy((w) => w || sug.path.split("/").at(-1) + " " + sug.name + " " + sug.from + " → " + sug.to + " (AI 제안)");
    return true;
  }, [a, files]);

  useEffect(() => {
    if (applyAsk > 0 && applySuggestion()) onApplied();
  }, [applyAsk, applySuggestion, onApplied]);

  if (!flow || !a) return <p className="muted">AI 분석 뒤에 열려요.</p>;

  async function send() {
    setBusy(true); setError(null);
    try {
      await call("/v1/capsules/" + view.capsule_key + "/versions", { method: "POST", body: JSON.stringify({ by: account.name, why, files: Object.fromEntries(dirty) }) });
      setEdited({}); setWhy("");
      onDone();
    } catch (e) { setError(e instanceof Error ? e.message : "보내지 못했어요"); } finally { setBusy(false); }
  }

  const next = "v" + (flow.versions.length + 1);
  const hl = open === a.suspect?.path ? a.suspect.lines : [];
  const zipName = view.scenario + "_" + shownVersion + ".zip";
  const filesFor = (src: Record<string, string>) => Object.fromEntries(Object.entries(src).map(([p, t]) => [p.replace(/^sil-failure-platform\//, ""), t]));

  return (
    <>
      <div className="cx-bar">
        <label className="cx-ver">
          <span className="faint">버전</span>
          <select className="s-input" value={shownVersion} onChange={(e) => { setVersion(e.target.value === current ? null : e.target.value); setPath(null); }}>
            {flow.versions.map((v) => <option key={v.version} value={v.version}>{v.version}{v.version === current ? " (현재)" : ""} · {v.commit}</option>)}
          </select>
        </label>
        <span className="s-spacer" />
        {editable && <button className={"s-btn small" + (uploadOpen ? " primary" : "")} onClick={() => setUploadOpen(!uploadOpen)}>파일 업로드</button>}
        <button className="s-btn small" data-testid="download-zip" disabled={!files} onClick={() => files && downloadZip(zipName, filesFor(files))}>⤓ 전체 받기 (.zip)</button>
      </div>

      {editable && uploadOpen && (
        <UploadPanel view={view} flow={flow} account={account} onDone={onDone}
          onLoadEditor={(f) => { setEdited({ ...edited, ...f }); setPath(Object.keys(f)[0] ?? null); setUploadOpen(false); }} />
      )}

      <div className="cx">
        <ul className="fl" aria-label="파일">
          {Object.keys(files ?? {}).map((p) => {
            const name = p.split("/").at(-1)!;
            const mod = edited[p] != null && files && edited[p] !== files[p];
            return (
              <li key={p} className={"fl-row" + (p === open ? " on" : "")}>
                <button className="fl-open" onClick={() => setPath(p)} title={p + (sha(p) ? " · " + sha(p) : "")}>
                  <span className="fl-name mono">{name}{mod ? " ●" : ""}</span>
                  <span className="fl-path mono">{p.split("/").slice(0, -1).join("/")}</span>
                  <span className="fl-tags">
                    {p === a.suspect?.path && <span className="s-pill warning">의심</span>}
                    {changedFiles.has(p) && <span className="s-pill accent">변경</span>}
                  </span>
                </button>
                <button className="fl-dl" aria-label={name + " 받기"} title={name + " 받기"} onClick={() => downloadText(name, files![p])}>⤓</button>
              </li>
            );
          })}
        </ul>
        <div className="cx-edit">
          <div className="cx-path mono">
            {open}
            {open && <button className="s-btn ghost small" onClick={() => downloadText(open.split("/").at(-1)!, files?.[open] ?? source)}>⤓ 받기</button>}
            {!editable && <span className="faint">읽기 전용</span>}
          </div>
          {files ? <CodePane path={open} source={source} highlight={hl} changed={changedHere} editable={editable} onChange={(src) => setEdited({ ...edited, [open]: src })} /> : <p className="muted">불러오는 중…</p>}
          <div className="cx-legend faint"><i className="hl" /> AI 의심 <i className="ch" /> 수정됨</div>
          {editable && (
            <div className="cx-send">
              <button className="s-btn small" onClick={applySuggestion} disabled={!a.suggestion}>AI 제안 적용</button>
              <input id="why" className="s-input" value={why} onChange={(e) => setWhy(e.target.value)} placeholder="변경 이유 (테스트팀에 표시)" aria-label="변경 이유" />
              <button className="s-btn primary" data-testid="send-version" disabled={busy || !dirty.length || !why.trim()} onClick={send}>
                {busy ? "보내는 중…" : next + " 보내기"}{dirty.length ? " · 파일 " + dirty.length + "개" : ""}
              </button>
              {error && <p className="s-error">{error}</p>}
            </div>
          )}
        </div>
      </div>
    </>
  );
}

/* ───────────────────────── replay ───────────────────────── */

function pick(runs: ReplayRun[], ...ids: string[]) {
  return ids.map((i) => runs.find((r) => r.id === i)).filter((r): r is ReplayRun => !!r);
}

function divergenceMarks(a?: Analysis): Mark[] {
  return a?.divergence ? [{ t: a.divergence.t, label: "처음 갈라짐" }] : [];
}

function latestPair(flow: Flow | undefined, runs: ReplayRun[]) {
  const v = flow?.analyses.at(-1)?.version ?? "v1";
  const pair = pick(runs, v + "-server-local", v + "-server-sil");
  return pair.length === 2 ? pair : pick(runs, "local", "sil");
}

function ReplayTab({ view, runs, vids }: { view: CapsuleView; runs: ReplayRun[]; vids: CaseVideos | null }) {
  const flow = view.flow;
  const a = flow?.analyses.at(-1);
  const pair = latestPair(flow ?? undefined, runs);
  const lastRun = flow?.reruns.filter((r) => r.id !== "v1-server").at(-1);
  const after = lastRun ? pick(runs, "v1-server-sil", lastRun.version + "-server-sil", lastRun.version + "-carla-sil") : [];
  if (runs.length === 0) return <p className="muted">불러오는 중…</p>;
  return (
    <>
      {pair.length === 2 && (
        <section className="s-card">
          <h2>{a?.version ?? "v1"} · 로컬 vs 클라우드 SIL</h2>
          <Replay runs={pair} marks={divergenceMarks(a ?? flow?.analyses[0])} videos={pairSlots(vids, a?.version ?? "v1")} />
        </section>
      )}
      {lastRun && after.length >= 2 && (
        <section className="s-card">
          <h2>v1 vs {lastRun.version} · SIL 조건</h2>
          <Replay runs={after} videos={beforeAfterSlots(vids, lastRun.version)} />
        </section>
      )}
    </>
  );
}

function noEsmini(vids: CaseVideos, v: string) {
  const r = vids.renderer;
  if (r.rendering.includes(v)) return "esmini 녹화 중…";
  if (!r.available) return "esmini 녹화 불가 (" + r.reason + ")";
  if (r.error) return "esmini 녹화 실패: " + r.error;
  return "esmini 영상 없음";
}
const NO_CARLA = (v: string) => v + " CARLA 영상 없음";

/** Local (esmini) next to cloud SIL for one version: CARLA when the runner filmed it, else the server's esmini SIL film. */
function pairSlots(vids: CaseVideos | null, v: string): VideoSlot[] | undefined {
  if (!vids) return undefined;
  const x = vids.versions[v];
  const sil = x?.sil_carla ?? x?.sil_esmini ?? null;
  return [
    { key: "local-" + v, title: "로컬 · esmini · " + v, entry: x?.local_esmini ?? null, missing: noEsmini(vids, v) },
    { key: "sil-" + v, title: "클라우드 SIL · " + (sil?.simulator_kind === "esmini" ? "esmini" : "CARLA") + " · " + v, entry: sil, missing: NO_CARLA(v) },
  ];
}

/** Before (v1) and after (v) under SIL conditions, on the same simulator: CARLA when both exist, else esmini. */
function beforeAfterSlots(vids: CaseVideos | null, v: string): VideoSlot[] | undefined {
  if (!vids) return undefined;
  const before = vids.versions.v1, after = vids.versions[v];
  const carla = !!after?.sil_carla || !after?.sil_esmini;
  const sim = carla ? "CARLA" : "esmini";
  const choose = (x?: VersionVideos) => (carla ? x?.sil_carla : x?.sil_esmini) ?? null;
  const why = (ver: string) => (carla ? NO_CARLA(ver) : noEsmini(vids, ver));
  return [
    { key: "before", title: "v1 · " + sim + " SIL", entry: choose(before), missing: why("v1") },
    { key: "after", title: v + " · " + sim + " SIL", entry: choose(after), missing: why(v) },
  ];
}

/* ───────────────────────── rerun ───────────────────────── */

function RerunTab({ view, runs, vids, account, onRerun, busy, onDone, now }: {
  view: CapsuleView; runs: ReplayRun[]; vids: CaseVideos | null; account: Account; onRerun: () => void; busy: boolean; onDone: () => void; now: boolean;
}) {
  const flow = view.flow;
  const [error, setError] = useState<string | null>(null);
  const [uploading, setUploading] = useState(false);
  if (!flow) return <p className="muted">수정 버전이 오면 열려요.</p>;
  const v = flow.current;
  const ver = flow.versions.at(-1)!;
  const mine = now && account.role === "test";
  const lastRun = flow.reruns.filter((r) => r.id !== "v1-server").at(-1);
  const shownVersion = now ? v : lastRun?.version;
  const beforeAfter = shownVersion ? pick(runs, "v1-server-sil", shownVersion + "-server-sil", shownVersion + "-carla-sil") : [];

  async function downloadBundle() {
    const data = await call<unknown>("/v1/capsules/" + view.capsule_key + "/bundle");
    downloadText(flow!.carla.bundle, JSON.stringify(data, null, 2));
  }

  async function upload(file: File | undefined) {
    if (!file) return;
    setError(null);
    if (file.name !== flow!.carla.file) { setError(flow!.carla.file + " 파일이 필요해요 (받은 파일: " + file.name + ")"); return; }
    let body: unknown;
    try { body = JSON.parse(await file.text()); } catch { setError("JSON 파일이 아니에요"); return; }
    setUploading(true);
    try {
      await call("/v1/capsules/" + view.capsule_key + "/reruns/carla?by=" + encodeURIComponent(account.name), { method: "POST", body: JSON.stringify(body) });
      onDone();
    } catch (e) { setError(e instanceof Error ? e.message : "올리지 못했어요"); } finally { setUploading(false); }
  }

  return (
    <>
      {now && (
        <section className="s-card rr">
          <div className="rr-row">
            <div>
              <div className="rr-title">{v} <span className="faint">· {ver.by} · {formatTime(ver.at)}</span></div>
              <div className="muted">{ver.why}</div>
              <div className="faint mono">{view.scenario} · {view.parameter_value} · seed {view.seed} · SIL 조건</div>
            </div>
            <span className="s-spacer" />
            {mine ? <button className="s-btn primary" data-testid="rerun" disabled={busy} onClick={onRerun}>{busy ? "돌리는 중…" : v + " 재실행"}</button> : <span className="s-pill neutral">테스트팀 차례</span>}
          </div>
          <details className="rr-carla">
            <summary>CARLA로 확인 (테스트 PC)</summary>
            <ol className="carla-steps">
              <li><button className="s-btn small" onClick={downloadBundle}>⤓ {flow.carla.bundle}</button></li>
              <li><div className="s-pre">{flow.carla.command}</div></li>
              <li>
                {mine ? (
                  <label className="s-btn small" style={{ display: "inline-block" }}>
                    {uploading ? "올리는 중…" : flow.carla.file + " 업로드"}
                    <input type="file" accept="application/json,.json" data-testid="upload" hidden disabled={uploading} onChange={(e) => upload(e.target.files?.[0])} />
                  </label>
                ) : <span className="mono">{flow.carla.file}</span>}
              </li>
            </ol>
          </details>
          {error && <div className="up-err">{error}</div>}
        </section>
      )}

      {flow.reruns.length > 0 ? (
        <section className="s-card">
          <h2>재실행 결과</h2>
          <KpiTable rows={flow.reruns.flatMap((r) => [
            { label: r.version + " · SIL", sub: (r.source === "carla_pc" ? "테스트 PC · " : "서버 · ") + shortSim(r.simulator) + " · " + r.by, k: r.kpi.sil },
            ...(r.kpi.local ? [{ label: r.version + " · 로컬", sub: "서버 · " + shortSim(r.simulator), k: r.kpi.local }] : []),
          ])} />
        </section>
      ) : !now && <p className="muted">재실행 기록 없음</p>}

      {beforeAfter.length >= 2 ? (
        <section className="s-card">
          <h2>v1 vs {shownVersion}</h2>
          <Replay runs={beforeAfter} videos={beforeAfterSlots(vids, shownVersion!)} />
        </section>
      ) : now && vids && (
        <section className="s-card">
          <h2>v1 vs {v} · 영상</h2>
          <SimVideos slots={beforeAfterSlots(vids, v)!} />
        </section>
      )}
    </>
  );
}

/* ───────────────────────── upload ───────────────────────── */

function diffLines(text: string) {
  return text.split("\n").map((l, i) => <span key={i} className={l.startsWith("+") && !l.startsWith("+++") ? "add" : l.startsWith("-") && !l.startsWith("---") ? "del" : ""}>{l + "\n"}</span>);
}

function uploadWhy(u: UploadResult, withSuggestion: boolean) {
  const parts = u.changed.flatMap((f) => f.constants.length ? f.constants.map((c) => c.name + " " + c.from + "→" + c.to) : f.symbols.map((x) => f.path.split("/").at(-1) + " " + x));
  const sug = u.analysis.suggestion;
  return ("업로드 " + u.filename + ": " + parts.join(", ") + (withSuggestion && sug ? " + " + sug.name + " " + sug.from + "→" + sug.to + " (AI 제안)" : "")).slice(0, 480);
}

/** The dev team uploads a .py or .ipynb; the server maps, diffs, runs and explains it. */
function UploadPanel({ view, flow, account, onDone, onLoadEditor }: {
  view: CapsuleView; flow: Flow; account: Account; onDone: () => void; onLoadEditor: (files: Record<string, string>) => void;
}) {
  const last = flow.uploads?.filter((u) => u.version === flow.current).at(-1) ?? null;
  const [res, setRes] = useState<UploadResult | null>(last);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const next = "v" + (flow.versions.length + 1);

  async function pickFile(file: File | undefined) {
    if (!file) return;
    setError(null);
    const ext = file.name.includes(".") ? "." + file.name.split(".").at(-1)!.toLowerCase() : "";
    if (ext !== ".py" && ext !== ".ipynb") { setError(".py 또는 .ipynb만 올릴 수 있어요"); return; }
    setBusy("analyse");
    try {
      const content = await file.text();
      setRes(await call<UploadResult>("/v1/capsules/" + view.capsule_key + "/uploads", { method: "POST", body: JSON.stringify({ by: account.name, filename: file.name, content }) }));
    } catch (e) { setError(e instanceof Error ? e.message : "올리지 못했어요"); } finally { setBusy(null); }
  }

  async function send(files: Record<string, string>, why: string, source: string) {
    setBusy("send"); setError(null);
    try {
      await call("/v1/capsules/" + view.capsule_key + "/versions", { method: "POST", body: JSON.stringify({ by: account.name, why, files, source }) });
      onDone();
    } catch (e) { setError(e instanceof Error ? e.message : "보내지 못했어요"); } finally { setBusy(null); }
  }

  const a = res?.analysis;
  return (
    <div className="up" data-testid="upload-panel">
      <div className="up-drop">
        <label className="s-btn primary small" style={{ display: "inline-block" }}>
          {busy === "analyse" ? "분석 중…" : "파일 선택"}
          <input type="file" accept=".py,.ipynb,text/x-python,application/x-ipynb+json" data-testid="code-upload" hidden disabled={!!busy} onChange={(e) => { pickFile(e.target.files?.[0]); e.target.value = ""; }} />
        </label>
        <span className="faint">.py · .ipynb</span>
      </div>
      {error && <div className="up-err" data-testid="upload-error">{error}</div>}
      {res && a && (
        <div data-testid="upload-result" style={{ marginTop: 12 }}>
          <div className="an-head">{a.headline} <span className="faint mono" style={{ fontSize: 12, fontWeight: 400 }}>{res.filename}{res.kind === "ipynb" ? " · 셀 " + res.cells.join(", ") : ""}</span></div>
          <div className="s-grid2" style={{ marginTop: 10 }}>
            <div>
              <h3 className="s-sub">변경 ({res.version} 대비)</h3>
              {res.changed.map((f) => <pre key={f.path} className="s-pre diff">{diffLines(f.diff)}</pre>)}
              <ul className="an-list">{a.summary.map((l, i) => <li key={i}>{l}</li>)}</ul>
            </div>
            <div>
              <h3 className="s-sub">사전 실행</h3>
              <KpiTable compact rows={[
                ...(res.kpi.current.sil ? [{ label: res.version + " · SIL", k: res.kpi.current.sil }] : []),
                { label: "업로드 · SIL", k: res.kpi.upload.sil },
                { label: "업로드 · 로컬", k: res.kpi.upload.local },
              ]} />
              <ul className="an-list" style={{ marginTop: 8 }}>{a.explain.map((l, i) => <li key={i}>{l}</li>)}</ul>
              {a.suggestion && (
                <>
                  <h3 className="s-sub">추가 제안 <SuggestionPills s={a.suggestion} /></h3>
                  <pre className="s-pre diff">{diffLines(a.suggestion.patch)}</pre>
                </>
              )}
            </div>
          </div>
          {(res.videos.sil || res.videos.local) && (
            <SimVideos slots={[
              { key: "u-local", title: "로컬 · esmini", entry: res.videos.local, missing: "esmini 영상 없음" },
              { key: "u-sil", title: "SIL · CARLA", entry: res.videos.sil, missing: "CARLA 영상 없음" },
            ]} />
          )}
          <div className="up-actions">
            <button className="s-btn primary" data-testid="send-upload" disabled={!!busy} onClick={() => send(res.files, uploadWhy(res, false), "upload:" + res.filename)}>
              {busy === "send" ? "보내는 중…" : next + " 보내기"}
            </button>
            {a.suggestion && (
              <button className="s-btn" data-testid="send-upload-suggestion" disabled={!!busy} onClick={() => send(a.suggestion!.files, uploadWhy(res, true), "upload:" + res.filename + "+ai")}>
                제안 포함해서 보내기
              </button>
            )}
            <button className="s-btn" disabled={!!busy} onClick={() => onLoadEditor(res.files)}>편집기로 열기</button>
          </div>
        </div>
      )}
    </div>
  );
}
