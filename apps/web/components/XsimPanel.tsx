"use client";

import { useState } from "react";
import { call } from "../lib/handoff";
import type { CarlaJob } from "./CarlaRunner";

/** Cross-simulator scenes (pipeline/handoff/xsim): fail type, repeat table and the local reproduction package of one CARLA job. */
export type XsimRun = {
  rep: number; verdict: "PASS" | "FAIL"; contact_s: number | null; fail_reason: string | null; min_gap_m: number | null; stop_gap_m: number | null;
  brake_request_s: number | null; stale_reads: number | null; reads: number; max_lag: number | null; gpu_pct: number | null; cpu_pct: number | null; wall_s: number | null;
};
export type XsimSummary = {
  key: string; kind: string; kind_text: string | null; fail_reason: string | null; max_lateral_accel_mps2: number | null; stale_reads: number | null;
  stop_gap_m: number | null; featured_rep: number | null;
  repeats: { n: number; fail: number; pass: number; fail_rate: number; disagreement_rate: number; label: string;
    spread: { max_ds_vs_run1_cm: number; max_dy_vs_run1_cm: number; min_gap_spread_cm: number | null; final_s_spread_cm: number | null } | null;
    settings: Record<string, string | number | boolean> | null; runs: XsimRun[] } | null;
};
export type XsimCapsule = {
  explain: string; derived_from: string; carla: Record<string, unknown>;
  vehicle?: { mass: number; c_front: number; c_rear: number; steer_gain: number; mu: number; source: string };
  fit?: { rms_before: number; rms_after: number };
  race?: { reads: number; stale_reads: number; gap0_m: number; longitudinal: { brake_dead_s: number; brake_tau_s: number; max_decel: number } };
  repeats?: { n: number; fail: number; disagreement_rate: number } | null;
};

const n = (v: number | null | undefined, unit = "") => (v == null ? "-" : v + unit);

export function XsimPanel({ job, onChange }: { job: CarlaJob; onChange?: () => void }) {
  const x = job.xsim;
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  if (!x) return null;
  const rp = x.repeats;
  const cap = job.xsim_capsule;
  async function makeCapsule() {
    setBusy(true);
    setError(null);
    try {
      await call("/v1/carla/jobs/" + job.id + "/xsim-capsule", { method: "POST" });
      onChange?.();
    } catch (e) {
      setError(e instanceof Error ? e.message : "패키지를 만들지 못했어요");
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="s-callout" data-testid="xsim-panel" style={{ marginTop: 10 }}>
      <div style={{ fontWeight: 600 }}>실패 유형: {x.kind_text ?? x.kind}</div>
      {x.fail_reason && <p className="muted" style={{ margin: "4px 0" }}>실패 이유: {x.fail_reason}</p>}
      {x.key === "curve_evasive" && x.max_lateral_accel_mps2 != null && <p className="faint" style={{ margin: "4px 0" }}>CARLA 최대 횡가속도 {x.max_lateral_accel_mps2} m/s²</p>}
      {rp && rp.n > 0 && x.key === "sensor_race" && (
        <div data-testid="xsim-repeats" style={{ marginTop: 8 }}>
          <div style={{ fontWeight: 600 }}>{rp.label}: {Math.round(rp.disagreement_rate * 1000) / 10}%</div>
          <p className="faint" style={{ margin: "2px 0 6px" }}>
            같은 코드·맵·출발 위치, 동기 모드 dt 0.05 s, 자동 주행 차와 난수 없음으로 {rp.n}번 돌린 결과: FAIL {rp.fail}번 · PASS {rp.pass}번
            {rp.spread ? " · 최소 간격 차이 " + n(rp.spread.min_gap_spread_cm, " cm") + " · 위치 차이 최대 " + n(rp.spread.max_ds_vs_run1_cm, " cm") : ""}.
            실행별 원인은 단정하지 않고, 컨트롤러가 읽은 센서 값이 몇 프레임 늦었는지와 PC 부하만 기록해요.
          </p>
          <table className="s-table">
            <thead><tr><th>#</th><th>판정</th><th>충돌</th><th>최소 간격</th><th>제동 요청</th><th>늦은 센서 읽기</th><th>GPU</th><th>CPU</th><th>실행</th></tr></thead>
            <tbody>
              {rp.runs.map((r) => (
                <tr key={r.rep}>
                  <td>{r.rep}{x.featured_rep === r.rep ? " ▶" : ""}</td>
                  <td><span className={"s-pill " + (r.verdict === "PASS" ? "success" : "danger")}>{r.verdict}</span></td>
                  <td>{n(r.contact_s, "초")}</td><td>{n(r.min_gap_m, " m")}</td><td>{n(r.brake_request_s, "초")}</td>
                  <td>{r.stale_reads ?? "-"} / {r.reads}{r.max_lag ? " (최대 " + r.max_lag + "프레임)" : ""}</td>
                  <td>{n(r.gpu_pct, "%")}</td><td>{n(r.cpu_pct, "%")}</td><td>{n(r.wall_s, "초")}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="faint" style={{ margin: "4px 0 0" }}>▶ 영상으로 보여 주는 실행</p>
        </div>
      )}
      {job.result?.verdict === "FAIL" && (
        <div style={{ marginTop: 10 }}>
          <div style={{ fontWeight: 600 }}>로컬 재현 패키지 (esmini)</div>
          {!cap ? (
            <>
              <p className="faint" style={{ margin: "2px 0 6px" }}>이 CARLA 실행에서 뽑은 조건(차량 동역학 또는 센서 도착 타이밍)을 넣어서, 개발팀 PC의 esmini에서도 같은 실패가 나는 zip을 만들어요.</p>
              <button className="s-btn primary small" disabled={busy} onClick={makeCapsule} data-testid="xsim-make-capsule">{busy ? "만드는 중…" : "로컬 재현 패키지 만들기"}</button>
            </>
          ) : (
            <>
              <p className="muted" style={{ margin: "2px 0 4px" }}>{cap.explain}</p>
              {cap.vehicle && cap.fit && (
                <p className="faint mono" style={{ margin: "0 0 4px" }}>
                  코너링 강성 앞 {Math.round(cap.vehicle.c_front)} / 뒤 {Math.round(cap.vehicle.c_rear)} N/rad · 조향 이득 {cap.vehicle.steer_gain.toFixed(3)} · 그립 {cap.vehicle.mu.toFixed(3)} · 맞춤 오차 {cap.fit.rms_before} → {cap.fit.rms_after}
                </p>
              )}
              {cap.race && (
                <p className="faint mono" style={{ margin: "0 0 4px" }}>
                  재생할 센서 타이밍: {cap.race.reads}번 읽기 중 {cap.race.stale_reads}번 늦은 값 (CARLA 기록 그대로, 무작위 아님) · 브레이크 지연 {cap.race.longitudinal.brake_dead_s} s · 시정수 {cap.race.longitudinal.brake_tau_s} s · 최대 감속 {cap.race.longitudinal.max_decel} m/s²
                </p>
              )}
              <a className="s-btn primary small" href={"/v1/carla/jobs/" + job.id + "/xsim-package"} download data-testid="xsim-package">⬇ 로컬 재현 패키지 받기 (개발팀에게 보내기)</a>
            </>
          )}
          {error && <p className="s-error">{error}</p>}
        </div>
      )}
    </div>
  );
}
