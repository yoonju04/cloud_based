"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { Shell } from "../../../components/Shell";
import { Replay, type Mark } from "../../../components/Replay";
import { CodePane, withConstant } from "../../../components/CodePane";
import { A2ATimeline } from "../../../components/A2ATimeline";
import { A2APanel } from "../../../components/A2APanel";
import { LocalPackage } from "../../../components/LocalPackage";
import { SimVideos, type VideoSlot } from "../../../components/SimVideos";
import { AgentChat } from "../../../components/AgentChat";
import { SweepPanel } from "../../../components/Sweep";
import { HOME, type Account } from "../../../lib/account";
import { downloadText, downloadZip } from "../../../lib/download";
import type { CarlaStatus } from "../../../components/CarlaRunner";
import {
  EVIDENCE_LABEL, SEVERITY, call, caseName, formatTime, kpiText, shortSim, turnLabel, type CapsuleRun, type Dispatch,
  type AdapterStamp, type Analysis, type AuditEntry, type CapsuleView, type CarlaCheck, type CaseVideos, type Flow, type Kpi, type ReplayRun, type Suggestion,
  type UploadResult, type VersionVideos,
} from "../../../lib/handoff";

type StepState = "done" | "now" | "todo";
type Owner = "dev" | "test" | "ai" | "result";
type Step = { label: string; owner: Owner; state: StepState; note: string };
type Tab = "overview" | "code" | "replay" | "rerun" | "verify" | "bundle" | "capsule" | "activity";

const OWNER_NAME: Record<Owner, string> = { dev: "개발팀", test: "테스트팀", ai: "AI", result: "결과" };
// The dev team fixes code; the test team bundles the capsule, sends it, and checks whether new versions pass.
// The test team never sees what the dev team changed in the code (no change/diff tab, no change reasons).
const TABS: Record<"dev" | "test", [Tab, string][]> = {
  dev: [["overview", "개요"], ["code", "코드"], ["replay", "리플레이"], ["rerun", "재실행"], ["capsule", "캡슐"], ["activity", "활동"]],
  test: [["bundle", "캡슐 동봉"], ["verify", "검증"], ["replay", "리플레이"], ["capsule", "캡슐"], ["activity", "활동"]],
};
// Activity entries that carry the dev team's code change; hidden on the test team's screen.
const CHANGE_ENTRIES = new Set(["version", "code_upload", "upload_analysis"]);

