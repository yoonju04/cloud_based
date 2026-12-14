"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useState, type ReactNode } from "react";
import { api, ApiError } from "../lib/api";
import type { A2A, Experiment, Hypothesis } from "../lib/types";
import { TEAM, useSignedIn, type Role } from "../lib/account";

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
type AuditRow = { id: string; actor: string; action: string; at: string };
type View = {
  capsule: { id: string; owner: string; current_revision: number; requirement_id: string; scenario_id: string; flow_state: string; status?: string };
  root_cause: string | null;
  hypotheses: Hypothesis[];
  experiments: Experiment[];
  a2a: A2A[];
  handoff: null | { id: string; acceptance_status: string; document: HandoffCard };
  audit?: AuditRow[];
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
    manifest?: Record<string, unknown>;
    signals?: { t: number; topic: string; value: number | string }[];
    scenario?: { format: string; file: string; road: string };
    timing_table?: { t_ms: number; latest: string; consumed: string; age_ms: number | null; deadline_miss: boolean; target_accel: number }[];
    evidence_steps?: { tool: string; summary: string }[];
    capsule_files?: Record<string, unknown>;
    capsule_folder?: string;
    timing_budget?: {
      classification: string; route_to: string; reason: string; budget: { source: string };
      rows: { key: string; label: string; budget: number; observed: number; within: boolean; side: string }[];
    };
    llm_investigation?: {
      used: boolean; model: string | null; error?: string; summary?: string; classification?: string; route_to?: string;
      agrees_with_rule?: boolean; note?: string | null; seconds?: number; usage?: { prompt_tokens: number; completion_tokens: number };
      steps?: { tool: string; args?: Record<string, unknown>; summary: string }[];
      hypotheses?: { module: string; statement: string; confidence: string }[];
    } | null;
  };
};

const AEB_LANES: { topic: string; label: string; unit: string; cap?: number }[] = [
  { topic: "perception.lead_distance_m", label: "앞차 거리 (인지)", unit: "m" },
  { topic: "sim.required_decel_mps2", label: "요구 감속", unit: "m/s²" },
  { topic: "planning.target_decel_mps2", label: "판단 목표 감속", unit: "m/s²" },
  { topic: "vehicle.speed_mps", label: "자차 속도", unit: "m/s" },
  { topic: "requirement.ttc_s", label: "TTC", unit: "s", cap: 10 },
];

