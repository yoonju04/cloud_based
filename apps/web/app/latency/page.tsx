"use client";

import { useEffect, useState } from "react";
import { api } from "../../lib/api";

type Metric = { key: string; label: string; n: number; p50: number | null; p95: number | null; p99: number | null; max: number | null; budget: number | null; within_budget: boolean | null };
type Report = {
  file: string; label: string; runs: number; measured: boolean; verdicts: Record<string, number>; budget_source: string;
  host?: { platform: string; cpus: number; node: string; processor?: string };
  setup?: { simulator: string; stress_processes: number; perception_load_ms: number; processes: string[] };
  metrics: Metric[];
};

const fmt = (v: number | null) => (v === null ? "—" : v < 10 ? v.toFixed(2) : v.toFixed(1));

export default function LatencyPage() {
  const [data, setData] = useState<{ metrics: { key: string; label: string }[]; reports: Report[] } | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api<{ metrics: { key: string; label: string }[]; reports: Report[] }>("/api/v1/latency").then(setData).catch((e: Error) => setError(e.message));
  }, []);

  return (
    <div className="inbox">
      <div className="toolbar">
        <h1>Latency</h1>
        <span className="count">{data ? `${data.reports.length} measurements` : "…"}</span>
        <span className="spacer" />
        <span className="small">같은 커밋·같은 시나리오, Perception과 Planning을 별도 프로세스로 실행해 실측</span>
      </div>
      {error && <p className="error">{error}</p>}
      {data && data.reports.length === 0 && (
        <p className="muted">측정 파일이 없다. <span className="mono">py -m evaluation.latency_bench --label laptop --runs 5</span></p>
      )}
      {data && data.reports.length > 0 && (
        <>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>지표</th>
                  {data.reports.map((r) => <th key={r.file}>{r.label}<br /><span style={{ textTransform: "none" }}>p50 / p99 / max (ms)</span></th>)}
                  <th>ECU 예산</th>
                </tr>
              </thead>
              <tbody>
                {data.metrics.map((m, i) => (
                  <tr key={m.key}>
                    <td>{m.label}</td>
                    {data.reports.map((r) => {
                      const row = r.metrics[i];
                      return (
                        <td key={r.file} className="num" style={row.within_budget === false ? { color: "var(--red)" } : undefined}>
                          {fmt(row.p50)} / {fmt(row.p99)} / {fmt(row.max)}
                        </td>
                      );
                    })}
                    <td className="num">{data.reports[0].metrics[i].budget ?? ""}</td>
                  </tr>
                ))}
                <tr>
                  <td>요구사항 판정</td>
                  {data.reports.map((r) => <td key={r.file} className="mono">{Object.entries(r.verdicts).map(([k, v]) => `${k} ${v}`).join(", ")} / {r.runs}회</td>)}
                  <td />
                </tr>
              </tbody>
            </table>
          </div>
          <div className="modules" style={{ marginTop: 12 }}>
            {data.reports.map((r) => (
              <article key={r.file} className="block">
                <div className="block-head"><strong>{r.label}</strong><span className={`chip ${r.measured ? "supported" : "wait"}`}>{r.measured ? "실측" : "생성값"}</span></div>
                <div className="block-body">
                  <dl className="kv">
                    <dt>node</dt><dd>{r.host?.node}</dd>
                    <dt>platform</dt><dd>{r.host?.platform}</dd>
                    <dt>cpus</dt><dd>{r.host?.cpus}</dd>
                    <dt>simulator</dt><dd>{r.setup?.simulator}</dd>
                    <dt>stress</dt><dd>{r.setup?.stress_processes} proc</dd>
                    <dt>perception load</dt><dd>{r.setup?.perception_load_ms} ms</dd>
                    <dt>file</dt><dd>var/latency/{r.file}</dd>
                  </dl>
                </div>
              </article>
            ))}
          </div>
          <p className="small" style={{ marginTop: 10 }}>
            예산 출처: {data.reports[0].budget_source}. 명령 전달 지연은 Control 루프 주기(10 ms)만큼 포함한다.
            클라우드 측정은 CARLA 노드에서 같은 명령으로 만든 파일을 var/latency/에 넣으면 같은 표에 열이 추가된다.
          </p>
        </>
      )}
    </div>
  );
}
