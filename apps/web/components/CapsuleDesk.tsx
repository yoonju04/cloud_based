"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";
import { api, ApiError } from "../lib/api";
import type { A2A, Experiment, Hypothesis } from "../lib/types";

type Lane = { topic: string; label: string; unit: string; samples: { t: number; v: number }[] };
type Frame = { t: number; file: string };
type ModuleCard = { module: string; key: string; state?: string; state_label: string; finding: string; emphasis: boolean };
type Artifact = { name: string; present: boolean; detail?: unknown };
type HandoffCard = {
  to_team?: string;
  confirmed_facts?: string[];
  uncertainties?: string[];
  remaining_work?: string[];
  remaining_tasks?: string[];
  supported_hypothesis?: { state?: string; state_label?: string; text?: string };
  experiment_evidence?: string;
  artifacts?: Artifact[];
};
type View = {
  capsule: { id: string; owner: string; current_revision: number; requirement_id: string; scenario_id: string; flow_state: string };
  root_cause: string | null;
  hypotheses: Hypothesis[];
  experiments: Experiment[];
  a2a: A2A[];
  handoff: null | { id: string; acceptance_status: string; document: HandoffCard };
  document: {
    source?: { kind?: string; simulator?: string; sample?: boolean; label?: string };
    failure_context: { failure_time_s: number; observed_behavior: string; scenario_id: string; requirement_id: string };
    window: { t_start: number; t_end: number };
    suspicious_window?: { t_start: number; t_end: number };
    summary_card?: { failure_time_s: number; priority_module: string; reproduction: string; revision_label: string };
    failure_summary?: string;
    trace?: { lanes: Lane[]; marker: { t: number; label: string } };
    camera?: { clip: string | null; frames: Frame[] };
    diagnosis?: { modules: ModuleCard[]; next_hypothesis: string };
    environment?: Record<string, unknown>;
  };
};

const STEPS = [
  { key: "capsule", title: "캡슐 수신", agent: "SIL 로그 관리 에이전트" },
  { key: "reproduce", title: "재현", agent: "재현 에이전트" },
  { key: "diagnose", title: "원인 분석", agent: "원인 분석 에이전트" },
  { key: "experiment", title: "검증 실험", agent: "원인 분석 ⇄ 재현" },
  { key: "handoff", title: "인계", agent: "근거 검증·인계" },
] as const;
type StepKey = (typeof STEPS)[number]["key"];
type Status = "done" | "todo" | "wait";
const STATUS_LABEL: Record<Status, string> = { done: "완료", todo: "할 일", wait: "CARLA PC 대기" };
const STATE_LABEL: Record<string, string> = {
  proposed: "검증 전", testing: "실험 중", supported: "지지", rejected: "기각", inconclusive: "미정",
};

