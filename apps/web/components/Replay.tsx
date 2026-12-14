"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { shortSim, type ReplayRun, type ReplayTick } from "../lib/handoff";
import { SimVideos, type VideoSlot } from "./SimVideos";

const DT = 0.025;
const CAR_L = 4.5;
const CAR_W = 1.8;
const LANE = 3.5;
const VIEW = { back: 8, ahead: 42 }; // metres shown behind / ahead of the ego front
const COLORS = ["#2563eb", "#dc2626", "#7c3aed", "#059669"];
const NAMES: Record<string, string> = { Other: "끼어든 차", Lead: "앞차", Stopped: "정지 차" };

function tickAt(run: ReplayRun, t: number): { tick: ReplayTick; ended: boolean } {
  const i = Math.round(t / DT);
  const last = run.ticks.length - 1;
  return { tick: run.ticks[Math.max(0, Math.min(i, last))], ended: i > last };
}

function inPathGap(tick: ReplayTick): number | null {
  const gaps = Object.values(tick.cars).filter((c) => Math.abs(c.lateral) < 1.8).map((c) => c.gap);
  return gaps.length ? Math.min(...gaps) : null;
}

export type Mark = { t: number; label: string };

/** Local and cloud SIL (or before and after) on ONE timeline: a top-down replay per run plus signal plots. */
export function Replay({ runs, marks = [], title, videos, videoNote }: { runs: ReplayRun[]; marks?: Mark[]; title?: string; videos?: VideoSlot[]; videoNote?: string }) {
  const end = Math.max(...runs.map((r) => r.ticks.at(-1)?.t ?? 0), 1);
  const contact = runs.map((r) => r.kpi.contact_s).filter((x): x is number => x != null);
  const focus = contact.length ? Math.max(0, Math.min(...contact)) : runs[0]?.kpi.brake_request_s ?? 0;
  const [t, setT] = useState(focus);
  const [playing, setPlaying] = useState(false);
  const timer = useRef<number | null>(null);

  useEffect(() => {
    if (!playing) return;
    timer.current = window.setInterval(() => setT((x) => {
      const next = Math.round((x + DT * 2) * 1000) / 1000;
      if (next >= end) { setPlaying(false); return end; }
      return next;
    }), 50);
    return () => { if (timer.current) window.clearInterval(timer.current); };
  }, [playing, end]);

  const allMarks: Mark[] = useMemo(() => {
    const m: Mark[] = [...marks];
    runs.forEach((r) => {
      if (r.kpi.brake_request_s != null) m.push({ t: r.kpi.brake_request_s, label: "제동 요청 · " + r.label });
      if (r.kpi.contact_s != null) m.push({ t: r.kpi.contact_s, label: "충돌 · " + r.label });
    });
    return m.sort((a, b) => a.t - b.t);
  }, [runs, marks]);

  return (
    <div className="rp">
      {title && <div className="rp-title">{title}</div>}
      {videos && videos.length > 0 && (
        <>
          <div className="rp-title">실제 시뮬레이터 영상 <span className="faint" style={{ fontWeight: 400 }}>— 아래 재생 버튼·슬라이더와 같이 움직여요</span></div>
          <SimVideos slots={videos} t={t} playing={playing} note={videoNote} />
          <div className="rp-title" style={{ marginTop: 12 }}>위에서 본 리플레이 <span className="faint" style={{ fontWeight: 400 }}>— 기록된 틱 데이터로 그림</span></div>
        </>
      )}
      <div className="rp-panels" style={{ gridTemplateColumns: "repeat(" + Math.min(runs.length, 2) + ", minmax(0, 1fr))" }}>
        {runs.map((run, i) => <TopDown key={run.id} run={run} t={t} color={COLORS[i % COLORS.length]} />)}
      </div>
      <div className="rp-controls">
        <button className="s-btn small" onClick={() => { if (t >= end) setT(0); setPlaying(!playing); }}>{playing ? "일시정지" : "▶ 재생"}</button>
        <input type="range" min={0} max={end} step={DT} value={t} onChange={(e) => { setPlaying(false); setT(Number(e.target.value)); }} aria-label="공유 타임라인" />
        <span className="mono rp-time">{t.toFixed(2)}초</span>
      </div>
      <div className="rp-jumps">
        <span className="faint">바로 가기</span>
        {allMarks.map((m, i) => (
          <button key={i} className={"s-btn small" + (m.label.startsWith("충돌") ? " rp-hit" : "")} onClick={() => { setPlaying(false); setT(m.t); }}>
            {m.t.toFixed(2)}초 {m.label}
          </button>
        ))}
      </div>
      <div className="rp-charts">
        <Chart runs={runs} t={t} end={end} setT={setT} label="앞차와의 간격 (m) · 0 아래면 충돌" value={inPathGap} zero />
        <Chart runs={runs} t={t} end={end} setT={setT} label="자차 속도 (km/h)" value={(k) => k.ego_speed * 3.6} />
        <Chart runs={runs} t={t} end={end} setT={setT} label="가속 요청 (m/s²) · 음수가 제동" value={(k) => k.request} zero />
      </div>
      <div className="rp-legend">
        {runs.map((r, i) => <span key={r.id}><i style={{ background: COLORS[i % COLORS.length] }} />{r.label} · {shortSim(r.simulator)}</span>)}
        <span className="faint">점선 차: 센서에 아직 안 보임 · 빨간 자차: 제동 요청 중 · 점선 세로줄: 제동 요청 · 빨간 띠: 충돌</span>
      </div>
    </div>
  );
}