function buildSteps(view: CapsuleView): Step[] {
  const s = view.stage;
  const flow = view.flow;
  const v = flow?.current ?? "v1";
  const passed = s.state === "passed";
  const at = (i: number): StepState => (passed || i < s.index ? "done" : i === s.index ? "now" : "todo");
  const sil = view.result.sil;
  const last = flow?.reruns.filter((r) => r.id !== "v1-server").at(-1);
  const draft = view.dispatch?.state === "draft";
  return [
    { label: "코드 인계", owner: "dev", state: "done", note: (flow?.package.version ?? "v1") + " · " + (flow?.package.commit ?? "") },
    { label: "클라우드 SIL", owner: "test", state: "done", note: shortSim(sil.simulator) + " · " + (sil.verdict === "FAIL" ? "FAIL " + sil.contact_s + "초" : sil.verdict) },
    ...(view.dispatch ? [{ label: "캡슐 동봉·전송", owner: "test" as Owner, state: (draft ? "now" : "done") as StepState, note: draft ? "확인 후 전송" : "전송 " + formatTime(view.dispatch.sent_at) }] : []),
    { label: "AI 분석", owner: "ai", state: draft ? "todo" : at(2), note: s.index === 2 && !passed ? (s.state === "failed" ? "실패" : "분석 중") : flow ? flow.analyses.length + "회" : "" },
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
  const [open, setState] = useState(false);
  useEffect(() => { setState(window.localStorage.getItem("case.agent") === "1" && window.innerWidth > 1100); }, []);
  useEffect(() => {
    document.body.classList.toggle("agent-open", open);
    return () => document.body.classList.remove("agent-open");
  }, [open]);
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
  const [focus, setFocus] = useState<{ path: string; line: number; n: number } | null>(null);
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
  const draft = view.dispatch?.state === "draft";
  const tabs = TABS[account.role].filter(([t]) => t !== "bundle" || !!view.dispatch);
  const fallback: Tab = account.role === "test" ? (draft ? "bundle" : "verify") : devNow ? "code" : "overview";
  const shown: Tab = tab && tabs.some(([t]) => t === tab) ? tab : fallback;
  const turn = turnLabel(view.stage.turn, account.role);
  const steps = buildSteps(view);
  const done = () => load();

  async function rerun() {
    setBusy(true); setActionError(null);
    try {
      await call("/v1/capsules/" + view!.capsule_key + "/reruns", { method: "POST", body: JSON.stringify({ by: account.name }) });
      setTab(account.role === "test" ? "verify" : "rerun");
      load();
    } catch (e) { setActionError(e instanceof Error ? e.message : "재실행하지 못했어요"); } finally { setBusy(false); }
  }

  // An agent button takes the user to a tab: bring the tabs into view, and move the panel out of the way where it covers the page.
  function go(t: Tab) {
    setTab(t);
    if (window.innerWidth <= 1100) setAgent(false);
    window.requestAnimationFrame(() => document.querySelector(".ct-tabs")?.scrollIntoView({ behavior: "smooth", block: "start" }));
  }

  return (
    <div className="cs">
      <div className="cs-main">
        <p style={{ margin: "0 0 6px" }}><Link className="faint" href={HOME[account.role]}>← 작업함</Link></p>
        <div className="s-titlerow">
          <h1>{view.title}</h1>
          <span className={"s-pill " + view.stage.tone}>{view.stage.label}</span>
          {turn && <span className={"s-pill " + (turn === "내 차례" ? "accent mine-big" : "neutral")}>{turn}</span>}
          <span className="s-spacer" />
          {devNow && shown !== "code" && <button className="s-btn primary small" onClick={() => setTab("code")}>코드 수정</button>}
          {testNow && <button className="s-btn primary small" data-testid="rerun-top" disabled={busy} onClick={rerun}>{busy ? "돌리는 중…" : flow?.current + " 재실행"}</button>}
          <button className={"s-btn small" + (agent ? " on" : "")} onClick={() => setAgent(!agent)}>✦ 에이전트에게 묻기</button>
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

        {draft && account.role === "dev" ? (
          <div className="s-callout" data-testid="dev-draft-wait"><b>테스트팀이 캡슐을 동봉하는 중이에요.</b> 테스트팀이 내용을 확인하고 "개발팀에 전송"을 누르면 AI 분석과 함께 여기로 와요.</div>
        ) : <>
        <div className="ct-tabs" role="tablist">
          {tabs.map(([t, label]) => (
            <button key={t} role="tab" aria-selected={shown === t} className={"ct-tab" + (shown === t ? " on" : "")} onClick={() => setTab(t)}>
              {label}
              {t === "code" && devNow && <span className="ct-dot" aria-label="내 차례" />}
              {t === "verify" && testNow && <span className="ct-dot" aria-label="내 차례" />}
              {t === "bundle" && draft && <span className="ct-dot" aria-label="내 차례" />}
            </button>
          ))}
        </div>

        {shown === "overview" && <Overview view={view} vids={vids} account={account} />}
        {account.role === "dev" && (
          <div hidden={shown !== "code"}>
            <CodeTab view={view} account={account} onDone={done} now={!passed && view.stage.index === 3} applyAsk={applyAsk} onApplied={() => setApplyAsk(0)} focus={focus} />
          </div>
        )}
        {shown === "replay" && <ReplayTab view={view} runs={runs} vids={vids} />}
        {shown === "activity" && (
          <>
            <section className="s-card">
              <h2>에이전트끼리 주고받은 작업 (A2A · 테스트팀 ↔ 개발팀)</h2>
              <p className="faint" style={{ margin: "0 0 8px" }}>흩어진 로그를 사람이 뒤지지 않도록, 각 팀 에이전트가 필요한 것만 요청하고 근거(기록 파일 · 필드/행)가 달린 답을 받아요. 줄마다 실제로 주고받은 JSON-RPC 요청·응답 원본을 펼쳐 볼 수 있어요.</p>
              <A2APanel capsuleKey={id} refresh={audit.length} hideSkills={account.role === "test" ? ["explain_change"] : undefined} />
            </section>
            <section className="s-card">
              <h2>팀 메시지 · 에이전트 도구 호출 (감사 로그)</h2>
              <A2ATimeline audit={account.role === "test" ? audit.filter((a) => !CHANGE_ENTRIES.has(a.tool_name)) : audit} />
            </section>
          </>
        )}
        {shown === "capsule" && <CapsuleTab view={view} account={account} />}
        {shown === "bundle" && <BundleTab view={view} vids={vids} account={account} onDone={done} />}
        {shown === "verify" && <VerifyTab view={view} runs={runs} vids={vids} account={account} onRerun={rerun} busy={busy} onDone={done} />}
        {shown === "rerun" && <RerunTab view={view} runs={runs} vids={vids} account={account} onRerun={rerun} busy={busy} onDone={done} now={!passed && view.stage.index === 4} />}
        </>}
      </div>

      <AgentChat caseKey={view.capsule_key} role={account.role} open={agent} onOpen={() => setAgent(true)} onClose={() => setAgent(false)}
        turnKey={view.stage.state + ":" + (flow?.current ?? "")}
        onAction={({ id, target }) => {
          if (id === "apply") { go("code"); setApplyAsk((n) => n + 1); }
          else if (id === "rerun") { go(account.role === "test" ? "verify" : "rerun"); rerun(); }
          else if (id === "code" && account.role === "dev") {
            go("code");
            if (target) setFocus((f) => ({ ...target, n: (f?.n ?? 0) + 1 }));
          } else if (id === "code") go("replay");  // the test team has no code/change view
          else if (id === "replay") go("replay");
        }} />
    </div>
  );
}

function causeName(kind: string) {
  return kind === "code_robustness" ? "코드 견고성" : kind === "code_logic" ? "코드 로직" : kind;
}

/* ───────────────────────── overview ───────────────────────── */

/** Where the case has come to: passed, passed only off CARLA, or still being analysed. */
function StatusBanner({ view, vids }: { view: CapsuleView; vids: CaseVideos | null }) {
  const flow = view.flow;
  const s = view.stage;
  const passed = s.state === "passed";
  const ok = flow?.reruns.filter((x) => x.verdict === "PASS").at(-1);
  // A real CARLA run of the same code outranks the server's PASS: then the case is not fixed yet.
  const carla = flow ? vids?.versions[flow.current]?.sil_carla : undefined;
  if (passed && ok?.source !== "carla_pc" && carla?.verdict === "FAIL") return <div className="s-callout" data-testid="carla-doubt"><b>미해결 · {flow?.current}</b> 서버 재실행 PASS, CARLA {carla.contact_s}초 충돌</div>;
  if (passed) return <div className="s-callout success"><b>{flow?.current} PASS</b> · 같은 장면·seed{ok?.source === "carla_pc" ? " · CARLA 확인" : ""}</div>;
  if (s.index === 2) return <div className="s-callout accent">{s.state === "failed" ? "AI 분석 실패 — 활동 탭에서 마지막 단계 확인" : "AI 분석 중"}</div>;
  return null;
}

const ADAPTER_NAME: Record<string, string> = { carla: "CARLA", esmini: "esmini", python: "Python 월드", veos: "VEOS", simphera: "SIMPHERA" };

/** Which simulator adapter produced each side of this case (GET /v1/capsules/{key} → adapters). */
function AdapterCard({ view }: { view: CapsuleView }) {
  const a = view.adapters;
  if (!a) return null;
  const row = (label: string, s: AdapterStamp | null) => (
    <><dt>{label}</dt><dd>{s ? <>{ADAPTER_NAME[s.simulator_id] ?? s.simulator_id} 어댑터 <span className="mono faint">v{s.adapter_version}</span>
      <div className="faint">{s.recorded ? "캡슐에 기록됨" : "실행 기록의 시뮬레이터 이름으로 확인"} · <span className="mono">{s.simulator_label}</span></div></> : <span className="faint">알 수 없음</span>}</dd></>
  );
  return (
    <section className="s-card" data-testid="case-adapter">
      <h2>시뮬레이터 어댑터</h2>
      <dl className="s-dl">
        {row("로컬", a.local)}
        {row("SIL", a.sil)}
      </dl>
      <div style={{ marginTop: 8 }}><Link className="faint" href="/adapters">어댑터 레이어 보기 →</Link></div>
    </section>
  );
}

function Overview({ view, vids, account }: { view: CapsuleView; vids: CaseVideos | null; account: Account }) {
  const flow = view.flow;
  const r = view.result;
  const p = flow?.package;

  return (
    <>
      <StatusBanner view={view} vids={vids} />
      {account.role === "dev" && view.dispatch?.state === "sent" && <ReceivedCapsule view={view} account={account} />}

      <div className="ov">
        <section className="s-card">
          <h2>AI 분석 <AiBadge view={view} /></h2>
          {flow && flow.analyses.length ? <AnalysisView flow={flow} /> : <p className="muted" style={{ margin: 0 }}>아직 없음</p>}
          {flow && flow.analyses.length > 0 && <LocalPackage capsuleKey={view.capsule_key} flow={flow} version={flow.analyses[flow.analyses.length - 1].version} by={account.role === "dev" ? account.name : undefined} />}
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
          <AdapterCard view={view} />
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

type ExperimentRow = { test: string; result: string; means: string; key: boolean };

/** Analyses stored before the experiment rows existed carry only sentences: split those the same way. */
function experimentRows(a: Analysis): ExperimentRow[] {
  if (a.experiments) return a.experiments;
  return a.proofs.map((p) => {
    const [head, tail] = p.split(/ → | — /);
    const m = /^(.*?)(\d+번 중 \d+번 충돌|제동 요청 [\d.]+초)$/.exec(head.replace(/ 다시 돌리면 | 다시 넣으면 /, " "));
    return m ? { test: m[1].trim(), result: m[2], means: (tail ?? "").replace(/이에요$|해요.*$/, "").replace(/^이 조건이 /, ""), key: /결정적/.test(tail ?? "") }
      : { test: p, result: "", means: "", key: false };
  });
}

function decisiveOf(a: Analysis): string[] {
  if (a.decisive) return a.decisive;
  const m = /결정적인 조건은 (.+?)이에요/.exec(a.cause.text);
  return m ? [m[1]] : [];
}

const SIGNAL_NAME: Record<string, string> = { request: "가속 요청", gap: "앞차와의 간격" };
const sec = (v: number | null | undefined) => (v == null ? "-" : v.toFixed(2) + "초");

/** The few facts to read first: what happened, where the runs part, what decides it. */
function AnalysisSummary({ a }: { a: Analysis }) {
  const { local, sil } = a.kpi;
  const decisive = decisiveOf(a);
  return (
    <>
      <div className="an-head">{a.headline}</div>
      <div className="an-tiles">
        <div className="an-tile">
          <span className="k">결과</span>
          <span><span className={"s-pill " + (sil.verdict === "PASS" ? "success" : "danger")}>SIL {sil.verdict}</span> {sil.collision ? sec(sil.contact_s) + " 충돌 · " + sil.contact_speed_mps + " m/s" : "최소 " + sil.min_gap_m + " m"}</span>
          <span className="faint">로컬 {local.verdict} · {local.collision ? sec(local.contact_s) + " 충돌" : "최소 " + local.min_gap_m + " m"}</span>
        </div>
        <div className="an-tile">
          <span className="k">처음 갈라짐</span>
          {a.divergence ? <>
            <b>{sec(a.divergence.t)}</b>
            <span className="faint">{SIGNAL_NAME[a.divergence.signal] ?? a.divergence.signal} · 로컬 {a.divergence.local} / SIL {a.divergence.sil}</span>
          </> : <span className="faint">없음</span>}
        </div>
        <div className="an-tile">
          <span className="k">원인</span>
          <span><span className="s-pill warning">{causeName(a.cause.kind)}</span></span>
          <span className="faint">{decisive.length ? "결정적: " + decisive.join(", ") : "결정적 조건 없음"}</span>
        </div>
      </div>
    </>
  );
}

type ReasonStep = { did: string; got: string; so: string; key?: boolean };

/** How the analysis came to its conclusion, step by step, from the numbers it stored. */
function reasoningSteps(a: Analysis, rows: ExperimentRow[]): ReasonStep[] {
  const { local, sil } = a.kpi;
  const steps: ReasonStep[] = [];
  if (a.divergence) steps.push({
    did: "로컬과 SIL 주행 기록을 시간축으로 비교",
    got: sec(a.divergence.t) + "에 " + (SIGNAL_NAME[a.divergence.signal] ?? a.divergence.signal) + "이 처음 달라짐 (로컬 " + a.divergence.local + " / SIL " + a.divergence.sil + ")",
    so: "이 시점부터 두 실행이 다르게 움직였어요",
  });
  steps.push({
    did: "같은 코드의 로컬·SIL 결과 비교",
    got: "로컬 " + local.verdict + ", SIL " + sil.verdict,
    so: local.verdict === "PASS" && sil.verdict === "FAIL" ? "코드 로직은 맞고, 현실 조건을 버틸 여유가 없어요" : local.verdict === "FAIL" ? "이상 조건에서도 실패해서 로직 자체가 문제예요" : "결과 차이 없음",
    key: true,
  });
  for (const r of rows.filter((r) => /빼고/.test(r.test))) steps.push({ did: r.test, got: r.result, so: r.key ? "이 조건이 충돌을 결정해요" : "이 조건만으로는 설명이 안 돼요", key: r.key });
  for (const r of rows.filter((r) => /재생|재입력|같은 입력/.test(r.test))) steps.push({ did: r.test, got: r.result, so: r.key ? "코드가 SIL에서 다르게 돌았어요" : "코드는 SIL과 똑같이 판단했어요 → 고칠 건 판단 기준", key: r.key });
  for (const r of rows.filter((r) => !/빼고|재생|재입력|같은 입력/.test(r.test))) steps.push({ did: r.test, got: r.result, so: r.means, key: r.key });
  const s = a.suggestion;
  if (s) {
    const tried = [{ name: s.name, to: s.to, passes: s.passes, gap: s.result.sil.min_gap_m }, ...a.alternatives.map((x) => ({ name: x.name, to: x.to, passes: x.passes, gap: x.sil.min_gap_m }))];
    const ok = tried.filter((t) => t.passes);
    steps.push({
      did: "수정 후보 " + tried.length + "개를 SIL 조건으로 각각 실행",
      got: ok.length + "개 통과 (" + ok.map((t) => t.name + " " + t.to + " → 최소 " + t.gap + " m").join(", ") + "), " + (tried.length - ok.length) + "개 실패",
      so: "통과한 것 중 여유가 가장 큰 " + s.name + " " + s.from + " → " + s.to + " 선택",
      key: true,
    });
    const carla = (s as Suggestion & { carla?: CarlaCheck }).carla;
    if (carla) steps.push({ did: "같은 코드를 CARLA로 녹화", got: carla.verdict + (carla.min_gap_m != null ? " · 최소 " + carla.min_gap_m + " m" : ""), so: carla.verdict === "PASS" ? "실제 시뮬레이터에서도 통과 — 제안 확정" : "CARLA에선 아직 실패 — 다른 수정 필요", key: carla.verdict !== "PASS" });
  }
  return steps;
}

function Reasoning({ a, rows }: { a: Analysis; rows: ExperimentRow[] }) {
  return (
    <ol className="rs">
      {reasoningSteps(a, rows).map((st, i) => (
        <li key={i} className={st.key ? "key" : undefined}>
          <span className="rs-n">{i + 1}</span>
          <div>
            <div className="rs-did">{st.did}</div>
            <div className="rs-got">{st.got}</div>
            <div className="rs-so">→ {st.so}</div>
          </div>
        </li>
      ))}
    </ol>
  );
}

function AnalysisView({ flow }: { flow: Flow }) {
  const [at, setAt] = useState(flow.analyses.length - 1);
  const a = flow.analyses[Math.min(at, flow.analyses.length - 1)];
  const s = a.suggestion;
  const rows = experimentRows(a);
  const { local, sil } = a.kpi;
  return (
    <div className="an">
      {flow.analyses.length > 1 && (
        <div className="an-tabs">
          {flow.analyses.map((x, i) => <button key={i} className={"s-btn small" + (i === at ? " primary" : "")} onClick={() => setAt(i)}>{x.version}</button>)}
        </div>
      )}
      <AnalysisSummary a={a} />

      {(s || a.suspect) && (
        <>
          <h3 className="s-sub">수정 제안 {s && <SuggestionPills s={s} />}</h3>
          <div className="an-fix">
            {s ? <><code>{s.name}</code> <span className="mono">{s.from} → <b>{s.to}</b></span></> : <code>{a.suspect!.symbol}</code>}
            {a.suspect && <span className="faint mono">{a.suspect.path.split("/").at(-1)} · L{a.suspect.lines.join(", L")}</span>}
          </div>
          {s && (
            <details className="an-more">
              <summary>이유 · 변경 줄</summary>
              <p>{s.why}</p>
              <pre className="s-pre diff" title={s.verified}>{diffLines(s.patch)}</pre>
            </details>
          )}
        </>
      )}

      <h3 className="s-sub">로컬 vs SIL</h3>
      <table className="s-table boxed an-cmp">
        <thead><tr><th /><th>로컬</th><th>SIL</th></tr></thead>
        <tbody>
          {a.divergence && <tr><td>{SIGNAL_NAME[a.divergence.signal] ?? a.divergence.signal} <span className="faint">({sec(a.divergence.t)})</span></td><td className="mono">{a.divergence.local}</td><td className="mono">{a.divergence.sil}</td></tr>}
          <tr><td>제동 요청</td><td>{sec(local.brake_request_s)}</td><td>{sec(sil.brake_request_s)}</td></tr>
          {a.onset && <tr><td>감속 시작</td><td>{sec(a.onset.local)}</td><td>{sec(a.onset.sil)}</td></tr>}
          <tr><td>결과</td><td>{local.collision ? sec(local.contact_s) + " 충돌" : "최소 " + local.min_gap_m + " m"}</td><td>{sil.collision ? sec(sil.contact_s) + " 충돌 · " + sil.contact_speed_mps + " m/s" : "최소 " + sil.min_gap_m + " m"}</td></tr>
        </tbody>
      </table>

      <h3 className="s-sub">판단 근거</h3>
      <Reasoning a={a} rows={rows} />

      {a.alternatives.length > 0 && (
        <>
          <h3 className="s-sub">다른 후보</h3>
          <table className="s-table boxed">
            <thead><tr><th>변경</th><th>SIL</th></tr></thead>
            <tbody>{a.alternatives.map((x, i) => <tr key={i}><td className="mono">{x.name} → {x.to} <span className="faint">{x.path.split("/").at(-1)}</span></td><td><span className={"s-pill " + (x.passes ? "success" : "danger")}>{x.passes ? "PASS" : "FAIL"}</span> <span className="faint">{kpiText(x.sil)}</span></td></tr>)}</tbody>
          </table>
        </>
      )}

      <details className="an-more">
        <summary>설명 전문</summary>
        {a.narrative && <p>{a.narrative}</p>}
        <p>{a.cause.text}</p>
        <ul className="an-list">{a.timeline.map((l, i) => <li key={i}>{l}</li>)}</ul>
        <p className="faint">근거: {a.evidence_from} · {a.author}</p>
      </details>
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

function CodeTab({ view, account, onDone, now, applyAsk, onApplied, focus }: {
  view: CapsuleView; account: Account; onDone: () => void; now: boolean; applyAsk: number; onApplied: () => void;
  focus: { path: string; line: number; n: number } | null;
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

  // The agent asked to show a line: open that file in the current version.
  useEffect(() => {
    if (!focus) return;
    setVersion(null);
    setPath(focus.path);
  }, [focus]);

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

      {editable && <LocalPackage capsuleKey={view.capsule_key} flow={flow} version={a.version} withUpload by={account.name} />}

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
          {files ? <CodePane path={open} source={source} highlight={hl} changed={changedHere} editable={editable} onChange={(src) => setEdited({ ...edited, [open]: src })}
            jump={focus && focus.path === open ? { line: focus.line, n: focus.n } : undefined} /> : <p className="muted">불러오는 중…</p>}
          <div className="cx-legend faint"><i className="hl" /> AI 의심 <i className="ch" /> 수정됨</div>
          {editable && (
            <div className="cx-send">
              <button className="s-btn small" onClick={applySuggestion} disabled={!a.suggestion}>AI 제안 적용</button>
              <input id="why" className="s-input" value={why} onChange={(e) => setWhy(e.target.value)} placeholder="변경 이유 (개발팀 기록용, 테스트팀에는 안 보여요)" aria-label="변경 이유" />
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
  const local = x?.local_esmini ?? x?.local_python ?? null;  // esmini film, else the local Python world drawn from its trajectory
  return [
    { key: "local-" + v, title: "로컬 · " + (local?.simulator_kind === "python" ? "Python 월드 (궤적으로 그린 영상)" : "esmini") + " · " + v, entry: local, missing: noEsmini(vids, v) },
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
              {account.role === "dev" && <div className="muted">{ver.why}</div>}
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
    if (ext !== ".py" && ext !== ".ipynb" && ext !== ".zip") { setError(".py, .ipynb 또는 시나리오가 든 .zip만 올릴 수 있어요"); return; }
    setBusy("analyse");
    try {
      if (ext === ".zip") {  // a zip that carries its own scenario: the server makes it the next version and queues CARLA
        const bytes = new Uint8Array(await file.arrayBuffer());
        let bin = "";
        for (let i = 0; i < bytes.length; i += 0x8000) bin += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
        await call("/v1/capsules/" + view.capsule_key + "/uploads", { method: "POST", body: JSON.stringify({ by: account.name, filename: file.name, content: btoa(bin), encoding: "base64" }) });
        onDone();
        return;
      }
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
          <input type="file" accept=".py,.ipynb,.zip,text/x-python,application/x-ipynb+json,application/zip" data-testid="code-upload" hidden disabled={!!busy} onChange={(e) => { pickFile(e.target.files?.[0]); e.target.value = ""; }} />
        </label>
        <span className="faint">.py · .ipynb · .zip</span>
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

/* ───────────────────────── test team ───────────────────────── */

/** The test team's turn: run the new version, see how it compares with the failure it came from. */
function VerifyTab({ view, runs, vids, account, onRerun, busy, onDone }: {
  view: CapsuleView; runs: ReplayRun[]; vids: CaseVideos | null; account: Account; onRerun: () => void; busy: boolean; onDone: () => void;
}) {
  const s = view.stage;
  const flow = view.flow;
  const passed = s.state === "passed";
  const now = !passed && s.index === 4;
  const a = flow?.analyses.at(-1);
  const r = view.result;
  return (
    <>
      <StatusBanner view={view} vids={vids} />
      {!passed && s.index === 3 && (
        <div className="s-callout"><b>개발팀 수정 중</b> · {flow?.current ?? "v1"} 다음 버전이 오면 여기서 재실행해요</div>
      )}
      {flow && (now || flow.reruns.some((x) => x.id !== "v1-server")) && (
        <RerunTab view={view} runs={runs} vids={vids} account={account} onRerun={onRerun} busy={busy} onDone={onDone} now={now} />
      )}
      <div className="ov">
        <section className="s-card">
          <h2>처음 실패</h2>
          <KpiTable rows={[{ label: "v1 · 로컬", k: kpiOf(r.local) }, { label: "v1 · 클라우드 SIL", k: kpiOf(r.sil) }]} />
        </section>
        {a && (
          <section className="s-card">
            <h2>AI 분석</h2>
            <AnalysisSummary a={a} />
          </section>
        )}
      </div>
    </>
  );
}

/* ───────────────────────── capsule ───────────────────────── */

type CapsuleFile = { name: string; content_type: string; size: number };
type Realism = { name: string; line_of_sight: boolean; lidar_hz: number; position_noise_m: number; brake_dead_time_s: number; brake_jerk_mps3: number | null; friction_g: number | null };
type CapsuleManifest = {
  capsule_key: string; schema_version: string; seed: number; local_seed: number; backend: string; simulator: string;
  scenario: { key: string; title: string; parameter: string; parameter_value: number; event_s: number | null };
  vehicle: { length_m: number; width_m: number; ego_speed_mps: number; mass_kg: number | null };
  realism: Record<"local" | "sil", Realism>;
  code_versions: { stack: string; fidelity_revision: string; converter: string; telemetry: string };
  sources: Record<string, string>;
};

const REALISM_ROWS: [keyof Realism, string, (v: any) => string][] = [
  ["line_of_sight", "가려짐", (v) => (v ? "반영" : "없음")],
  ["lidar_hz", "라이다 주기", (v) => v + " Hz"],
  ["position_noise_m", "위치 노이즈", (v) => v + " m"],
  ["brake_dead_time_s", "브레이크 지연", (v) => v + " s"],
  ["brake_jerk_mps3", "브레이크 저크", (v) => (v == null ? "-" : v + " m/s³")],
  ["friction_g", "노면 마찰", (v) => (v == null ? "-" : v + " g")],
];

function size(n: number) {
  return n < 1024 ? n + " B" : n < 1024 * 1024 ? (n / 1024).toFixed(1) + " KB" : (n / 1024 / 1024).toFixed(1) + " MB";
}

/** The capsule as the test team handed it over: what it holds, and its files to take away. */
function CapsuleTab({ view, account }: { view: CapsuleView; account: Account }) {
  const [raw, setData] = useState<{ manifest: CapsuleManifest; files: CapsuleFile[] } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const base = "/v1/capsules/" + view.capsule_key + "/capsule";
  useEffect(() => { call<{ manifest: CapsuleManifest; files: CapsuleFile[] }>(base).then(setData).catch((e: Error) => setError(e.message)); }, [base]);
  // The dev team gets the files the test team left in the capsule when it was sent (캡슐 동봉).
  const left = new Set(account.role === "dev" ? view.dispatch?.exclude_files ?? [] : []);
  const data = raw && { ...raw, files: raw.files.filter((f) => !left.has(f.name)) };

  async function zipAll() {
    const text = data!.files.filter((f) => !f.name.endsWith(".parquet"));
    const parts = await Promise.all(text.map((f) => fetch(base + "/" + f.name).then((r) => r.text())));
    downloadZip(view.capsule_key + ".zip", Object.fromEntries(text.map((f, i) => [f.name, parts[i]])));
  }

  if (error) return <p className="s-error">{error}</p>;
  if (!data) return <p className="muted">불러오는 중…</p>;
  const m = data.manifest;
  return (
    <div className="ov">
      <div style={{ display: "grid", gap: 12, alignContent: "start" }}>
        <section className="s-card">
          <div className="chg-head">
            <h2 style={{ margin: 0 }}>파일</h2>
            <span className="faint mono">{m.capsule_key}</span>
            <span className="s-spacer" />
            <button className="s-btn small" data-testid="capsule-zip" onClick={zipAll}>⤓ 전체 받기 (.zip)</button>
          </div>
          <table className="s-table boxed" style={{ marginTop: 10 }}>
            <tbody>
              {data.files.map((f) => (
                <tr key={f.name}>
                  <td className="mono">{f.name}</td>
                  <td className="faint" style={{ width: 90, textAlign: "right" }}>{size(f.size)}</td>
                  <td style={{ width: 40 }}><a className="s-btn small" href={base + "/" + f.name} download title={f.name + " 받기"}>⤓</a></td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
        <section className="s-card">
          <h2>현실 조건</h2>
          <table className="s-table boxed">
            <thead><tr><th>조건</th><th>로컬</th><th>SIL</th></tr></thead>
            <tbody>
              {REALISM_ROWS.map(([k, label, fmt]) => {
                const differs = m.realism.local[k] !== m.realism.sil[k];
                return <tr key={k} className={differs ? "diff-row" : undefined}><td>{label}</td><td className="mono">{fmt(m.realism.local[k])}</td><td className="mono">{fmt(m.realism.sil[k])}</td></tr>;
              })}
            </tbody>
          </table>
        </section>
      </div>
      <div className="ov-side">
        <section className="s-card">
          <h2>장면</h2>
          <dl className="s-dl">
            <dt>시나리오</dt><dd>{m.scenario.title || m.scenario.key} <span className="faint mono">{m.scenario.key}</span></dd>
            <dt>파라미터</dt><dd className="mono">{m.scenario.parameter}={m.scenario.parameter_value}</dd>
            <dt>seed</dt><dd className="mono">SIL {m.seed} · 로컬 {m.local_seed}</dd>
            <dt>시뮬레이터</dt><dd>{shortSim(m.simulator)} <span className="faint">({m.backend})</span></dd>
          </dl>
        </section>
        <AdapterCard view={view} />
        <section className="s-card">
          <h2>차량</h2>
          <dl className="s-dl">
            <dt>크기</dt><dd className="mono">{m.vehicle.length_m} × {m.vehicle.width_m} m</dd>
            <dt>속도</dt><dd className="mono">{+m.vehicle.ego_speed_mps.toFixed(1)} m/s ({Math.round(m.vehicle.ego_speed_mps * 3.6)} km/h)</dd>
            {m.vehicle.mass_kg != null && <><dt>질량</dt><dd className="mono">{m.vehicle.mass_kg} kg</dd></>}
          </dl>
        </section>
        <section className="s-card">
          <h2>버전</h2>
          <dl className="s-dl">
            <dt>스택</dt><dd className="mono">{m.code_versions.stack}</dd>
            <dt>fidelity</dt><dd className="mono">{m.code_versions.fidelity_revision}</dd>
            <dt>변환기</dt><dd className="mono">{m.code_versions.converter}</dd>
            <dt>형식</dt><dd className="mono">{m.schema_version} · {m.code_versions.telemetry}</dd>
          </dl>
        </section>
      </div>
    </div>
  );
}


/* ───────────────────────── 캡슐 동봉 (test) · 받은 캡슐 (dev) ───────────────────────── */

/** Honest label for who wrote the analysis: a real LLM only when one is configured; otherwise rules + the mock provider. */
function AiBadge({ view }: { view: CapsuleView }) {
  if (!view.llm) return null;
  return view.llm.real
    ? <span className="s-pill accent" title="설명 문장만 LLM이 써요. 결론은 실험 결과에서 나와요">LLM · {view.llm.provider}</span>
    : <span className="s-pill neutral" title="Bedrock 연결 전이라 LLM 대신 mock 제공자를 써요. 결론은 규칙과 실험(시뮬레이션)에서 나와요" data-testid="ai-mock">규칙 기반 + mock LLM (Bedrock 연결 전)</span>;
}

const RUN_TARGET: Record<Dispatch["run"]["target"], string> = { carla: "CARLA (클라우드 SIL)", local: "로컬 (Python 월드)", both: "CARLA + 로컬 둘 다" };
const FIXED_FILES = new Set(["manifest.json", "result.json"]);

/** 캡슐 동봉: the test engineer checks and edits the capsule, then sends it to the dev team (전송). Nothing reaches the dev team before that. */
function BundleTab({ view, vids, account, onDone }: { view: CapsuleView; vids: CaseVideos | null; account: Account; onDone: () => void }) {
  const d = view.dispatch;
  const [files, setFiles] = useState<CapsuleFile[] | null>(null);
  const [form, setForm] = useState<Dispatch | null>(d ?? null);
  const [dirty, setDirty] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => { call<{ files: CapsuleFile[] }>("/v1/capsules/" + view.capsule_key + "/capsule").then((x) => setFiles(x.files)).catch(() => setFiles([])); }, [view.capsule_key]);
  useEffect(() => { if (!dirty && d) setForm(d); }, [d, dirty]);
  if (!d || !form) return <p className="muted">이 케이스는 캡슐 동봉 단계 없이 개발팀에 간 케이스예요.</p>;
  const editable = d.state === "draft" && account.role === "test";
  const set = (patch: Partial<Dispatch>) => { setForm({ ...form, ...patch }); setDirty(true); };
  const body = () => ({ by: account.name, notes: form.notes, severity: form.severity, exclude_files: form.exclude_files, evidence: form.evidence, run: form.run });

  async function save() {
    setBusy("save"); setError(null);
    try { await call("/v1/capsules/" + view.capsule_key + "/dispatch", { method: "PATCH", body: JSON.stringify(body()) }); setDirty(false); onDone(); }
    catch (e) { setError(e instanceof Error ? e.message : "저장하지 못했어요"); } finally { setBusy(null); }
  }
  async function send() {
    setBusy("send"); setError(null);
    try {
      await call("/v1/capsules/" + view.capsule_key + "/dispatch", { method: "PATCH", body: JSON.stringify(body()) });
      await call("/v1/capsules/" + view.capsule_key + "/dispatch/send", { method: "POST", body: JSON.stringify({ by: account.name }) });
      setDirty(false); onDone();
    } catch (e) { setError(e instanceof Error ? e.message : "전송하지 못했어요"); } finally { setBusy(null); }
  }
  const sil = view.result.sil, local = view.result.local;
  const slots = pairSlots(vids, "v1");

  return (
    <>
      {d.state === "sent"
        ? <div className="s-callout success" data-testid="bundle-sent"><b>개발팀에 전송했어요</b> · {d.sent_by} · {formatTime(d.sent_at)} · 이제 개발팀이 AI 분석과 함께 이 캡슐을 받아요</div>
        : <div className="s-callout accent" data-testid="bundle-draft"><b>캡슐 동봉 중 · 아직 개발팀에 가지 않았어요</b> · 아래 내용을 확인하고 고친 다음 "개발팀에 전송"을 누르세요</div>}
      <div className="ov">
        <div style={{ display: "grid", gap: 12, alignContent: "start" }}>
          <section className="s-card" data-testid="bundle-form">
            <h2>개발팀에 전할 내용</h2>
            <div className="bd-field">
              <span className="bd-label">심각도</span>
              <div className="bd-choices" role="radiogroup" aria-label="심각도">
                {(["high", "medium", "low"] as const).map((k) => (
                  <label key={k} className={"bd-chip" + (form.severity === k ? " on " + SEVERITY[k].tone : "")}>
                    <input type="radio" name="severity" checked={form.severity === k} disabled={!editable} onChange={() => set({ severity: k })} /> {SEVERITY[k].label}
                  </label>
                ))}
              </div>
            </div>
            <label className="bd-field">
              <span className="bd-label">메모 (개발팀에 보여요)</span>
              <textarea className="s-input bd-notes" rows={4} maxLength={2000} value={form.notes} disabled={!editable} data-testid="bundle-notes"
                placeholder="예: 곡선 진입 직후 차가 바깥 차로로 밀려요. CARLA에서만 재현돼요." onChange={(e) => set({ notes: e.target.value })} />
            </label>
            <div className="bd-field">
              <span className="bd-label">함께 보낼 증거</span>
              <div className="bd-checks">
                {(Object.keys(EVIDENCE_LABEL) as (keyof Dispatch["evidence"])[]).map((k) => (
                  <label key={k}><input type="checkbox" checked={form.evidence[k]} disabled={!editable} onChange={(e) => set({ evidence: { ...form.evidence, [k]: e.target.checked } })} /> {EVIDENCE_LABEL[k]}</label>
                ))}
              </div>
            </div>
            <div className="bd-field">
              <span className="bd-label">개발팀 캡슐 실행 설정</span>
              <div className="bd-row">
                <select className="s-input" value={form.run.target} disabled={!editable} aria-label="실행 대상" onChange={(e) => set({ run: { ...form.run, target: e.target.value as Dispatch["run"]["target"] } })}>
                  {(Object.keys(RUN_TARGET) as Dispatch["run"]["target"][]).map((k) => <option key={k} value={k}>{RUN_TARGET[k]}</option>)}
                </select>
                <label className="faint">CARLA 반복
                  <select className="s-input" value={form.run.repeats ?? ""} disabled={!editable} aria-label="CARLA 반복 횟수"
                    onChange={(e) => set({ run: { ...form.run, repeats: e.target.value ? Number(e.target.value) : null } })}>
                    <option value="">시나리오 기본값</option>
                    {[1, 2, 3, 4, 5, 6, 7, 8].map((n) => <option key={n} value={n}>{n}번</option>)}
                  </select>
                </label>
              </div>
            </div>
            {error && <p className="s-error">{error}</p>}
            {editable && (
              <div className="bd-actions">
                <button className="s-btn small" disabled={!!busy || !dirty} onClick={save} data-testid="bundle-save">{busy === "save" ? "저장 중…" : dirty ? "임시 저장" : "저장됨"}</button>
                <span className="s-spacer" />
                <button className="s-btn primary" disabled={!!busy} onClick={send} data-testid="bundle-send">{busy === "send" ? "보내는 중…" : "개발팀에 전송"}</button>
              </div>
            )}
          </section>
          <section className="s-card">
            <h2>캡슐 파일 <span className="faint" style={{ fontWeight: 400 }}>· 체크한 파일만 개발팀에 가요</span></h2>
            {!files ? <p className="muted">불러오는 중…</p> : (
              <table className="s-table boxed"><tbody>
                {files.map((f) => {
                  const fixed = FIXED_FILES.has(f.name);
                  const on = fixed || !form.exclude_files.includes(f.name);
                  return (
                    <tr key={f.name}>
                      <td style={{ width: 32 }}><input type="checkbox" aria-label={f.name + " 동봉"} checked={on} disabled={!editable || fixed}
                        onChange={(e) => set({ exclude_files: e.target.checked ? form.exclude_files.filter((x) => x !== f.name) : [...form.exclude_files, f.name] })} /></td>
                      <td className="mono">{f.name}{fixed && <span className="faint"> · 항상 포함</span>}</td>
                      <td className="faint" style={{ width: 90, textAlign: "right" }}>{size(f.size)}</td>
                    </tr>
                  );
                })}
              </tbody></table>
            )}
          </section>
        </div>
        <div className="ov-side">
          <section className="s-card">
            <h2>실패한 실행</h2>
            <KpiTable rows={[{ label: "로컬", sub: shortSim(local.simulator), k: kpiOf(local) }, { label: "클라우드 SIL", sub: shortSim(sil.simulator), k: kpiOf(sil) }]} compact />
          </section>
          {d.history.length > 0 && (
            <section className="s-card">
              <h2>수정 기록</h2>
              <ul className="bd-history">{[...d.history].reverse().map((h, i) => <li key={i}><span className="faint">{formatTime(h.at)}</span> {h.by} · {h.what}</li>)}</ul>
            </section>
          )}
        </div>
      </div>
      <SweepPanel capsuleKey={view.capsule_key} by={account.name} editable={editable} />
      {slots && (
        <section className="s-card">
          <h2>동봉될 영상 · 로컬 vs 클라우드</h2>
          <SimVideos slots={slots.filter((sl) => (sl.key.startsWith("local") ? form.evidence.local_video : form.evidence.cloud_video))}
            note="체크를 끄면 그 영상은 캡슐에 넣지 않아요. 영상은 실행할 때 자동으로 녹화·생성되어 S3에 저장된 것이에요." />
        </section>
      )}
    </>
  );
}

/** 받은 캡슐: what the test team sent, and running the capsule from the dev side (CARLA runner queue and/or the local Python world on the server). */
function ReceivedCapsule({ view, account }: { view: CapsuleView; account: Account }) {
  const d = view.dispatch!;
  const [jobs, setJobs] = useState<CarlaStatus["jobs"]>([]);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const runs = d.runs ?? [];
  const live = jobs.some((j) => j.state === "queued" || j.state === "running");
  useEffect(() => {
    const load = () => call<CarlaStatus>("/v1/carla/status?capsule_key=" + view.capsule_key).then((s) => setJobs(s.jobs)).catch(() => undefined);
    load();
    const timer = window.setInterval(load, live ? 3000 : 10000);
    return () => window.clearInterval(timer);
  }, [view.capsule_key, live, runs.length]);

  async function run(target: "carla" | "local" | "both") {
    setBusy(target); setError(null);
    try { await call("/v1/capsules/" + view.capsule_key + "/run", { method: "POST", body: JSON.stringify({ by: account.name, target }) }); }
    catch (e) { setError(e instanceof Error ? e.message : "실행하지 못했어요"); } finally { setBusy(null); }
  }
  const sev = SEVERITY[d.severity] ?? SEVERITY.medium;
  const enclosed = (Object.keys(EVIDENCE_LABEL) as (keyof Dispatch["evidence"])[]).filter((k) => d.evidence?.[k]);
  const jobOf = (r: CapsuleRun) => jobs.find((j) => j.id === r.job_id);
  const when = d.state === "sent" ? (d.sent_by ? d.sent_by + " · " + formatTime(d.sent_at) : "캡슐 동봉 이전에 온 케이스") : "";

  return (
    <section className="s-card" data-testid="received-capsule">
      <div className="chg-head">
        <h2 style={{ margin: 0 }}>테스트팀이 보낸 캡슐</h2>
        <span className={"s-pill " + sev.tone}>심각도 {sev.label}</span>
        <span className="s-spacer" />
        <span className="faint">{when}</span>
      </div>
      {d.notes ? <p className="rc-notes">{d.notes}</p> : <p className="faint">메모 없음</p>}
      <p className="faint" style={{ margin: "4px 0 10px" }}>
        동봉: {enclosed.length ? enclosed.map((k) => EVIDENCE_LABEL[k]).join(" · ") : "기본 파일만"}{d.exclude_files?.length ? " · 빠진 파일 " + d.exclude_files.length + "개" : ""}
      </p>
      <div className="rc-run">
        <b>캡슐 실행</b>
        <span className="faint">지금 버전 {view.flow?.current ?? "v1"} · 테스트팀 설정: {RUN_TARGET[d.run?.target ?? "carla"]}{d.run?.repeats ? " · CARLA " + d.run.repeats + "번" : ""}</span>
        <span className="s-spacer" />
        {(["carla", "local", "both"] as const).map((t) => (
          <button key={t} className={"s-btn small" + (t === (d.run?.target ?? "carla") ? " primary" : "")} disabled={!!busy || !view.flow} data-testid={"capsule-run-" + t} onClick={() => run(t)}>
            {busy === t ? "보내는 중…" : t === "carla" ? "CARLA에서 실행" : t === "local" ? "로컬에서 실행" : "둘 다 실행"}
          </button>
        ))}
      </div>
      {error && <p className="s-error">{error}</p>}
      {runs.length > 0 && (
        <table className="s-table boxed" style={{ marginTop: 10 }} data-testid="capsule-runs">
          <thead><tr><th>실행</th><th>버전</th><th>누가 · 언제</th><th>결과</th><th /></tr></thead>
          <tbody>
            {[...runs].reverse().map((r) => {
              const j = jobOf(r);
              const verdict = r.target === "carla" ? j?.result?.verdict : r.verdict;
              const state = r.target === "carla" ? (j ? j.state_label + (j.state === "running" ? " " + Math.round(j.progress * 100) + "%" : "") : "대기") : r.state === "failed" ? "실패" : "완료";
              return (
                <tr key={r.id}>
                  <td>{r.target === "carla" ? "CARLA (실행기)" : "로컬 · Python 월드"}</td>
                  <td className="mono">{r.version}</td>
                  <td className="faint">{r.by} · {formatTime(r.at)}</td>
                  <td>
                    {verdict ? <span className={"s-pill " + (verdict === "PASS" ? "success" : "danger")}>{verdict}{r.target === "local" && r.contact_s != null ? " · " + r.contact_s + "초" : r.target === "carla" && j?.result?.contact_s != null ? " · " + j.result.contact_s + "초" : ""}</span>
                      : <span className="faint">{state}</span>}
                    {r.error && <div className="s-error">{r.error}</div>}
                  </td>
                  <td style={{ textAlign: "right" }}>
                    {r.target === "carla" && r.job_id && <Link className="s-btn small" href={"/jobs/" + r.job_id}>결과 보기</Link>}
                    {r.target === "local" && r.video && <a className="s-btn small" href={r.video.url} target="_blank" rel="noreferrer" title={r.video.how}>영상</a>}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}
      <SweepPanel capsuleKey={view.capsule_key} by="" editable={false} />
      <p className="faint" style={{ margin: "8px 0 0" }}>캡슐 실행은 케이스 단계를 바꾸지 않아요. 고친 코드는 '코드' 탭에서 새 버전으로 보내 주세요.</p>
    </section>
  );
}