export function CapsuleDesk({ id, initialStep = "capsule" }: { id: string; initialStep?: StepKey }) {
  const [view, setView] = useState<View | null>(null);
  const [step, setStep] = useState<StepKey>(initialStep);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [cursor, setCursor] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);

  const reload = useCallback(async () => {
    setView(await api<View>(`/api/v1/capsules/${id}`));
  }, [id]);

  useEffect(() => {
    reload().catch((err: Error) => setError(err.message));
  }, [reload]);

  async function act(path: string, body?: unknown) {
    setError(null);
    setNotice(null);
    setBusy(true);
    try {
      await api(path, { method: "POST", body: JSON.stringify(body ?? {}) });
      await reload();
      return true;
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) setNotice(err.message);
      else setError(err instanceof Error ? err.message : "요청 실패");
      return false;
    } finally {
      setBusy(false);
    }
  }

  const doc = view?.document;
  const failure = doc?.failure_context.failure_time_s ?? 0;
  const selected = cursor ?? failure;
  const frame = useMemo(() => nearestFrame(doc?.camera?.frames ?? [], selected), [doc, selected]);

  if (!view || !doc) return <p className="muted">{error || "불러오는 중…"}</p>;

  const isCarla = doc.source?.kind === "carla";
  const repro = view.experiments.find((item) => item.mode === "open_loop");
  const compare = view.experiments.filter((item) => item.mode !== "open_loop");
  const modules: ModuleCard[] = doc.diagnosis?.modules ?? view.hypotheses
    .filter((item) => item.dedupe_key.startsWith("cause:"))
    .map((item) => ({
      module: item.target_module, key: item.target_module, state: item.state,
      state_label: STATE_LABEL[item.state] ?? item.state, finding: item.statement, emphasis: item.state === "supported",
    }));
  const status: Record<StepKey, Status> = {
    capsule: "done",
    reproduce: repro ? "done" : isCarla ? "wait" : "todo",
    diagnose: modules.length ? "done" : "todo",
    experiment: compare.some((item) => item.verdict) ? "done" : isCarla ? "wait" : "todo",
    handoff: view.handoff ? "done" : "todo",
  };
  const index = STEPS.findIndex((item) => item.key === step);
  const next = STEPS[index + 1];
  const card = view.handoff?.document;
  const toTeam = card?.to_team ?? `${doc.summary_card?.priority_module ?? "담당"} Team`;

  return (
    <div className="desk">
      <header className="desk-head">
        <div>
          <div className="row">
            <span className="chip fail">FAIL</span>
            <span className="chip null">rev {view.capsule.current_revision}</span>
            {isCarla && <span className="chip plain">{doc.source?.simulator ?? "CARLA"}</span>}
          </div>
          <h1>{doc.failure_context.scenario_id}</h1>
          <p className="small">{doc.failure_context.requirement_id} · t={failure.toFixed(2)}s · {view.capsule.owner} → {toTeam}</p>
        </div>
        <Link className="btn" href="/">← 캡슐 목록</Link>
      </header>

      <div className="desk-body">
        <nav className="stepper" aria-label="조사 단계">
          {STEPS.map((item, i) => (
            <button key={item.key} className={`step ${status[item.key]} ${step === item.key ? "on" : ""}`} onClick={() => { setStep(item.key); setNotice(null); setError(null); }}>
              <span className="num">{status[item.key] === "done" ? "✓" : i + 1}</span>
              <span className="txt">
                <strong>{item.title}</strong>
                <span className="small">{item.agent}</span>
                <span className={`state ${status[item.key]}`}>{STATUS_LABEL[status[item.key]]}</span>
              </span>
            </button>
          ))}
          <p className="small loop-note">재현 ⇄ 원인 분석은 실험이 끝날 때까지 반복한다. 부족한 자료는 A2A로 SIL에 요청한다.</p>
        </nav>

        <section className="panel">
          {error && <p className="error">{error}</p>}
          {notice && <p className="notice">{notice}</p>}

          {step === "capsule" && (
            <>
              <PanelHead title="SIL에서 받은 Investigation Capsule" sub="로그 관리 에이전트가 관련 신호만 골라 시간을 맞추고 묶었다. 원본은 SIL에 보존된다." />
              <div className="grid stats">
                <Tile k="실패 시점" v={`${failure.toFixed(2)}s`} />
                <Tile k="우선 조사 모듈" v={doc.summary_card?.priority_module ?? "-"} />
                <Tile k="SIL 원본 기록" v={doc.summary_card?.reproduction ?? "-"} />
                <Tile k="Revision" v={String(view.capsule.current_revision).padStart(2, "0")} />
              </div>
              {doc.failure_summary && <p className="summary">{doc.failure_summary}</p>}
              {frame && <img className="scene" alt={`CARLA 전방 t=${frame.t}s`} src={media(frame.file)} />}
              {doc.trace ? (
                <>
                  <div className="split" style={{ marginTop: 16 }}>
                    <h2>관련 신호</h2>
                    <span className="small">구간 {doc.window.t_start}–{doc.window.t_end}s · 붉은 영역 = 의심 구간</span>
                  </div>
                  {doc.trace.lanes.map((lane) => (
                    <LanePlot key={lane.topic} lane={lane} window={doc.window} suspicious={doc.suspicious_window ?? doc.window} cursor={selected} marker={doc.trace!.marker} value={formatValue(valueAt(lane.samples, selected), lane.unit)} />
                  ))}
                  <label className="small scrub">조사 시점 {selected.toFixed(2)}s
                    <input type="range" min={doc.window.t_start} max={doc.window.t_end} step={0.05} value={selected}
                      onChange={(event) => setCursor(Number(event.target.value))} />
                  </label>
                </>
              ) : (
                <p className="small">{doc.failure_context.observed_behavior}</p>
              )}
            </>
          )}

          {step === "reproduce" && (
            <>
              <PanelHead title="재현 에이전트 — 같은 실패를 다시 일으킨다" sub="캡슐의 재현 조건(시드·맵·빌드)으로 같은 환경을 띄우고, 재현 여부와 흔들림을 확인한다." />
              {repro ? (
                <div className="result ok">
                  <strong>{repro.result.summary ?? "재현됨"}</strong>
                  <div className="small">흔들림 {repro.result.variability ?? "-"} · {repro.result.implementation ?? ""}</div>
                </div>
              ) : isCarla ? (
                <div className="result wait">
                  <strong>CARLA PC(GPU 팀원)에서 재현을 돌릴 차례</strong>
                  <p className="small">이 환경에는 CARLA가 없다. 같은 시드·경로로 다시 녹화하면 결과가 이 캡슐에 붙는다.</p>
                  <pre className="mono cmd">powershell -ExecutionPolicy Bypass -File .\carla_capture\run_capture.ps1 -Out .\runs\{doc.failure_context.scenario_id}</pre>
                </div>
              ) : (
                <button className="btn primary" disabled={busy} onClick={() => act(`/api/v1/capsules/${id}/reproduce`)}>재현 실행</button>
              )}
              <A2APanel view={view} failure={failure} busy={busy}
                onRequest={(body) => act(`/api/v1/capsules/${id}/a2a`, body)}
                onResolve={(requestId, approved) => act(`/api/v1/a2a/${requestId}/resolve`, { approved, actor: "sil.owner" })} />
            </>
          )}

          {step === "diagnose" && (
            <>
              <PanelHead title="원인 분석 에이전트 — 모듈별로 나눠 조사한다" sub="인지·판단·제어·환경 협력 에이전트가 각자 입력과 출력을 확인했다. 최초 이상 신호는 근본 원인과 다를 수 있다." />
              {!modules.length && (
                <button className="btn primary" disabled={busy} onClick={() => act(`/api/v1/capsules/${id}/diagnose`)}>원인 분석 실행</button>
              )}
              <div className="modules">
                {modules.map((item) => (
                  <article key={item.key} className={`module ${item.emphasis ? "hot" : ""}`}>
                    <div className="split">
                      <strong>{item.module}</strong>
                      <span className={`chip ${item.state ?? ""}`}>{item.state_label}</span>
                    </div>
                    <p className="small">{item.finding}</p>
                  </article>
                ))}
              </div>
              {doc.diagnosis?.next_hypothesis && (
                <div className="result">
                  <span className="small">다음에 검증할 가설</span>
                  <p>{doc.diagnosis.next_hypothesis}</p>
                </div>
              )}
            </>
          )}

          {step === "experiment" && (
            <>
              <PanelHead title="검증 실험 — 원인 분석이 설계하고 재현 에이전트가 실행한다" sub="한 번에 한 요소만 바꿔 같은 캡슐 기준으로 다시 돌린다. 개발자 승인 전에는 실행하지 않는다." />
              <ol className="loop">
                <li>원인 분석이 가설을 실험으로 설계</li>
                <li>개발자 승인</li>
                <li>재현 에이전트가 같은 조건으로 실행</li>
                <li>결과로 가설 상태 갱신 (지지·기각·미정)</li>
              </ol>
              {compare.length === 0 && isCarla && (
                <article className="exp">
                  <div className="split">
                    <strong>drift를 끈 같은 경로 재실행</strong>
                    <span className="chip testing">설계됨 · CARLA PC 대기</span>
                  </div>
                  <p className="small">{doc.diagnosis?.next_hypothesis}</p>
                  <p className="small">비교 수치가 생기기 전에는 판정을 넣지 않는다.</p>
                </article>
              )}
              {compare.length === 0 && !isCarla && <p className="muted">아직 설계된 실험이 없다. 원인 분석을 먼저 실행한다.</p>}
              {compare.map((item) => (
                <article key={item.id} className="exp">
                  <div className="split">
                    <strong>{item.name}</strong>
                    <span className={`chip ${item.verdict === "pass" ? "supported" : item.verdict ? "rejected" : "testing"}`}>
                      {item.verdict ? `판정 ${item.verdict}` : item.approval_status === "pending" ? "승인 대기" : item.execution_status}
                    </span>
                  </div>
                  {item.result.note && <p className="small">{item.result.note}</p>}
                  <div className="row">
                    {item.approval_status === "pending" && (
                      <button className="btn" disabled={busy} onClick={() => act(`/api/v1/experiments/${item.id}/approval`, { approved: true, actor: "dev.lead" })}>실행 승인</button>
                    )}
                    {!item.verdict && item.approval_status !== "pending" && (
                      <button className="btn primary" disabled={busy} onClick={() => act(`/api/v1/experiments/${item.id}/run`)}>재현 에이전트로 실행</button>
                    )}
                  </div>
                </article>
              ))}
            </>
          )}

          {step === "handoff" && (
            <>
              <PanelHead title={`인계 — ${toTeam}`} sub="확인된 사실, 불확실성, 남은 일을 넘긴다. 원인 확정은 받은 개발자가 한다." />
              {!view.handoff && (
                <button className="btn primary" disabled={busy} onClick={() => act(`/api/v1/capsules/${id}/handoff`)}>인계 카드 만들기</button>
              )}
              {card && (
                <div className="handoff">
                  <div className="split">
                    <h2>{toTeam}</h2>
                    <span className={`chip ${view.handoff?.acceptance_status === "accepted" ? "supported" : "testing"}`}>
                      {view.handoff?.acceptance_status === "accepted" ? "수락됨" : "수락 대기"}
                    </span>
                  </div>
                  {card.supported_hypothesis?.text && (
                    <div className="result"><span className="small">초기 원인 후보 · {card.supported_hypothesis.state_label}</span><p>{card.supported_hypothesis.text}</p></div>
                  )}
                  <Block title="확인된 사실" items={card.confirmed_facts} />
                  <Block title="불확실성" items={card.uncertainties} />
                  {card.experiment_evidence && <><h3>실험 근거</h3><p className="small">{card.experiment_evidence}</p></>}
                  <Block title="남은 일" items={card.remaining_tasks ?? card.remaining_work} />
                  {card.artifacts && (
                    <>
                      <h3>첨부</h3>
                      <ul className="clean">
                        {card.artifacts.map((item) => <li key={item.name}>{item.present ? "●" : "○"} {item.name}{item.present ? "" : " — 없음"}</li>)}
                      </ul>
                    </>
                  )}
                  {view.handoff?.acceptance_status === "pending" && (
                    <button className="btn primary" disabled={busy} onClick={() => act(`/api/v1/handoffs/${view.handoff?.id}/accept`, { actor: "planning.engineer" })}>받은 팀이 수락</button>
                  )}
                </div>
              )}
              <RootCause view={view} busy={busy} onConfirm={(hypothesisId) => act(`/api/v1/capsules/${id}/root-cause/confirm`, { hypothesis_id: hypothesisId, acknowledge: true, actor: "dev.planner" })} />
            </>
          )}

          {next && (
            <div className="next">
              <button className="btn" onClick={() => { setStep(next.key); setNotice(null); setError(null); }}>다음: {next.title} →</button>
            </div>
          )}
        </section>
      </div>
    </div>
  );
}