function TopDown({ run, t, color }: { run: ReplayRun; t: number; color: string }) {
  const { tick, ended } = tickAt(run, t);
  const W = 520, H = 150;
  const sx = W / (VIEW.back + VIEW.ahead);
  const sy = 14; // px per metre across the road
  const x = (m: number) => (m + VIEW.back) * sx;
  const y = (lat: number) => H / 2 + 18 - lat * sy; // left (positive lateral) is up
  const hit = run.kpi.contact_s != null && t >= run.kpi.contact_s - 1e-6;
  const braking = tick.request < -0.5;
  const gap = inPathGap(tick);
  const verdict = run.kpi.verdict;
  return (
    <div className={"rp-panel" + (hit ? " hit" : "")}>
      <div className="rp-head">
        <span style={{ borderLeft: "4px solid " + color, paddingLeft: 8, fontWeight: 600 }}>{run.label}</span>
        <span className={"s-pill " + (verdict === "PASS" ? "success" : "danger")}>{verdict === "PASS" ? "PASS" : "FAIL · 충돌"}</span>
        <span className="faint">{shortSim(run.simulator)}</span>
      </div>
      <svg viewBox={"0 0 " + W + " " + H} className="rp-svg" role="img" aria-label={run.label + " 위에서 본 장면"}>
        <rect x={0} y={y(LANE * 1.5)} width={W} height={LANE * 2 * sy} fill="#4b5563" />
        <line x1={0} x2={W} y1={y(LANE / 2)} y2={y(LANE / 2)} stroke="#f8fafc" strokeDasharray="10 8" strokeWidth={1.5} />
        <line x1={0} x2={W} y1={y(LANE * 1.5)} y2={y(LANE * 1.5)} stroke="#f8fafc" strokeWidth={1.5} />
        <line x1={0} x2={W} y1={y(-LANE / 2)} y2={y(-LANE / 2)} stroke="#f8fafc" strokeWidth={1.5} />
        {[0, 10, 20, 30, 40].map((m) => <text key={m} x={x(m)} y={H - 4} fontSize={9} fill="#8c8c8b" textAnchor="middle">{m} m</text>)}
        <rect x={x(-CAR_L)} y={y(CAR_W / 2)} width={CAR_L * sx} height={CAR_W * sy} rx={3} fill={braking ? "#dc2626" : "#e5e7eb"} stroke="#111827" />
        <text x={x(-CAR_L / 2)} y={y(0) + 4} fontSize={10} textAnchor="middle" fill={braking ? "#fff" : "#111827"}>자차</text>
        {Object.entries(tick.cars).map(([name, car]) => {
          const seen = tick.visible.includes(name);
          if (car.gap > VIEW.ahead) return null;
          return (
            <g key={name}>
              <rect x={x(car.gap)} y={y(car.lateral + CAR_W / 2)} width={CAR_L * sx} height={CAR_W * sy} rx={3}
                fill={seen ? "#fbbf24" : "none"} stroke={seen ? "#92400e" : "#fbbf24"} strokeDasharray={seen ? undefined : "4 3"} strokeWidth={1.5} />
              <text x={x(car.gap + CAR_L / 2)} y={y(car.lateral) + 4} fontSize={9.5} textAnchor="middle" fill={seen ? "#111827" : "#fbbf24"}>{NAMES[name] ?? name}</text>
            </g>
          );
        })}
        {hit && <text x={x(0) + 6} y={y(CAR_W / 2) - 6} fontSize={13} fill="#fecaca" fontWeight={700}>💥 충돌 {run.kpi.contact_s}초</text>}
      </svg>
      <div className="rp-stats mono">
        <span>{tick.t.toFixed(2)}초{ended ? " (실행 끝)" : ""}</span>
        <span>속도 {(tick.ego_speed * 3.6).toFixed(1)} km/h</span>
        <span>간격 {gap == null ? "-" : gap.toFixed(2) + " m"}</span>
        <span className={braking ? "rp-brake" : ""}>요청 {tick.request.toFixed(2)}</span>
      </div>
    </div>
  );
}

