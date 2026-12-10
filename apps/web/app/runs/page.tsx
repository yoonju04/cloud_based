"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { Shell } from "../../components/Shell";
import { call, caseName, formatTime, stage, type CapsuleSummary, type SimpheraRun } from "../../lib/handoff";

const pill = (verdict: string | null) =>
  verdict ? <span className={`s-pill ${verdict === "PASS" ? "success" : "danger"}`}>{verdict}</span> : <span className="faint">-</span>;

export default function RunsPage() {
  return (
    <Shell role="test" crumbs={<>Projects / NewEra-ADS / <b>Runs</b></>}>
      {() => <Runs />}
    </Shell>
  );
}

function Runs() {
  const router = useRouter();
  const [capsules, setCapsules] = useState<CapsuleSummary[] | null>(null);
  const [runs, setRuns] = useState<SimpheraRun[]>([]);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => {
    call<{ capsules: CapsuleSummary[] }>("/v1/capsules").then((d) => setCapsules(d.capsules)).catch((e: Error) => setError(e.message));
  }, []);

  useEffect(() => {
    load();
    call<{ runs: SimpheraRun[] }>("/v1/integrations/simphera/runs").then((d) => setRuns(d.runs)).catch(() => undefined);
    const timer = window.setInterval(load, 3000);
    return () => window.clearInterval(timer);
  }, [load]);

  async function pull(run: SimpheraRun) {
    setBusy(run.run_id);
    setError(null);
    try {
      await call(`/v1/integrations/simphera/runs/${run.run_id}`, { method: "POST" });
      load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "런을 받지 못했어요");
    } finally {
      setBusy(null);
    }
  }

  const requests = (capsules ?? []).filter((c) => c.sil_simulator === "waiting_for_result");
  const handed = (capsules ?? []).filter((c) => c.status === "diagnosed").length;
  const working = (capsules ?? []).filter((c) => c.status === "queued" || c.status === "running").length;

  return (
    <>
      <h1>Runs</h1>
      <p className="muted" style={{ margin: "4px 0 18px" }}>
        로컬과 SIL 결과가 다른 런은 캡슐로 묶여 조사 에이전트가 먼저 살펴보고 개발팀에 넘어가요.
      </p>

      <div className="s-kpis">
        <div className="s-kpi"><p>재실행 요청</p><b>{requests.length}</b></div>
        <div className="s-kpi"><p>개발팀에 넘긴 실패</p><b>{handed}</b></div>
        <div className="s-kpi"><p>에이전트 조사 중</p><b>{working}</b></div>
      </div>

      {requests.map((c) => (
        <div key={c.capsule_key} className="s-callout">
          <div style={{ display: "flex", justifyContent: "space-between", gap: 12, alignItems: "center" }}>
            <div>
              <div style={{ fontWeight: 500 }}>개발팀이 SIL 재실행을 요청했어요</div>
              <div className="muted mono">{caseName(c)}</div>
            </div>
            <Link className="s-btn primary" href={`/cases/${c.capsule_key}`}>요청 보고 결과 올리기</Link>
          </div>
        </div>
      ))}

      <div className="s-card flush">
        <div className="head">
          <h2>실패 캡슐</h2>
          <span className="faint">3초마다 새로고침</span>
        </div>
        <table className="s-table">
          <thead>
            <tr><th>시나리오</th><th>로컬</th><th>SIL</th><th>SIL 시뮬레이터</th><th>상태</th><th>받은 시각</th></tr>
          </thead>
          <tbody>
            {capsules?.length === 0 && <tr><td colSpan={6} className="s-empty">아직 캡슐이 없어요. 아래에서 SIMPHERA 런을 받아 보세요.</td></tr>}
            {capsules?.map((c) => {
              const s = stage(c);
              return (
                <tr key={c.capsule_key} className="link" onClick={() => router.push(`/cases/${c.capsule_key}`)}>
                  <td><div>{c.title}</div><div className="faint mono">{caseName(c)}</div></td>
                  <td>{pill(c.verdicts.local)}</td>
                  <td>{pill(c.verdicts.sil)}</td>
                  <td className="faint">{c.simulators.sil ?? "-"}</td>
                  <td><span className={`s-pill ${s.tone}`}>{s.label}</span></td>
                  <td className="faint">{formatTime(c.created_at)}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>

      <div className="s-card flush">
        <div className="head">
          <div>
            <h2>SIMPHERA에서 끝난 SIL 런</h2>
            <div className="faint">데모에서는 자동으로 오는 대신 버튼으로 받아요. 받으면 개발자 시뮬레이터가 같은 장면의 로컬 런을 만들어 짝을 지어요.</div>
          </div>
        </div>
        {error && <p className="s-error" style={{ padding: "0 18px" }}>{error}</p>}
        <table className="s-table">
          <thead><tr><th>런</th><th>시뮬레이터</th><th>결과</th><th /></tr></thead>
          <tbody>
            {runs.length === 0 && <tr><td colSpan={4} className="s-empty">받을 런이 없어요</td></tr>}
            {runs.map((run) => (
              <tr key={run.run_id}>
                <td className="mono">{run.run_id}</td>
                <td className="faint">{run.simulator}</td>
                <td>{pill(run.verdict)}</td>
                <td style={{ textAlign: "right" }}>
                  <button className="s-btn small" data-testid={`pull-${run.run_id}`} disabled={busy !== null} onClick={() => pull(run)}>
                    {busy === run.run_id ? "받는 중…" : "캡슐로 받기"}
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}
