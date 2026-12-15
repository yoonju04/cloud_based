"use client";

import { useState } from "react";
import { call } from "../lib/handoff";

/** Generic result block of a CARLA job (server: job.details / job.local_package). Renders whatever metrics and repeats the server sends. */
export type Metric = { label: string; value: string | number; unit: string };
export type ResultDetailsData = {
  fail_reason: string | null;
  metrics: Metric[];
  repeats: {
    label: string; n: number; fail: number; pass: number; disagreement_rate: number; featured: number | null; note?: string;
    columns: { key: string; label: string; unit: string }[]; rows: Record<string, string | number | null>[]; spread: Metric[];
  } | null;
  local_package?: { create: boolean; label: string } | null;
};
export type LocalPackageData = { lines: string[]; download: string };

const show = (v: string | number | null | undefined, unit = "") => (v == null || v === "" ? "-" : unit ? v + " " + unit : String(v));

export function ResultDetails({ jobId, details, pkg, failed, onChange }: { jobId: string; details: ResultDetailsData; pkg?: LocalPackageData | null; failed: boolean; onChange?: () => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const rp = details.repeats;
  async function create() {
    setBusy(true);
    setError(null);
    try {
      await call("/v1/carla/jobs/" + jobId + "/local-package", { method: "POST" });
      onChange?.();
    } catch (e) {
      setError(e instanceof Error ? e.message : "패키지를 만들지 못했어요");
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="s-callout" data-testid="result-details" style={{ marginTop: 10 }}>
      {details.fail_reason && <div style={{ fontWeight: 600 }}>실패 이유: {details.fail_reason}</div>}
      {details.metrics.length > 0 && (
        <ul className="cr-analysis" style={{ margin: "4px 0" }}>
          {details.metrics.map((m) => <li key={m.label}>{m.label}: <b>{show(m.value, m.unit)}</b></li>)}
        </ul>
      )}
      {rp && (
        <div data-testid="result-repeats" style={{ marginTop: 8 }}>
          <div style={{ fontWeight: 600 }}>{rp.label}: {Math.round(rp.disagreement_rate * 1000) / 10}% ({rp.n}번 중 FAIL {rp.fail} · PASS {rp.pass})</div>
          {rp.spread.length > 0 && <p className="faint" style={{ margin: "2px 0" }}>{rp.spread.map((m) => m.label + " " + show(m.value, m.unit)).join(" · ")}</p>}
          {rp.note && <p className="faint" style={{ margin: "2px 0 6px" }}>{rp.note}</p>}
          <table className="s-table">
            <thead><tr><th>#</th>{rp.columns.map((c) => <th key={c.key}>{c.label}</th>)}</tr></thead>
            <tbody>
              {rp.rows.map((row, i) => (
                <tr key={i}>
                  <td>{row.rep ?? i + 1}{rp.featured === row.rep ? " ▶" : ""}</td>
                  {rp.columns.map((c) => <td key={c.key}>{show(row[c.key], c.unit)}</td>)}
                </tr>
              ))}
            </tbody>
          </table>
          {rp.featured != null && <p className="faint" style={{ margin: "4px 0 0" }}>▶ 영상으로 보여 주는 실행</p>}
        </div>
      )}
      {failed && details.local_package?.create && (
        <div style={{ marginTop: 10 }}>
          <div style={{ fontWeight: 600 }}>{details.local_package.label}</div>
          {pkg ? (
            <>
              {pkg.lines.map((l, i) => <p key={i} className={i === 0 ? "muted" : "faint mono"} style={{ margin: "2px 0" }}>{l}</p>)}
              <a className="s-btn primary small" href={pkg.download} download data-testid="local-package-download">⬇ 로컬 재현 패키지 받기</a>
            </>
          ) : (
            <button className="s-btn primary small" disabled={busy} onClick={create} data-testid="local-package-create">{busy ? "만드는 중…" : "로컬 재현 패키지 만들기"}</button>
          )}
          {error && <p className="s-error">{error}</p>}
        </div>
      )}
    </div>
  );
}
