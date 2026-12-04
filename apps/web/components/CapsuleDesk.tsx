"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { api } from "../lib/api";

type Lane = { topic: string; label: string; unit: string; samples: { t: number; v: number }[] };
type Frame = { t: number; file: string };
type ModuleCard = { module: string; key: string; state_label: string; finding: string; emphasis: boolean };
type Artifact = { name: string; present: boolean; detail?: unknown; actors?: unknown };
type View = {
  capsule: { id: string; root_cause: string | null; current_revision: number };
  root_cause: string | null;
  hypotheses: { id: string; dedupe_key: string; state: string }[];
  handoff: null | { id: string; acceptance_status: string; document: Record<string, unknown> };
  document: {
    source: { sample: boolean; label: string };
    failure_context: { failure_time_s: number; observed_behavior: string; scenario_id: string };
    window: { t_start: number; t_end: number };
    suspicious_window: { t_start: number; t_end: number };
    summary_card: { failure_time_s: number; priority_module: string; reproduction: string; revision_label: string };
    failure_summary: string;
    trace: { lanes: Lane[]; marker: { t: number; label: string } };
    camera: { clip: string | null; frames: Frame[] };
    diagnosis: { modules: ModuleCard[]; next_hypothesis: string };
    catalog: { topic: string; label: string; purpose: string }[];
  };
};

const TABS = ["Overview", "Signal Trace", "Diagnosis", "Experiments", "Handoff"] as const;

export function CapsuleDesk({ id }: { id: string }) {
  const [view, setView] = useState<View | null>(null);
  const [tab, setTab] = useState<(typeof TABS)[number]>("Overview");
  const [error, setError] = useState<string | null>(null);
  const [cursor, setCursor] = useState<number | null>(null);
  const [topic, setTopic] = useState("lead_distance_m");

  const reload = useCallback(async () => {
    setView(await api<View>(`/api/v1/capsules/${id}`));
  }, [id]);

  useEffect(() => {
    reload().catch((err: Error) => setError(err.message));
  }, [reload]);

  const failure = view?.document.failure_context.failure_time_s ?? 0;
  const selected = cursor ?? failure;
  const frame = useMemo(() => nearestFrame(view?.document.camera.frames ?? [], selected), [view, selected]);

  async function act(path: string, body?: unknown) {
    setError(null);
    try {
      await api(path, { method: "POST", body: JSON.stringify(body ?? {}) });
      await reload();
    } catch (err) {
      setError(err instanceof Error ? err.message : "요청 실패");
    }
  }

  if (!view) return <p className="muted">{error || "불러오는 중…"}</p>;
  const doc = view.document;
  const card = view.handoff?.document as {
    supported_hypothesis?: { state_label: string; text: string };
    experiment_evidence?: string;
    remaining_tasks?: string[];
    artifacts?: Artifact[];
    confirmed_facts?: string[];
    to_team?: string;
  } | undefined;

  return (
    <article className="card">
      <div className="desk-head">
        <div>
          <h1>Investigation Capsule — {doc.failure_context.scenario_id}</h1>
          <p className="small">AEB Cut-in이 아니라 MPC→LQR 인계 실패. {doc.source.label}</p>
        </div>
        <span className="chip fail">FAIL</span>
      </div>
      <div className="tabs">
        {TABS.map((name) => (
          <button key={name} className={tab === name ? "on" : ""} onClick={() => setTab(name)}>{name}</button>
        ))}
      </div>
      {error && <p className="error">{error}</p>}
      {tab === "Overview" && (
        <section className="grid">
          {frame && <img className="scene" alt={`CARLA 전방 t=${frame.t}s`} src={media(frame.file)} />}
          <div className="grid stats">
            <Tile k="실패 시점" v={`${doc.summary_card.failure_time_s.toFixed(2)}s`} />
            <Tile k="우선 조사 모듈" v={doc.summary_card.priority_module} />
            <Tile k="원본 재현" v={doc.summary_card.reproduction} />
            <Tile k="Capsule Revision" v={doc.summary_card.revision_label} />
          </div>
          <div>
            <h2>Failure Summary</h2>
            <p>{doc.failure_summary}</p>
            <button className="btn primary" onClick={() => setTab("Signal Trace")}>관련 신호 보기</button>
          </div>
        </section>
      )}
      {tab === "Signal Trace" && (
        <section>
          <h2>자동 선별된 신호</h2>
          <p className="small">{doc.window.t_start}s .. {doc.window.t_end}s · 의심 구간 {doc.suspicious_window.t_start}–{doc.suspicious_window.t_end}s</p>
          {frame && <img className="scene" alt={`선택 시각 ${selected.toFixed(2)}s`} src={media(frame.file)} />}
          {doc.trace.lanes.map((lane) => (
            <LanePlot key={lane.topic} lane={lane} window={doc.window} suspicious={doc.suspicious_window} cursor={selected} marker={doc.trace.marker} />
          ))}
          <label className="small">조사 시점 {selected.toFixed(2)}s
            <input type="range" min={doc.window.t_start} max={doc.window.t_end} step={0.05} value={selected}
              onChange={(event) => setCursor(Number(event.target.value))} />
          </label>
          <h2>선택 시점의 데이터 / 값</h2>
          <table>
            <thead><tr><th>데이터</th><th>값</th></tr></thead>
            <tbody>
              {doc.trace.lanes.map((lane) => (
                <tr key={lane.topic}><td>{lane.label}</td><td className="mono">{formatValue(valueAt(lane.samples, selected), lane.unit)}</td></tr>
              ))}
            </tbody>
          </table>
          <div className="row" style={{ marginTop: 12 }}>
            <select value={topic} onChange={(event) => setTopic(event.target.value)}>
              {doc.catalog.map((item) => <option key={item.topic} value={item.topic}>{item.label} · {item.topic}</option>)}
            </select>
            <button className="btn" onClick={() => act(`/api/v1/capsules/${id}/a2a`, {
              topic, t_start: doc.window.t_start, t_end: doc.window.t_end, reason: "추가 신호", tenant_id: "demo",
            })}>A2A로 이 신호 요청</button>
          </div>
        </section>
      )}
      {tab === "Diagnosis" && (
        <section className="grid">
          <h2>Module Investigation</h2>
          {doc.diagnosis.modules.map((item) => (
            <article key={item.key} className={item.emphasis ? "finding hot" : "finding"}>
              <h3>{item.module} <span className="chip null">{item.state_label}</span></h3>
              <p>{item.finding}</p>
            </article>
          ))}
          <div>
            <h2>다음 검증 가설</h2>
            <p>{doc.diagnosis.next_hypothesis}</p>
            <button className="btn primary" onClick={() => setTab("Experiments")}>가설 검증 실험 확인</button>
          </div>
        </section>
      )}
      {tab === "Experiments" && (
        <section>
          <h2>가설 검증 실험</h2>
          <p>drift를 끈 같은 경로 재실행. 이 환경에는 CARLA가 없어서 여기서 돌리지 않는다. PC의 <span className="mono">run_capture.ps1</span>이 그 실험이다.</p>
          <p className="small">승인 없이 GPU 재실행을 시작하는 경로는 그대로 막혀 있다. 비교 수치가 생기기 전에는 판정을 넣지 않는다.</p>
        </section>
      )}
      {tab === "Handoff" && (
        <section className="grid">
          <h2>Handoff — Planning Team</h2>
          {!view.handoff && <button className="btn primary" onClick={() => act(`/api/v1/capsules/${id}/handoff`)}>카드 만들기</button>}
          {card && (
            <>
              <Block title="Confirmed Observations" items={card.confirmed_facts || []} />
              <div>
                <h2>Supported Hypothesis</h2>
                <p><span className="chip proposed">{card.supported_hypothesis?.state_label}</span> {card.supported_hypothesis?.text}</p>
              </div>
              <div>
                <h2>Experiment Evidence</h2>
                <p>{card.experiment_evidence}</p>
              </div>
              <Block title="Remaining Tasks" items={card.remaining_tasks || []} />
              <div>
                <h2>첨부</h2>
                <ul className="clean">
                  {(card.artifacts || []).map((item) => (
                    <li key={item.name}>{item.name} — {item.present ? "있음" : "이 샘플에는 없음"}{item.detail ? <div className="small">{JSON.stringify(item.detail)}</div> : null}</li>
                  ))}
                </ul>
              </div>
              <p><strong>root_cause </strong>{view.root_cause ?? "null"}</p>
              {view.handoff?.acceptance_status === "pending" && (
                <button className="btn" onClick={() => act(`/api/v1/handoffs/${view.handoff?.id}/accept`, { actor: "planning.engineer" })}>판단팀이 수락</button>
              )}
            </>
          )}
        </section>
      )}
    </article>
  );
}

