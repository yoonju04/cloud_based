"use client";

import { useCallback, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { Shell } from "../../components/Shell";
import { CarlaRunnerPanel } from "../../components/CarlaRunner";
import { SCENARIO_TITLE, call, caseName, formatTime, kpiText, shortSim, turnLabel, type CapsuleSummary, type SimpheraRun } from "../../lib/handoff";

export default function RunsPage() {
  return (
    <Shell role="test" crumbs={<>Projects / NewEra-ADS / <b>테스트팀 작업함</b></>}>
      {(account) => <Runs by={account.name} />}
    </Shell>
  );
}

function Runs({ by }: { by: string }) {
  const router = useRouter();
  const [capsules, setCapsules] = useState<CapsuleSummary[] | null>(null);
  const [runs, setRuns] = useState<SimpheraRun[]>([]);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => {
    call<{ capsules: CapsuleSummary[] }>("/v1/capsules").then((d) => setCapsules(d.capsules)).catch((e: Error) => setError(e.message));
    call<{ runs: SimpheraRun[] }>("/v1/integrations/simphera/runs").then((d) => setRuns(d.runs)).catch(() => undefined);
  }, []);

  useEffect(() => {
    load();
    const timer = window.setInterval(load, 3000);
    return () => window.clearInterval(timer);
  }, [load]);

  async function send(run: SimpheraRun) {
    setBusy(run.run_id);
    setError(null);
    try {
      const r = await call<{ capsule_key: string }>("/v1/integrations/simphera/runs/" + run.run_id + "?by=" + encodeURIComponent(by), { method: "POST" });
      router.push("/cases/" + r.capsule_key);
    } catch (e) {
      setError(e instanceof Error ? e.message : "케이스를 만들지 못했어요");
      setBusy(null);
    }
  }

  const unsent = runs.filter((r) => r.verdict === "FAIL" && !r.case_key);
  const cases = [...(capsules ?? [])].sort((a, b) => Number(b.stage?.turn === "test") - Number(a.stage?.turn === "test"));
  const mine = cases.filter((c) => c.stage?.turn === "test").length;
  const dev = cases.filter((c) => c.stage?.turn === "dev").length;
  const passed = cases.filter((c) => c.stage?.state === "passed").length;

  return (
    <>
      <h1>테스트팀 작업함</h1>
      <p className="muted" style={{ margin: "4px 0 18px" }}>
        클라우드 SIL에서 실패한 실행을 개발팀에 보내고, 개발팀이 고친 새 버전을 다시 돌려 확인해요.
      </p>

      <div className="s-kpis">
        <div className="s-kpi"><p>내 차례 (재실행할 새 버전)</p><b>{mine}</b></div>
        <div className="s-kpi"><p>개발팀이 고치는 중</p><b>{dev}</b></div>
        <div className="s-kpi"><p>통과해서 닫을 수 있음</p><b>{passed}</b></div>
      </div>

      <CarlaRunnerPanel />

      <div className="s-card flush">
        <div className="head">
          <div>
            <h2>클라우드 SIL에서 실패한 실행 — 아직 개발팀에 보내지 않음</h2>
            <div className="faint">SIMPHERA(클라우드 SIL)에서 끝난 실행 중 충돌한 것이에요. 케이스를 만들면 캡슐 동봉 화면에서 내용을 확인·수정한 뒤 "개발팀에 전송"을 눌러 보내요. AI 분석은 개발팀이 받아요.</div>
          </div>
        </div>
        {error && <p className="s-error" style={{ padding: "0 18px" }}>{error}</p>}
        <table className="s-table">
          <thead><tr><th>시나리오</th><th>버전</th><th>결과</th><th>시뮬레이터</th><th /></tr></thead>
          <tbody>
            {unsent.length === 0 && <tr><td colSpan={5} className="s-empty">보낼 실패가 없어요. 실패한 실행은 모두 케이스로 만들어졌어요.</td></tr>}
            {unsent.map((run) => (
              <tr key={run.run_id}>
                <td><div>{SCENARIO_TITLE[run.scenario] ?? run.scenario}</div><div className="faint mono">{run.file} · seed {run.seed}</div></td>
                <td>v1 <span className="faint">(개발팀 기준 버전)</span></td>
                <td>
                  <span className="s-pill danger">FAIL · 충돌</span>
                  <div className="faint">{run.contact_s != null ? run.contact_s + "초에 상대속도 " + run.contact_speed_mps + " m/s" : "최소 간격 " + run.min_gap_m + " m"}</div>
                </td>
                <td className="faint">{shortSim(run.simulator)}</td>
                <td style={{ textAlign: "right" }}>
                  <button className="s-btn primary small" data-testid={"pull-" + run.run_id} disabled={busy !== null} onClick={() => send(run)}>
                    {busy === run.run_id ? "만드는 중…" : "케이스 만들기 (캡슐 동봉)"}
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <div className="s-card flush">
        <div className="head">
          <div>
            <h2>진행 중인 케이스</h2>
            <div className="faint">캡슐 동봉 중인 케이스와 개발팀에 보낸 케이스예요. 지금 어느 단계이고 누구 차례인지 보여요.</div>
          </div>
          <span className="faint">3초마다 새로고침</span>
        </div>
        <table className="s-table">
          <thead><tr><th>시나리오</th><th>단계</th><th>차례</th><th>버전</th><th>다음 할 일 · AI 분석 한 줄</th><th>만든 시각</th></tr></thead>
          <tbody>
            {capsules?.length === 0 && <tr><td colSpan={6} className="s-empty">아직 케이스가 없어요.</td></tr>}
            {cases.map((c) => {
              const turn = turnLabel(c.stage?.turn, "test");
              return (
                <tr key={c.capsule_key} className="link" onClick={() => router.push("/cases/" + c.capsule_key)}>
                  <td><div>{c.title}</div><div className="faint mono">{caseName(c)}</div><div className="faint">SIL {kpiText(c.kpi?.sil)}</div></td>
                  <td><span className={"s-pill " + (c.stage?.tone ?? "neutral")}>{c.stage ? (c.stage.index + 1) + ". " + c.stage.label : c.status}</span></td>
                  <td>{turn ? <span className={"s-pill " + (turn === "내 차례" ? "accent" : "neutral")}>{turn}</span> : <span className="faint">-</span>}</td>
                  <td className="mono">{c.version ?? "-"}{c.round && c.round > 1 ? <div className="faint">{c.round}번째 수정</div> : null}</td>
                  <td className="muted" style={{ maxWidth: 320 }}>{c.dispatch?.state === "draft" ? "캡슐을 확인하고 개발팀에 전송해 주세요" : c.headline ?? "-"}</td>
                  <td className="faint">{formatTime(c.created_at)}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </>
  );
}
