"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { call } from "../lib/handoff";

export type SweepPoint = {
  value: number; job_id: string | null; state: "queued" | "running" | "done" | "failed"; state_label: string; progress: number; message: string;
  verdict: "PASS" | "FAIL" | null; passed: boolean | null; min_gap_m: number | null; contact_s: number | null; min_ttc_s: number | null; video: string | null;
};
export type Boundary = { from: number; to: number; from_passed: boolean; to_passed: boolean; unjudged_between: number };
export type Sweep = {
  id: string; parameter: string; label: string; start: number; end: number; steps: number; version: string; seed: number; mode: "carla"; by: string; at: string;
  points: SweepPoint[]; boundary: Boundary[]; finished: number; total: number; done: boolean; judged: number; failed: number;
};
type Params = { parameters: { name: string; label: string; value: number | null }[]; min_points: number; max_points: number; default_points: number; note: string };

/** 경계 탐색: one real CARLA run per value; the table and the plot show each point as its job finishes and mark where PASS flips to FAIL. */
export function useSweeps(key: string, poll: boolean) {
  const [sweeps, setSweeps] = useState<Sweep[] | null>(null);
  const live = (sweeps ?? []).some((s) => !s.done);
  const [tick, setTick] = useState(0);
  useEffect(() => {
    let alive = true;
    call<{ sweeps: Sweep[] }>("/v1/capsules/" + key + "/sweeps").then((x) => alive && setSweeps(x.sweeps)).catch(() => alive && setSweeps((s) => s ?? []));
    return () => { alive = false; };
  }, [key, tick]);
  useEffect(() => {
    if (!poll) return;
    const id = window.setInterval(() => setTick((t) => t + 1), live ? 3000 : 15000);
    return () => window.clearInterval(id);
  }, [poll, live]);
  return { sweeps, reload: () => setTick((t) => t + 1) };
}

export function SweepPanel({ capsuleKey, by, editable }: { capsuleKey: string; by: string; editable: boolean }) {
  const { sweeps, reload } = useSweeps(capsuleKey, true);
  const [params, setParams] = useState<Params | null>(null);
  const [name, setName] = useState("");
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const [steps, setSteps] = useState(5);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    if (!editable) return;
    call<Params>("/v1/capsules/" + capsuleKey + "/sweeps/parameters").then((p) => {
      setParams(p); setSteps(p.default_points);
      const one = p.parameters[0];
      if (one) { setName(one.name); if (one.value != null) { setStart(String(Math.round(one.value * 0.75 * 100) / 100)); setEnd(String(Math.round(one.value * 1.25 * 100) / 100)); } }
    }).catch(() => undefined);
  }, [capsuleKey, editable]);
  const running = (sweeps ?? []).some((s) => !s.done);
  const chosen = params?.parameters.find((p) => p.name === name);

  async function go() {
    setBusy(true); setError(null);
    try { await call("/v1/capsules/" + capsuleKey + "/sweeps", { method: "POST", body: JSON.stringify({ by, parameter: name, start: Number(start), end: Number(end), steps }) }); reload(); }
    catch (e) { setError(e instanceof Error ? e.message : "시작하지 못했어요"); } finally { setBusy(false); }
  }
  async function remove(id: string) {
    setError(null);
    try { await call("/v1/capsules/" + capsuleKey + "/sweeps/" + id + "?by=" + encodeURIComponent(by), { method: "DELETE" }); reload(); }
    catch (e) { setError(e instanceof Error ? e.message : "지우지 못했어요"); }
  }
  const hidden = !editable && sweeps !== null && sweeps.length === 0;
  function narrow(b: Boundary) { setStart(String(b.from)); setEnd(String(b.to)); }

  if (hidden) return null;
  return (
    <section className="s-card" data-testid="sweep-panel">
      <h2>통과/실패 경계 찾기 (CARLA)</h2>
      {editable ? (
        <>
          <p className="faint" style={{ margin: "0 0 8px" }}>
            값을 범위 안에서 나눠 {params?.min_points ?? 3}~{params?.max_points ?? 9}점으로 CARLA(클라우드 SIL)에 돌려요. 점마다 실제 CARLA 실행이 한 번씩 돌고(약 1~2분), 시작 전에 CARLA를 비워요.
            판정은 지금 쓰는 판정(충돌 여부) 그대로예요. 전송하면 결과가 캡슐과 함께 개발팀에 가요.
          </p>
          <div className="bd-row sw-form">
            <select className="s-input" value={name} onChange={(e) => setName(e.target.value)} aria-label="바꿀 값" disabled={running || busy}>
              {(params?.parameters ?? []).map((p) => <option key={p.name} value={p.name}>{p.label} ({p.name})</option>)}
            </select>
            <label>시작 <input className="s-input" type="number" step="any" value={start} onChange={(e) => setStart(e.target.value)} disabled={running || busy} aria-label="시작값" style={{ width: 90 }} /></label>
            <label>끝 <input className="s-input" type="number" step="any" value={end} onChange={(e) => setEnd(e.target.value)} disabled={running || busy} aria-label="끝값" style={{ width: 90 }} /></label>
            <label>점 개수 <input className="s-input" type="number" min={params?.min_points ?? 3} max={params?.max_points ?? 9} value={steps} onChange={(e) => setSteps(Number(e.target.value))} disabled={running || busy} aria-label="점 개수" style={{ width: 64 }} /></label>
            <button className="s-btn primary" onClick={go} disabled={running || busy || !name || !start || !end} data-testid="sweep-start">{busy ? "보내는 중…" : running ? "돌리는 중…" : "CARLA에서 경계 찾기"}</button>
          </div>
          {chosen?.value != null && <p className="faint" style={{ margin: "4px 0 0" }}>지금 케이스의 값은 {chosen.value}예요.</p>}
        </>
      ) : <p className="faint" style={{ margin: "0 0 8px" }}>테스트팀이 이 캡슐에 붙인 경계 탐색이에요. 점마다 실제 CARLA 실행 결과예요.</p>}
      {error && <p className="s-error">{error}</p>}
      {sweeps === null && <p className="muted">불러오는 중…</p>}
      {sweeps !== null && sweeps.length === 0 && <p className="faint" style={{ margin: "8px 0 0" }}>{editable ? "아직 돌린 경계 탐색이 없어요." : "붙은 경계 탐색이 없어요."}</p>}
      {(sweeps ?? []).map((s) => <SweepResult key={s.id} sweep={s} onDelete={editable ? () => remove(s.id) : undefined} onNarrow={editable && s.done ? narrow : undefined} />)}
    </section>
  );
}