function A2APanel({ view, failure, busy, onRequest, onResolve }: {
  view: View; failure: number; busy: boolean;
  onRequest: (body: Record<string, unknown>) => void;
  onResolve: (requestId: string, approved: boolean) => void;
}) {
  const presets = [
    { label: "앞 10초 구간 더", topic: "measured_speed_mps", t_start: round(failure - 10), t_end: round(failure + 2), reason: "이상이 더 앞에서 시작됐을 수 있음" },
    { label: "원본 카메라", topic: "raw.camera", t_start: round(failure - 2), t_end: round(failure + 1), reason: "원본 영상 확인" },
    { label: "기록에 없는 신호", topic: "lead_distance_m", t_start: round(failure - 5), t_end: round(failure + 2), reason: "앞차 거리" },
  ];
  return (
    <div className="a2a">
      <div className="split">
        <h2>A2A — 부족한 자료를 SIL에 요청</h2>
        <span className="small">정책 브로커가 허용 · 사람 승인 · 거절을 고른다</span>
      </div>
      <div className="row">
        {presets.map((item) => (
          <button key={item.label} className="btn" disabled={busy} onClick={() => onRequest({ topic: item.topic, t_start: item.t_start, t_end: item.t_end, reason: item.reason, tenant_id: "demo" })}>{item.label}</button>
        ))}
      </div>
      {view.a2a.length === 0 ? (
        <p className="small">아직 요청이 없다.</p>
      ) : (
        <ul className="requests">
          {view.a2a.map((item) => (
            <li key={item.id}>
              <div className="split">
                <span><span className="mono">{item.topic}</span> <span className="small">{item.t_start}–{item.t_end}s · {item.reason}</span></span>
                <span className={`chip ${decisionClass(item)}`}>{decisionLabel(item)}</span>
              </div>
              {item.resulting_revision && <div className="small">→ revision {item.resulting_revision}로 캡슐에 연결</div>}
              {item.status === "pending" && (
                <div className="row">
                  <button className="btn" disabled={busy} onClick={() => onResolve(item.id, true)}>SIL 승인</button>
                  <button className="btn danger" disabled={busy} onClick={() => onResolve(item.id, false)}>거절</button>
                </div>
              )}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function RootCause({ view, busy, onConfirm }: { view: View; busy: boolean; onConfirm: (hypothesisId: string) => void }) {
  const [ack, setAck] = useState(false);
  const supported = view.hypotheses.find((item) => item.state === "supported");
  return (
    <div className="confirm">
      <h3>근본 원인 확정 (개발자)</h3>
      {view.root_cause ? (
        <p>확정됨: {view.root_cause}</p>
      ) : supported ? (
        <>
          <label className="small"><input type="checkbox" checked={ack} onChange={(event) => setAck(event.target.checked)} /> “{supported.statement}”을 근본 원인으로 확정한다</label>
          <button className="btn danger" disabled={!ack || busy} onClick={() => onConfirm(supported.id)}>확정 기록</button>
        </>
      ) : (
        <p className="small">지지된 가설이 없어 아직 확정할 수 없다. 검증 실험이 끝나야 한다. 에이전트는 원인을 확정하지 않는다.</p>
      )}
    </div>
  );
}

function PanelHead({ title, sub }: { title: string; sub: string }) {
  return <div className="panel-head"><h2>{title}</h2><p className="small">{sub}</p></div>;
}

function Tile({ k, v }: { k: string; v: string }) {
  return <article className="card stat"><div className="k">{k}</div><div className="v">{v}</div></article>;
}

function Block({ title, items }: { title: string; items?: string[] }) {
  if (!items || !items.length) return null;
  return <><h3>{title}</h3><ul className="clean">{items.map((item) => <li key={item}>{item}</li>)}</ul></>;
}

function LanePlot({ lane, window, suspicious, cursor, marker, value }: {
  lane: Lane; window: { t_start: number; t_end: number }; suspicious: { t_start: number; t_end: number };
  cursor: number; marker: { t: number; label: string }; value: string;
}) {
  const width = 640;
  const height = 64;
  const x = (t: number) => ((t - window.t_start) / (window.t_end - window.t_start)) * width;
  const values = lane.samples.map((sample) => sample.v);
  const min = Math.min(...values, 0);
  const max = Math.max(...values, min + 1e-6);
  const y = (v: number) => height - 6 - ((v - min) / (max - min)) * (height - 12);
  const points = lane.samples.map((sample) => `${x(sample.t)},${y(sample.v)}`).join(" ");
  return (
    <div className="lane">
      <div className="split small"><span>{lane.label} ({lane.unit})</span><span className="mono">{value}</span></div>
      <svg viewBox={`0 0 ${width} ${height}`} preserveAspectRatio="none" role="img" aria-label={lane.label}>
        <rect x={x(suspicious.t_start)} y={0} width={Math.max(0, x(suspicious.t_end) - x(suspicious.t_start))} height={height} fill="rgba(226,59,59,0.16)" />
        <polyline fill="none" stroke="#d7dbe2" strokeWidth="1.6" points={points} />
        <line x1={x(cursor)} x2={x(cursor)} y1={0} y2={height} stroke="#4c8dff" strokeDasharray="3 3" />
        <line x1={x(marker.t)} x2={x(marker.t)} y1={0} y2={height} stroke="#e23b3b" strokeDasharray="4 3" />
      </svg>
    </div>
  );
}

function decisionLabel(item: A2A) {
  if (item.status === "fulfilled") return "전달됨";
  if (item.status === "pending") return "SIL 승인 대기";
  if (item.status === "denied" || item.decision === "deny") return "거절";
  if (item.status === "unavailable" || item.decision === "unrecorded") return "기록 없음";
  return item.status;
}

function decisionClass(item: A2A) {
  if (item.status === "fulfilled") return "supported";
  if (item.status === "pending") return "testing";
  return "rejected";
}

function round(value: number) {
  return Number(value.toFixed(1));
}

function valueAt(samples: { t: number; v: number }[], t: number) {
  if (!samples.length) return null;
  return samples.reduce((best, sample) => Math.abs(sample.t - t) < Math.abs(best.t - t) ? sample : best).v;
}

function formatValue(value: number | null, unit: string) {
  if (value === null) return "기록 없음";
  return `${value.toFixed(3)} ${unit}`;
}

function nearestFrame(frames: Frame[], t: number) {
  if (!frames.length) return null;
  return frames.reduce((best, frame) => Math.abs(frame.t - t) < Math.abs(best.t - t) ? frame : best);
}

function media(file: string) {
  return `/api/v1/demo/carla-media/${file}`;
}