const STEPS = [
  { key: "capsule", title: "Overview", agent: "로그 관리" },
  { key: "reproduce", title: "재현", agent: "재현" },
  { key: "diagnose", title: "원인 분석", agent: "원인 분석" },
  { key: "experiment", title: "검증 실험", agent: "분석 ⇄ 재현" },
  { key: "handoff", title: "인계", agent: "근거 검증" },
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

  async function openViewer(planning: string) {
    setError(null);
    setNotice(null);
    try {
      const out = await api<{ pid: number; command: string }>(`/api/v1/capsules/${id}/esmini/view`, {
        method: "POST", body: JSON.stringify({ planning }),
      });
      setNotice(`esmini 창을 열었다 (pid ${out.pid}). 같은 명령: ${out.command}`);
      await reload();
    } catch (err) {
      setError(err instanceof Error ? err.message : "esmini를 열지 못했다");
    }
  }

  const doc = view?.document;
  const failure = doc?.failure_context.failure_time_s ?? 0;
  const trace = useMemo(() => doc?.trace ?? signalTrace(doc), [doc]);
  const selected = cursor ?? failure;
  const frame = useMemo(() => nearestFrame(doc?.camera?.frames ?? [], selected), [doc, selected]);

  if (!view || !doc) return <p className="muted" style={{ padding: 16 }}>{error || "불러오는 중…"}</p>;

  const isCarla = doc.source?.kind === "carla";
  const isEsmini = doc.source?.kind === "esmini";
  const isTiming = doc.source?.kind === "timing";
  const suspicious = doc.suspicious_window ?? (isCarla ? doc.window : { t_start: round(failure - 2.5), t_end: failure });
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
    reproduce: repro && repro.execution_status !== "blocked" ? "done" : isCarla ? "wait" : "todo",
    diagnose: modules.length ? "done" : "todo",
    experiment: compare.some((item) => item.verdict) ? "done" : isCarla ? "wait" : "todo",
    handoff: view.handoff ? "done" : "todo",
  };
  const card = view.handoff?.document;
  const toTeam = card?.to_team ?? "개발팀";
  const focusModule = doc.summary_card?.priority_module;
  const go = (key: StepKey) => { setStep(key); setNotice(null); setError(null); };

  return (
    <div className="desk">
      <header className="desk-head">
        <div className="crumbs"><Link href="/legacy">Inbox</Link> <span className="crumb-sep">/</span> {doc.failure_context.scenario_id}</div>
        <div className="title-row">
          <h1>{doc.failure_context.scenario_id}</h1>
          <span className="chip fail">FAIL</span>
          <span className="chip">rev {view.capsule.current_revision}</span>
          {doc.source?.simulator && <span className="chip">{doc.source.simulator}</span>}
          {doc.source?.sample && <span className="chip wait">sample</span>}
        </div>
        <div className="meta">
          <span>요구사항 <b>{doc.failure_context.requirement_id}</b></span>
          <span>t_fail <b>{failure.toFixed(2)}s</b></span>
          <span>경로 <b>{view.capsule.owner} → {toTeam}</b></span>
          {focusModule && <span>우선 모듈 <b>{focusModule}</b></span>}
          <span>상태 <b>{view.capsule.flow_state}</b></span>
        </div>
        <nav className="tabs" aria-label="조사 단계">
          {STEPS.map((item) => (
            <button key={item.key} className={`tab ${step === item.key ? "on" : ""}`} onClick={() => go(item.key)}
              title={`${item.agent} 에이전트 · ${STATUS_LABEL[status[item.key]]}`}>
              <span className={`dot ${status[item.key]}`} />
              {item.title}
              {status[item.key] === "wait" && <span className="who">대기</span>}
            </button>
          ))}
        </nav>
      </header>

      <div className="desk-body">
        <section className="main">
          {error && <p className="error">{error}</p>}
          {notice && <p className="notice">{notice}</p>}

          {step === "capsule" && (
            <div className="viewer">
              {doc.failure_summary && <p className="summary">{doc.failure_summary}</p>}
              {isEsmini && doc.scenario && (
                <article className="block">
                  <div className="block-head">
                    <h2>Scenario</h2>
                    <span className="row">
                      <span className="small mono">{doc.scenario.file} · {doc.scenario.road} · {doc.scenario.format}</span>
                      <button className="btn" onClick={() => openViewer("buggy")}>esmini 창으로 보기</button>
                    </span>
                  </div>
                  <div className="block-body small">{doc.source?.label}. 앞차가 {String(doc.manifest?.cut_in_distance_m ?? 12)} m 앞으로 끼어들어 {String(doc.manifest?.lead_decel_mps2 ?? 6)} m/s² 로 급제동한다. 자차는 테스트 대상 판단 함수가 제어한다.</div>
                </article>
              )}
              {isTiming && <TimingOverview doc={doc} onView={openViewer} />}
              {frame && (
                <div className="frame">
                  <img alt={`CARLA 전방 t=${frame.t}s`} src={media(frame.file)} />
                  <span className="stamp">front_rgb · t={frame.t.toFixed(2)}s</span>
                </div>
              )}
              {trace ? (
                <div>
                  <div className="section-head">
                    <h2>Signals</h2>
                    <span className="hint num">window {doc.window.t_start}–{doc.window.t_end}s · {trace.lanes.length} topics</span>
                  </div>
                  <div className="lanes">
                    {trace.lanes.map((lane) => (
                      <LanePlot key={lane.topic} lane={lane} window={doc.window} suspicious={suspicious} cursor={selected} marker={trace.marker} value={formatValue(valueAt(lane.samples, selected), lane.unit)} />
                    ))}
                    <div className="axis"><span /><span className="ticks">{ticks(doc.window).map((t) => <span key={t}>{t.toFixed(1)}</span>)}</span><span /></div>
                    <label className="scrub">
                      <span>cursor</span>
                      <input type="range" min={doc.window.t_start} max={doc.window.t_end} step={0.05} value={selected}
                        onChange={(event) => setCursor(Number(event.target.value))} />
                      <output>{selected.toFixed(2)}s</output>
                    </label>
                  </div>
                  <div className="legend">
                    <span><i style={{ background: "rgba(229,72,77,0.25)" }} />의심 구간</span>
                    <span><i style={{ borderTop: "2px dashed #e5484d", height: 0 }} />{trace.marker.label} t={trace.marker.t}s</span>
                    <span><i style={{ borderTop: "2px dashed #5b9cff", height: 0 }} />cursor</span>
                  </div>
                </div>
              ) : (
                <p className="small">{doc.failure_context.observed_behavior}</p>
              )}
            </div>
          )}

          {step === "reproduce" && (
            <>
              <SectionHead title="재현" hint="캡슐의 시드·맵·빌드로 같은 실패를 다시 일으킨다" />
              {isTiming ? (
                <TimingRepro run={repro} busy={busy} onRun={() => act(`/api/v1/capsules/${id}/reproduce`)} onView={openViewer} />
              ) : isCarla ? (
                <CarlaRepro run={repro} busy={busy} scenario={doc.failure_context.scenario_id} failure={failure}
                  onRun={() => act(`/api/v1/capsules/${id}/reproduce`)} />
              ) : repro ? (
                <div className="result ok">
                  <strong>{repro.result.summary ?? "재현됨"}</strong>
                  <div className="small">흔들림 {repro.result.variability ?? "-"} · {repro.result.implementation ?? ""}</div>
                  {isEsmini && (
                    <div className="row" style={{ marginTop: 8 }}>
                      <button className="btn" onClick={() => openViewer("buggy")}>esmini 창으로 보기</button>
                      <span className="small mono">py -m sim_stack.esmini_aeb --play</span>
                    </div>
                  )}
                </div>
              ) : (
                <Turn team="test"><button className="btn primary" disabled={busy} onClick={() => act(`/api/v1/capsules/${id}/reproduce`)}>재현 실행</button></Turn>
              )}
              <A2APanel view={view} failure={failure} busy={busy}
                onRequest={(body) => act(`/api/v1/capsules/${id}/a2a`, body)}
                onResolve={(requestId, approved) => act(`/api/v1/a2a/${requestId}/resolve`, { approved, actor: "sil.owner" })} />
            </>
          )}

          {step === "diagnose" && (
            <>
              <SectionHead title="원인 분석" hint="모듈별 입력·출력 확인. 최초 이상 신호는 근본 원인과 다를 수 있다" />
              {!modules.length && (
                <Turn team="test"><button className="btn primary" disabled={busy} onClick={() => act(`/api/v1/capsules/${id}/diagnose`)}>원인 분석 실행</button></Turn>
              )}
              <div className="modules">
                {modules.map((item) => (
                  <article key={item.key} className={`block ${item.emphasis ? "hot" : ""}`}>
                    <div className="block-head">
                      <strong>{item.module}</strong>
                      <span className={`chip ${item.state ?? ""}`}>{item.state_label}</span>
                    </div>
                    <div className="block-body module"><p>{item.finding}</p></div>
                  </article>
                ))}
              </div>
              {doc.diagnosis?.next_hypothesis && (
                <div className="result" style={{ marginTop: 12 }}>
                  <span className="small">다음 검증 가설</span>
                  <p>{doc.diagnosis.next_hypothesis}</p>
                </div>
              )}
            </>
          )}

          {step === "experiment" && (
            <>
              <SectionHead title="검증 실험" hint="한 번에 한 요소만 바꿔 같은 캡슐 기준으로 다시 돌린다" />
              <ol className="loop">
                <li>가설 → 실험 설계</li>
                <li>개발자 승인</li>
                <li>같은 조건으로 실행</li>
                <li>가설 상태 갱신</li>
              </ol>
              {compare.length === 0 && isCarla && (
                <article className="block">
                  <div className="block-head">
                    <strong>drift off · 같은 경로 재실행</strong>
                    <span className="chip wait">설계됨 · CARLA PC 대기</span>
                  </div>
                  <div className="block-body">
                    <p className="small" style={{ margin: 0 }}>{doc.diagnosis?.next_hypothesis}</p>
                    <p className="small" style={{ margin: "4px 0 0" }}>비교 수치가 생기기 전에는 판정을 넣지 않는다.</p>
                  </div>
                </article>
              )}
              {compare.length === 0 && !isCarla && <p className="muted">설계된 실험이 없다. 원인 분석을 먼저 실행한다.</p>}
              {compare.length > 0 && (
                <div className="table-wrap">
                  <table>
                    <thead><tr><th>실험</th><th>상태</th><th>메모</th><th /></tr></thead>
                    <tbody>
                      {compare.map((item) => (
                        <tr key={item.id}>
                          <td>{item.name}</td>
                          <td>
                            <span className={`chip ${item.verdict === "pass" ? "supported" : item.verdict ? "rejected" : "testing"}`}>
                              {item.verdict ? `판정 ${item.verdict}` : item.approval_status === "pending" ? "승인 대기" : item.execution_status}
                            </span>
                          </td>
                          <td className="wrap small">{item.result.note ?? ""}</td>
                          <td>
                            {item.approval_status === "pending" && (
                              <Turn team="dev"><button className="btn" disabled={busy} onClick={() => act(`/api/v1/experiments/${item.id}/approval`, { approved: true, actor: "dev.lead" })}>승인</button></Turn>
                            )}
                            {!item.verdict && item.approval_status !== "pending" && (
                              <Turn team="test"><button className="btn primary" disabled={busy} onClick={() => act(`/api/v1/experiments/${item.id}/run`)}>실행</button></Turn>
                            )}
                            {item.verdict && isTiming && typeof item.changeset?.experiment === "string" && (
                              <button className="btn" onClick={() => openViewer(item.changeset?.experiment === "consume-latest" ? "replay-latest" : "replay-guard")}>esmini로 보기</button>
                            )}
                            {item.verdict && isEsmini && item.name.includes("reference") && (
                              <button className="btn" onClick={() => openViewer("reference")}>esmini로 보기</button>
                            )}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </>
          )}

          {step === "handoff" && (
            <>
              <SectionHead title={`인계 → ${toTeam}`} hint={`${focusModule ? `${focusModule}부터 볼 것. ` : ""}원인 확정은 받은 개발자가 한다`} />
              {!view.handoff && (
                <Turn team="test"><button className="btn primary" disabled={busy} onClick={() => act(`/api/v1/capsules/${id}/handoff`)}>인계 카드 만들기</button></Turn>
              )}
              {card && (
                <article className="block">
                  <div className="block-head">
                    <strong>{toTeam}</strong>
                    <span className="row">
                      <span className={`chip ${view.handoff?.acceptance_status === "accepted" ? "supported" : "testing"}`}>
                        {view.handoff?.acceptance_status === "accepted" ? "수락됨" : "수락 대기"}
                      </span>
                      {view.handoff?.acceptance_status === "pending" && (
                        <Turn team="dev"><button className="btn primary" disabled={busy} onClick={() => act(`/api/v1/handoffs/${view.handoff?.id}/accept`, { actor: "planning.engineer" })}>수락</button></Turn>
                      )}
                    </span>
                  </div>
                  <div className="block-body">
                    {card.supported_hypothesis?.text && (
                      <div className="result"><span className="small">초기 원인 후보 · {card.supported_hypothesis.state_label}</span><p>{card.supported_hypothesis.text}</p></div>
                    )}
                    <Block title="확인된 사실" items={card.confirmed_facts} />
                    <Block title="불확실성" items={card.uncertainties} />
                    {card.experiment_evidence && <><h3>실험 근거</h3><p className="small" style={{ margin: 0 }}>{card.experiment_evidence}</p></>}
                    <Block title="남은 일" items={card.remaining_tasks ?? card.remaining_work} />
                    {card.artifacts && (
                      <>
                        <h3>첨부</h3>
                        <ul className="clean mono">
                          {card.artifacts.map((item) => <li key={item.name} className={item.present ? "" : "muted"}>{item.present ? "●" : "○"} {item.name}{item.present ? "" : " — 없음"}</li>)}
                        </ul>
                      </>
                    )}
                  </div>
                </article>
              )}
              <RootCause view={view} busy={busy} onConfirm={(hypothesisId) => act(`/api/v1/capsules/${id}/root-cause/confirm`, { hypothesis_id: hypothesisId, acknowledge: true, actor: "dev.planner" })} />
            </>
          )}
        </section>

        <Inspector view={view} doc={doc} />
      </div>
    </div>
  );
}

function Inspector({ view, doc }: { view: View; doc: View["document"] }) {
  const m = doc.manifest ?? {};
  const env = doc.environment ?? {};
  const run: [string, unknown][] = [
    ["run_id", m.run_id ?? m.baseline_run_id],
    ["simulator", m.simulator],
    ["scenario", m.scenario_file],
    ["planning", m.planning ? `${m.planning} (${m.build_hash})` : m.build_hash],
    ["ego_speed", m.ego_speed_kmh !== undefined ? `${m.ego_speed_kmh} km/h` : undefined],
    ["cut_in", m.cut_in_distance_m !== undefined ? `${m.cut_in_distance_m} m` : undefined],
    ["lead_decel", m.lead_decel_mps2 !== undefined ? `${m.lead_decel_mps2} m/s²` : undefined],
    ["town", m.town ?? env.town],
    ["seed", m.seed],
    ["controller", m.controller],
    ["planner", m.planner],
    ["fault", m.fault_mode],
    ["fault_start", m.fault_start_s !== undefined ? `${m.fault_start_s}s` : undefined],
    ["fault_mag", m.fault_magnitude],
    ["friction", m.tire_friction_scale ?? env.tire_friction_scale],
    ["weather_id", m.weather_id ?? env.weather_id],
    ["carla", m.carla],
  ];
  const audit = [...(view.audit ?? [])].reverse().slice(0, 8);
  return (
    <aside className="inspector">
      <h3>Run</h3>
      <dl className="kv">
        {run.filter(([, v]) => v !== undefined && v !== null && v !== "").map(([k, v]) => (
          <Fragment key={k} k={k} v={String(v)} />
        ))}
      </dl>
      <h3>Window</h3>
      <dl className="kv">
        <Fragment k="capsule" v={`${doc.window.t_start}–${doc.window.t_end}s`} />
        {doc.suspicious_window && <Fragment k="suspicious" v={`${doc.suspicious_window.t_start}–${doc.suspicious_window.t_end}s`} />}
        {doc.trace && <Fragment k="marker" v={`${doc.trace.marker.label} @ ${doc.trace.marker.t}s`} />}
        <Fragment k="frames" v={String(doc.camera?.frames.length ?? 0)} />
      </dl>
      <h3>Capsule</h3>
      <dl className="kv">
        <Fragment k="id" v={view.capsule.id.slice(0, 8)} />
        <Fragment k="owner" v={view.capsule.owner} />
        <Fragment k="flow" v={view.capsule.flow_state} />
        {doc.source?.sample && <Fragment k="source" v="sample run" />}
      </dl>
      {audit.length > 0 && (
        <>
          <h3>Activity</h3>
          <ul className="activity">
            {audit.map((row) => (
              <li key={row.id}><time>{clock(row.at)}</time><span><span className="mono">{row.action}</span> <span className="muted">{row.actor}</span></span></li>
            ))}
          </ul>
        </>
      )}
    </aside>
  );
}

function Fragment({ k, v }: { k: string; v: string }) {
  return <><dt>{k}</dt><dd>{v}</dd></>;
}

const CLASS_LABEL: Record<string, string> = { code_defect: "코드 결함", environment_problem: "환경 문제", undetermined: "미정" };

function TimingOverview({ doc, onView }: { doc: View["document"]; onView: (mode: string) => void }) {
  const files = Object.keys(doc.capsule_files ?? {});
  const budget = doc.timing_budget;
  const llm = doc.llm_investigation;
  return (
    <>
      {budget && (
        <article className={`block ${budget.classification === "code_defect" ? "hot" : ""}`}>
          <div className="block-head">
            <h2>타이밍 예산 판정 · 차량 ECU 기준</h2>
            <span className="row">
              <span className={`chip ${budget.classification === "environment_problem" ? "wait" : "rejected"}`}>{CLASS_LABEL[budget.classification] ?? budget.classification}</span>
              <span className="chip">→ {budget.route_to}</span>
            </span>
          </div>
          <div className="block-body">
            <p style={{ margin: "0 0 8px" }}>{budget.reason}</p>
            <div className="table-wrap">
              <table>
                <thead><tr><th>지표</th><th>쪽</th><th>관측 최대</th><th>ECU 예산</th><th /></tr></thead>
                <tbody>
                  {budget.rows.map((row) => (
                    <tr key={row.key}>
                      <td>{row.label}</td>
                      <td className="small">{row.side === "environment" ? "환경" : "소프트웨어"}</td>
                      <td className="num">{row.observed.toFixed(0)} ms</td>
                      <td className="num">{row.budget.toFixed(0)} ms</td>
                      <td><span className={`chip ${row.within ? "supported" : "rejected"}`}>{row.within ? "예산 안" : "초과"}</span></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <p className="small" style={{ margin: "6px 0 0" }}>예산 출처: {budget.budget.source}. 환경 쪽 지표가 예산 안인데 실패하면 코드가 견뎌야 할 지연이고, 환경 쪽이 예산을 넘으면 테스트 환경을 먼저 고친다.</p>
          </div>
        </article>
      )}
      {llm !== undefined && (
        <article className="block">
          <div className="block-head">
            <h2>조사 에이전트 (LLM)</h2>
            <span className="row">
              {llm?.used ? (
                <>
                  <span className="chip">{llm.model}</span>
                  <span className={`chip ${llm.agrees_with_rule ? "supported" : "wait"}`}>{llm.agrees_with_rule ? "규칙 판정과 일치" : "규칙 판정과 다름"}</span>
                  <span className="small num">{llm.seconds}s · {(llm.usage?.prompt_tokens ?? 0) + (llm.usage?.completion_tokens ?? 0)} tok</span>
                </>
              ) : <span className="chip wait">{llm ? "사용 안 함" : "키 없음"}</span>}
            </span>
          </div>
          <div className="block-body">
            {!llm && <p className="small" style={{ margin: 0 }}>OPENAI_API_KEY가 API 서버 환경에 없어 규칙 기반 증거 에이전트만 돌았다.</p>}
            {llm && !llm.used && <p className="small" style={{ margin: 0 }}>LLM 호출이 실패해 규칙 기반 결과를 썼다: {llm.error}</p>}
            {llm?.used && (
              <>
                <p style={{ margin: "0 0 8px" }}>{llm.summary}</p>
                {llm.note && <p className="notice">{llm.note}</p>}
                <h3>모델이 고른 도구 순서</h3>
                <ol className="clean">
                  {(llm.steps ?? []).map((step, i) => (
                    <li key={i}><span className="mono">{step.tool}</span>{step.args && Object.keys(step.args).length ? <span className="mono small"> {JSON.stringify(step.args)}</span> : null} — {step.summary}</li>
                  ))}
                </ol>
                <h3>가설 (확정 아님)</h3>
                <ul className="clean">
                  {(llm.hypotheses ?? []).map((h, i) => <li key={i}><span className="chip">{h.module}</span> <span className="chip">{h.confidence}</span> {h.statement}</li>)}
                </ul>
              </>
            )}
          </div>
        </article>
      )}
      <article className="block">
        <div className="block-head">
          <h2>Planning이 실제로 소비한 메시지</h2>
          <span className="small">텔레메트리 · 첫 이상 전후</span>
        </div>
        <div className="table-wrap" style={{ border: 0, borderRadius: 0 }}>
          <table>
            <thead><tr><th>Planning 실행 시각</th><th>최신 생성 메시지</th><th>실제 소비 메시지</th><th>데이터 나이</th><th>마감</th><th>목표 가속</th></tr></thead>
            <tbody>
              {(doc.timing_table ?? []).map((row) => {
                const stale = row.consumed && row.latest && row.consumed < row.latest;
                return (
                  <tr key={row.t_ms} style={stale ? { background: "rgba(229,72,77,0.08)" } : undefined}>
                    <td className="num">{row.t_ms.toLocaleString()} ms</td>
                    <td className="mono">{row.latest}</td>
                    <td className="mono" style={stale ? { color: "var(--red)" } : undefined}>{row.consumed}</td>
                    <td className="num">{row.age_ms === null ? "—" : `${Math.round(row.age_ms)} ms`}</td>
                    <td>{row.deadline_miss ? <span className="chip rejected">miss</span> : <span className="small">ok</span>}</td>
                    <td className="num">{row.target_accel.toFixed(2)}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </article>
      <article className="block">
        <div className="block-head">
          <h2>증거 에이전트</h2>
          <span className="row">
            <button className="btn" onClick={() => onView("cloud")}>클라우드 실행 보기</button>
            <button className="btn" onClick={() => onView("local")}>로컬 실행 보기</button>
          </span>
        </div>
        <div className="block-body">
          <ol className="clean">
            {(doc.evidence_steps ?? []).map((step, i) => <li key={i}><span className="mono">{step.tool}</span> — {step.summary}</li>)}
          </ol>
          {files.length > 0 && (
            <>
              <h3>캡슐 파일</h3>
              <p className="mono small" style={{ margin: 0 }}>{doc.capsule_folder}</p>
              <p className="mono small" style={{ margin: "2px 0 0" }}>{files.join(" · ")}</p>
            </>
          )}
        </div>
      </article>
    </>
  );
}

type TimingResult = Experiment["result"] & {
  reproduction_verdict?: string;
  llm?: {
    used: boolean; model: string | null; error?: string; verdict?: string; summary?: string; why_local_passed?: string;
    agrees_with_rule?: boolean; note?: string | null; seconds?: number; usage?: { prompt_tokens: number; completion_tokens: number };
    steps?: { tool: string; args?: Record<string, unknown>; summary: string }[];
  } | null;
  rows?: { run: string; where: string; verdict: string; failure_time_s: number | null; min_gap_m: number | null }[];
  steps?: { tool: string; summary: string }[];
};

function TimingRepro({ run, busy, onRun, onView }: { run?: Experiment; busy: boolean; onRun: () => void; onView: (mode: string) => void }) {
  const result = run?.result as TimingResult | undefined;
  return (
    <article className="block">
      <div className="block-head">
        <h2>재현 에이전트 · 캡슐 맥락으로 로컬 esmini에서</h2>
        <span className="row">
          {result?.reproduction_verdict && <span className={`chip ${result.reproduction_verdict === "reproduced" ? "supported" : "rejected"}`}>{result.variability}</span>}
          <Turn team="test"><button className={`btn ${run ? "" : "primary"}`} disabled={busy} onClick={onRun}>{busy ? "실행 중…" : run ? "다시 실행" : "재현 에이전트 실행"}</button></Turn>
        </span>
      </div>
      <div className="block-body">
        {!run && (
          <p className="small" style={{ margin: 0 }}>
            클라우드 전체 환경 없이 캡슐에 담긴 실행 맥락(메시지 도착 시각, 모듈 실행 시각, Planning이 실제로 소비한 메시지)만으로
            이 PC의 esmini에서 같은 커밋을 다시 돌린다. 맥락 없이 돌린 결과와 나란히 비교한다.
          </p>
        )}
        {result && <p style={{ margin: "0 0 10px" }}>{result.summary}</p>}
        {result?.rows && (
          <div className="table-wrap" style={{ marginBottom: 10 }}>
            <table>
              <thead><tr><th>실행</th><th>환경</th><th>판정</th><th>접촉 시각</th><th>최소 간격</th><th /></tr></thead>
              <tbody>
                {result.rows.map((row, i) => (
                  <tr key={row.run}>
                    <td>{row.run}</td>
                    <td className="small">{row.where}</td>
                    <td><span className={`chip ${row.verdict === "PASS" ? "supported" : "rejected"}`}>{row.verdict}</span></td>
                    <td className="num">{row.failure_time_s === null ? "—" : `${row.failure_time_s.toFixed(2)} s`}</td>
                    <td className="num">{row.min_gap_m === null ? "—" : `${row.min_gap_m.toFixed(2)} m`}</td>
                    <td><button className="btn" onClick={() => onView(["cloud", "local", "replay"][i])}>esmini로 보기</button></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {result?.steps && (
          <>
            <h3>규칙 기반 단계</h3>
            <ol className="clean">{result.steps.map((step, i) => <li key={i}><span className="mono">{step.tool}</span> — {step.summary}</li>)}</ol>
          </>
        )}
        {result && result.llm !== undefined && (
          <>
            <h3>LLM 재현 에이전트</h3>
            {!result.llm && <p className="small" style={{ margin: 0 }}>OPENAI_API_KEY가 API 서버 환경에 없어 규칙 기반만 돌았다.</p>}
            {result.llm && !result.llm.used && <p className="small" style={{ margin: 0 }}>LLM 호출 실패, 규칙 판정만 쓴다: {result.llm.error}</p>}
            {result.llm?.used && (
              <>
                <div className="row" style={{ marginBottom: 6 }}>
                  <span className="chip">{result.llm.model}</span>
                  <span className={`chip ${result.llm.agrees_with_rule ? "supported" : "wait"}`}>{result.llm.agrees_with_rule ? "규칙 판정과 일치" : "규칙 판정과 다름"}</span>
                  <span className="small num">{result.llm.seconds}s · {(result.llm.usage?.prompt_tokens ?? 0) + (result.llm.usage?.completion_tokens ?? 0)} tok</span>
                </div>
                <p style={{ margin: "0 0 6px" }}>{result.llm.summary}</p>
                <p className="small" style={{ margin: "0 0 6px" }}>로컬에서 안 난 이유: {result.llm.why_local_passed}</p>
                {result.llm.note && <p className="notice">{result.llm.note}</p>}
                <ol className="clean">
                  {(result.llm.steps ?? []).map((step, i) => (
                    <li key={i}><span className="mono">{step.tool}</span>{step.args && Object.keys(step.args).length ? <span className="mono small"> {JSON.stringify(step.args)}</span> : null} — {step.summary}</li>
                  ))}
                </ol>
              </>
            )}
          </>
        )}
      </div>
    </article>
  );
}

type ReproResult = Experiment["result"] & {
  reproduction_verdict?: string;
  steps?: { tool: string; summary: string }[];
  gaps?: string[];
  comparison?: {
    carla?: { switch_t: number | null; switch_reason: string | null; max_abs_lane_offset: number };
    esmini?: { switch_t: number | null; switch_reason: string | null; max_abs_lane_offset: number };
    switch_shift_s?: number | null;
    pre_fault_tracking_rms_gap_m?: number | null;
    tolerance_s?: number;
  };
};

const REPRO_CHIP: Record<string, string> = {
  reproduced: "supported", reproduced_shifted: "wait", not_reproduced: "rejected", blocked: "wait",
};

function CarlaRepro({ run, busy, scenario, failure, onRun }: {
  run?: Experiment; busy: boolean; scenario: string; failure: number; onRun: () => void;
}) {
  const result = run?.result as ReproResult | undefined;
  const c = result?.comparison;
  const fmt = (v?: number | null, unit = "s") => (v === null || v === undefined ? "—" : `${v.toFixed(2)} ${unit}`);
  return (
    <>
      <article className="block">
        <div className="block-head">
          <h2>재현 에이전트 · CARLA → 로컬 esmini</h2>
          <span className="row">
            {result?.reproduction_verdict && <span className={`chip ${REPRO_CHIP[result.reproduction_verdict] ?? ""}`}>{result.variability}</span>}
            <Turn team="test"><button className={`btn ${run ? "" : "primary"}`} disabled={busy} onClick={onRun}>{busy ? "실행 중…" : run ? "다시 실행" : "재현 에이전트 실행"}</button></Turn>
          </span>
        </div>
        <div className="block-body">
          {!run && (
            <p className="small" style={{ margin: 0 }}>
              CARLA에서 돈 MPC→LQR 스택을 같은 도로(map.xodr)·경로·시작 자세·fault로 이 PC의 esmini에서 닫힌 루프로 다시 돌린다.
              실패(인계) 시점을 CARLA 기록과 비교하고, 차이가 크면 원인을 좁히는 재실행을 스스로 더 한다.
            </p>
          )}
          {result && <p style={{ margin: "0 0 10px" }}>{result.summary}</p>}
          {c?.carla && c.esmini && (
            <div className="table-wrap" style={{ marginBottom: 10 }}>
              <table>
                <thead><tr><th /><th>CARLA (SIL)</th><th>esmini (로컬)</th></tr></thead>
                <tbody>
                  <tr><td>MPC→LQR 인계</td><td className="num">{fmt(c.carla.switch_t)}</td><td className="num">{fmt(c.esmini.switch_t)}</td></tr>
                  <tr><td>사유</td><td className="mono">{c.carla.switch_reason ?? "—"}</td><td className="mono">{c.esmini.switch_reason ?? "—"}</td></tr>
                  <tr><td>최대 횡오차</td><td className="num">{fmt(c.carla.max_abs_lane_offset, "m")}</td><td className="num">{fmt(c.esmini.max_abs_lane_offset, "m")}</td></tr>
                  <tr><td>시점 차이</td><td colSpan={2} className="num">{fmt(c.switch_shift_s)} (허용 ±{c.tolerance_s ?? 0.5}s) · fault 전 추종 오차 차이 RMS {fmt(c.pre_fault_tracking_rms_gap_m, "m")}</td></tr>
                </tbody>
              </table>
            </div>
          )}
          {result?.steps && (
            <>
              <h3>에이전트 단계</h3>
              <ol className="clean agent-steps">
                {result.steps.map((step, i) => (
                  <li key={i}><span className="mono">{step.tool}</span> — {step.summary}</li>
                ))}
              </ol>
            </>
          )}
          {result?.gaps && result.gaps.length > 0 && (
            <>
              <h3>CARLA와 다를 수 있는 이유</h3>
              <ul className="clean">{result.gaps.map((gap) => <li key={gap} className="small">{gap}</li>)}</ul>
            </>
          )}
          {result?.reproduction_verdict === "blocked" && (
            <>
              <h3>SIL 쪽에서 다시 녹화</h3>
              <pre className="mono cmd">powershell -ExecutionPolicy Bypass -File .\carla_capture\run_capture.ps1 -Out .\runs\{scenario}</pre>
              <p className="small" style={{ margin: "6px 0 0" }}>새 캡처는 map.xodr·poses.json을 남긴다. 받은 런은 <span className="mono">py -m carla_capture.esmini_closed_loop .\runs\{scenario} --play</span>로 창에서 볼 수 있다. 실패 시점 {failure.toFixed(2)}s.</p>
            </>
          )}
        </div>
      </article>
    </>
  );
}

function A2APanel({ view, failure, busy, onRequest, onResolve }: {
  view: View; failure: number; busy: boolean;
  onRequest: (body: Record<string, unknown>) => void;
  onResolve: (requestId: string, approved: boolean) => void;
}) {
  const presets = [
    { label: "앞 10초 구간", topic: "measured_speed_mps", t_start: round(failure - 10), t_end: round(failure + 2), reason: "이상이 더 앞에서 시작됐을 수 있음" },
    { label: "원본 카메라", topic: "raw.camera", t_start: round(failure - 2), t_end: round(failure + 1), reason: "원본 영상 확인" },
    { label: "lead_distance_m", topic: "lead_distance_m", t_start: round(failure - 5), t_end: round(failure + 2), reason: "앞차 거리" },
  ];
  return (
    <article className="block" style={{ marginTop: 14 }}>
      <div className="block-head">
        <h2>A2A 데이터 요청 → SIL</h2>
        <Turn team="dev"><span className="row">
          {presets.map((item) => (
            <button key={item.label} className="btn" disabled={busy} onClick={() => onRequest({ topic: item.topic, t_start: item.t_start, t_end: item.t_end, reason: item.reason, tenant_id: "demo" })}>+ {item.label}</button>
          ))}
        </span></Turn>
      </div>
      {view.a2a.length === 0 ? (
        <p className="small" style={{ padding: "8px 10px", margin: 0 }}>요청 없음. 정책 브로커가 허용·사람 승인·거절을 고른다.</p>
      ) : (
        <table>
          <thead><tr><th>topic</th><th>구간</th><th>사유</th><th>상태</th><th /></tr></thead>
          <tbody>
            {view.a2a.map((item) => (
              <tr key={item.id}>
                <td className="mono">{item.topic}</td>
                <td className="num">{item.t_start}–{item.t_end}s</td>
                <td className="wrap small">{item.reason}{item.resulting_revision ? ` → rev ${item.resulting_revision}` : ""}</td>
                <td><span className={`chip ${decisionClass(item)}`}>{decisionLabel(item)}</span></td>
                <td>
                  {item.status === "pending" && (
                    <Turn team="test"><span className="row">
                      <button className="btn" disabled={busy} onClick={() => onResolve(item.id, true)}>SIL 승인</button>
                      <button className="btn danger" disabled={busy} onClick={() => onResolve(item.id, false)}>거절</button>
                    </span></Turn>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </article>
  );
}

function RootCause({ view, busy, onConfirm }: { view: View; busy: boolean; onConfirm: (hypothesisId: string) => void }) {
  const [ack, setAck] = useState(false);
  const supported = view.hypotheses.find((item) => item.state === "supported");
  return (
    <article className="block confirm">
      <div className="block-head"><strong>근본 원인 확정</strong><span className="small">개발자만</span></div>
      <div className="block-body">
        {view.root_cause ? (
          <p style={{ margin: 0 }}>확정됨: {view.root_cause}</p>
        ) : supported ? (
          <>
            <label className="small"><input type="checkbox" checked={ack} onChange={(event) => setAck(event.target.checked)} /> “{supported.statement}”을 근본 원인으로 확정한다</label>
            <Turn team="dev"><button className="btn danger" disabled={!ack || busy} onClick={() => onConfirm(supported.id)}>확정 기록</button></Turn>
          </>
        ) : (
          <p className="small" style={{ margin: 0 }}>지지된 가설이 없어 확정할 수 없다. 검증 실험이 끝나야 한다. 에이전트는 원인을 확정하지 않는다.</p>
        )}
      </div>
    </article>
  );
}

/** An action one team takes. The other team sees whose turn it is instead of the button. */
export function Turn({ team, children }: { team: Role; children: ReactNode }) {
  const me = useSignedIn();
  if (!me || me.role === team) return <>{children}</>;
  return <span className="v1-turn">{TEAM[team]} 차례</span>;
}

function SectionHead({ title, hint }: { title: string; hint: string }) {
  return <div className="section-head"><h2>{title}</h2><span className="hint">{hint}</span></div>;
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
  const height = 54;
  const x = (t: number) => ((t - window.t_start) / (window.t_end - window.t_start)) * width;
  const values = lane.samples.map((sample) => sample.v);
  const min = Math.min(...values, 0);
  const max = Math.max(...values, min + 1e-6);
  const y = (v: number) => height - 5 - ((v - min) / (max - min)) * (height - 10);
  const points = lane.samples.map((sample) => `${x(sample.t)},${y(sample.v)}`).join(" ");
  return (
    <div className="lane">
      <div className="name" title={lane.label}>{lane.label}<span className="topic">{lane.topic}</span></div>
      <svg viewBox={`0 0 ${width} ${height}`} preserveAspectRatio="none" role="img" aria-label={lane.label}>
        <rect x={x(suspicious.t_start)} y={0} width={Math.max(0, x(suspicious.t_end) - x(suspicious.t_start))} height={height} fill="rgba(229,72,77,0.14)" />
        <polyline fill="none" stroke="var(--blue)" strokeWidth="1.3" vectorEffect="non-scaling-stroke" points={points} />
        <line x1={x(marker.t)} x2={x(marker.t)} y1={0} y2={height} stroke="#e5484d" strokeDasharray="4 3" vectorEffect="non-scaling-stroke" />
        <line x1={x(cursor)} x2={x(cursor)} y1={0} y2={height} stroke="#5b9cff" vectorEffect="non-scaling-stroke" />
      </svg>
      <div className="value">{value}</div>
    </div>
  );
}

function signalTrace(doc?: View["document"]): { lanes: Lane[]; marker: { t: number; label: string } } | null {
  if (!doc?.signals?.length) return null;
  const { t_start, t_end } = doc.window;
  const lanes = AEB_LANES.map((spec) => ({
    topic: spec.topic, label: spec.label, unit: spec.unit,
    samples: doc.signals!
      .filter((row) => row.topic === spec.topic && typeof row.value === "number" && row.t >= t_start - 1e-6 && row.t <= t_end + 1e-6)
      .map((row) => ({ t: row.t, v: spec.cap ? Math.min(row.value as number, spec.cap) : (row.value as number) })),
  })).filter((lane) => lane.samples.length);
  return lanes.length ? { lanes, marker: { t: doc.failure_context.failure_time_s, label: "충돌" } } : null;
}

function ticks(window: { t_start: number; t_end: number }) {
  const n = 6;
  return Array.from({ length: n + 1 }, (_, i) => window.t_start + ((window.t_end - window.t_start) * i) / n);
}

function clock(value: string) {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value.slice(11, 19);
  return date.toLocaleTimeString("ko-KR", { hour: "2-digit", minute: "2-digit", hour12: false });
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