function Tile({ k, v }: { k: string; v: string }) {
  return <article className="card stat"><div className="k">{k}</div><div className="v">{v}</div></article>;
}

function Block({ title, items }: { title: string; items: string[] }) {
  return <div><h2>{title}</h2><ul className="clean">{items.map((item) => <li key={item}>{item}</li>)}</ul></div>;
}

function LanePlot({ lane, window, suspicious, cursor, marker }: {
  lane: Lane; window: { t_start: number; t_end: number }; suspicious: { t_start: number; t_end: number };
  cursor: number; marker: { t: number; label: string };
}) {
  const width = 640;
  const height = 72;
  const x = (t: number) => ((t - window.t_start) / (window.t_end - window.t_start)) * width;
  const values = lane.samples.map((sample) => sample.v);
  const min = Math.min(...values, 0);
  const max = Math.max(...values, min + 1e-6);
  const y = (v: number) => height - 8 - ((v - min) / (max - min)) * (height - 16);
  const points = lane.samples.map((sample) => `${x(sample.t)},${y(sample.v)}`).join(" ");
  return (
    <div className="lane">
      <div className="small">{lane.label} ({lane.unit})</div>
      <svg viewBox={`0 0 ${width} ${height}`} role="img" aria-label={lane.label}>
        <rect x={x(suspicious.t_start)} y={0} width={Math.max(0, x(suspicious.t_end) - x(suspicious.t_start))} height={height} fill="rgba(226,59,59,0.18)" />
        <polyline fill="none" stroke="#d7dbe2" strokeWidth="2" points={points} />
        <line x1={x(cursor)} x2={x(cursor)} y1={0} y2={height} stroke="#4c8dff" strokeDasharray="3 3" />
        <line x1={x(marker.t)} x2={x(marker.t)} y1={0} y2={height} stroke="#e23b3b" strokeDasharray="4 3" />
      </svg>
    </div>
  );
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