function Chart({ runs, t, end, setT, label, value, zero }: {
  runs: ReplayRun[]; t: number; end: number; setT: (t: number) => void; label: string; value: (k: ReplayTick) => number | null; zero?: boolean;
}) {
  const W = 1000, H = 90, P = 4;
  const series = runs.map((r) => r.ticks.map((k) => [k.t, value(k)] as const));
  const ys = series.flat().map(([, v]) => v).filter((v): v is number => v != null);
  let lo = Math.min(...ys, zero ? 0 : Infinity), hi = Math.max(...ys, zero ? 0 : -Infinity);
  if (!Number.isFinite(lo)) { lo = 0; hi = 1; }
  if (hi - lo < 1e-6) hi = lo + 1;
  const px = (tt: number) => P + (tt / end) * (W - 2 * P);
  const py = (v: number) => H - P - ((v - lo) / (hi - lo)) * (H - 2 * P);
  return (
    <div className="rp-chart">
      <div className="faint">{label}</div>
      <svg viewBox={"0 0 " + W + " " + H} preserveAspectRatio="none" className="rp-chart-svg"
        onClick={(e) => { const box = (e.currentTarget as SVGSVGElement).getBoundingClientRect(); setT(Math.max(0, Math.min(end, ((e.clientX - box.left) / box.width) * end))); }}>
        {zero && lo < 0 && hi > 0 && <line x1={0} x2={W} y1={py(0)} y2={py(0)} stroke="#d1d5db" />}
        {series.map((s, i) => {
          const d = s.filter(([, v]) => v != null).map(([tt, v], j) => (j ? "L" : "M") + px(tt).toFixed(1) + "," + py(v as number).toFixed(1)).join("");
          return <path key={i} d={d} fill="none" stroke={COLORS[i % COLORS.length]} strokeWidth={2} vectorEffect="non-scaling-stroke" />;
        })}
        {runs.map((r, i) => r.kpi.brake_request_s != null && (
          <line key={"b" + i} x1={px(r.kpi.brake_request_s)} x2={px(r.kpi.brake_request_s)} y1={0} y2={H} stroke={COLORS[i % COLORS.length]} strokeDasharray="4 4" vectorEffect="non-scaling-stroke" />
        ))}
        {runs.map((r, i) => r.kpi.contact_s != null && (
          <rect key={"c" + i} x={px(r.kpi.contact_s) - 3} y={0} width={6} height={H} fill="#dc2626" opacity={0.35} />
        ))}
        <line x1={px(t)} x2={px(t)} y1={0} y2={H} stroke="#111827" strokeWidth={1.5} vectorEffect="non-scaling-stroke" />
      </svg>
      <div className="rp-vals mono">
        {runs.map((r, i) => { const v = value(tickAt(r, t).tick); return <span key={r.id} style={{ color: COLORS[i % COLORS.length] }}>{r.label}: {v == null ? "-" : v.toFixed(2)}</span>; })}
      </div>
    </div>
  );
}