function SweepResult({ sweep: s, onDelete, onNarrow }: { sweep: Sweep; onDelete?: () => void; onNarrow?: (b: Boundary) => void }) {
  const inBoundary = (v: number) => s.boundary.some((b) => v === b.from || v === b.to);
  return (
    <div className="sw-result" data-testid="sweep-result">
      <div className="chg-head">
        <b>{s.label}</b>
        <span className="faint">{s.start} ~ {s.end} · {s.total}점 · {s.version} · seed {s.seed} · {s.by}</span>
        <span className="s-spacer" />
        <span className={"s-pill " + (s.done ? "success" : "accent")}>{s.done ? "끝남" : s.finished + "/" + s.total + " 점 끝남"}</span>
        {onDelete && <button className="s-btn small" onClick={onDelete} data-testid="sweep-delete">{s.done ? "지우기" : "취소·지우기"}</button>}
      </div>
      {s.boundary.length > 0 ? s.boundary.map((b, i) => (
        <div key={i} className="s-callout warning" data-testid="sweep-boundary">
          <b>경계 구간: {b.from} ~ {b.to}</b> · {b.from}에서는 {b.from_passed ? "PASS" : "FAIL"}, {b.to}에서는 {b.to_passed ? "PASS" : "FAIL"}예요. 실제로 바뀌는 지점은 이 사이에 있어요(측정한 점은 아니에요).
          {b.unjudged_between > 0 && <> 이 사이에 결과가 없는 점이 {b.unjudged_between}개 있어요.</>}
          {onNarrow && <> <button className="s-btn small" onClick={() => onNarrow(b)}>이 구간으로 범위 좁히기</button></>}
        </div>
      )) : s.done && s.judged > 0 && <div className="s-callout" data-testid="sweep-no-boundary">
        이 범위에서는 판정이 바뀌지 않았어요 ({s.points.filter((p) => p.passed !== null).every((p) => p.passed) ? "모두 PASS" : "모두 FAIL"}). 범위를 넓혀 보세요.
      </div>}
      {s.failed > 0 && <p className="s-error" style={{ margin: "6px 0" }}>{s.failed}점은 실행하지 못했어요 (아래 표 참고). 없는 값은 지어내지 않고 비워 둬요.</p>}
      <SweepPlot sweep={s} />
      <table className="s-table boxed" style={{ marginTop: 8 }}>
        <thead><tr><th>{s.label}</th><th>상태</th><th>판정</th><th>최소 간격</th><th>충돌 시각</th><th>최소 TTC</th><th /></tr></thead>
        <tbody>
          {s.points.map((p) => (
            <tr key={p.value} className={inBoundary(p.value) ? "sw-edge" : ""} data-testid="sweep-row">
              <td className="mono">{p.value}</td>
              <td className="faint">{p.state === "done" ? "완료" : p.state === "failed" ? "실패 · " + p.message : p.state_label + (p.state === "running" ? " " + Math.round(p.progress * 100) + "%" : "")}</td>
              <td>{p.verdict ? <span className={"s-pill " + (p.passed ? "success" : "danger")}>{p.passed ? "PASS" : "FAIL"}</span> : <span className="faint">-</span>}</td>
              <td className="mono">{p.min_gap_m != null ? p.min_gap_m + " m" : "-"}</td>
              <td className="mono">{p.contact_s != null ? p.contact_s + "초" : "-"}</td>
              <td className="mono">{p.min_ttc_s != null ? p.min_ttc_s + "초" : "-"}</td>
              <td style={{ textAlign: "right" }}>{p.job_id && p.state === "done" && <Link className="s-btn small" href={"/jobs/" + p.job_id}>결과 보기</Link>}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** value on x, minimum gap on y; red = FAIL, green = PASS. Only points that really finished are drawn. */
function SweepPlot({ sweep: s }: { sweep: Sweep }) {
  const pts = s.points.filter((p) => p.min_gap_m != null);
  if (pts.length === 0) return null;
  const W = 520, H = 150, L = 46, R = 14, T = 12, B = 26;
  const lo = Math.min(s.start, ...s.points.map((p) => p.value)), hi = Math.max(s.end, ...s.points.map((p) => p.value));
  const ys = pts.map((p) => p.min_gap_m as number);
  const y0 = Math.min(0, ...ys), y1 = Math.max(0.5, ...ys);
  const x = (v: number) => L + ((v - lo) / (hi - lo || 1)) * (W - L - R);
  const y = (v: number) => T + (1 - (v - y0) / (y1 - y0 || 1)) * (H - T - B);
  return (
    <svg viewBox={"0 0 " + W + " " + H} className="sw-plot" role="img" aria-label="값에 따른 최소 간격과 판정">
      {s.boundary.map((b, i) => <rect key={i} x={x(b.from)} y={T} width={Math.max(2, x(b.to) - x(b.from))} height={H - T - B} fill="#fde68a" opacity={0.6} />)}
      <line x1={L} x2={W - R} y1={y(0)} y2={y(0)} stroke="#9ca3af" strokeDasharray="3 3" />
      <text x={L - 6} y={y(0) + 4} fontSize="10" textAnchor="end" fill="#6b7280">0 m</text>
      <text x={L - 6} y={y(y1) + 10} fontSize="10" textAnchor="end" fill="#6b7280">{Math.round(y1 * 10) / 10}</text>
      <text x={L - 6} y={y(y0) + 2} fontSize="10" textAnchor="end" fill="#6b7280">{Math.round(y0 * 10) / 10}</text>
      {s.points.map((p) => <text key={"t" + p.value} x={x(p.value)} y={H - 8} fontSize="10" textAnchor="middle" fill="#6b7280">{p.value}</text>)}
      <polyline fill="none" stroke="#cbd5e1" points={pts.map((p) => x(p.value) + "," + y(p.min_gap_m as number)).join(" ")} />
      {pts.map((p) => <circle key={p.value} cx={x(p.value)} cy={y(p.min_gap_m as number)} r={5} fill={p.passed ? "#16a34a" : "#dc2626"}><title>{p.value}: {p.passed ? "PASS" : "FAIL"} · 최소 간격 {p.min_gap_m} m</title></circle>)}
    </svg>
  );
}
