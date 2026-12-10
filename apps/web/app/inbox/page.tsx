"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { Shell } from "../../components/Shell";
import { LAYER, call, caseName, formatTime, stage, type CapsuleSummary } from "../../lib/handoff";

export default function InboxPage() {
  return (
    <Shell role="dev" crumbs={<>Projects / NewEra-ADS / <b>Failure handoff</b></>}>
      {() => <Inbox />}
    </Shell>
  );
}

function Inbox() {
  const router = useRouter();
  const [capsules, setCapsules] = useState<CapsuleSummary[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const load = () => call<{ capsules: CapsuleSummary[] }>("/v1/capsules").then((d) => setCapsules(d.capsules)).catch((e: Error) => setError(e.message));
    load();
    const timer = window.setInterval(load, 3000);
    return () => window.clearInterval(timer);
  }, []);

  // A case reaches the developer once the investigation is stored.
  const mine = (capsules ?? []).filter((c) => c.status === "diagnosed");
  const count = (label: string) => mine.filter((c) => stage(c).label === label).length;

  return (
    <>
      <h1>Failure handoff</h1>
      <p className="muted" style={{ margin: "4px 0 18px" }}>
        테스트팀 조사 에이전트가 넘긴 실패예요. 결론은 실험 결과로만 정해지고, 근본 원인은 개발자가 정해요.
      </p>
      <div className="s-kpis">
        <div className="s-kpi"><p>승인할 재실행</p><b>{count("개발팀 승인 대기")}</b></div>
        <div className="s-kpi"><p>테스트팀 재실행 중</p><b>{count("테스트팀 재실행 중")}</b></div>
        <div className="s-kpi"><p>결론 남</p><b>{count("결론 남")}</b></div>
      </div>
      {error && <p className="s-error">{error}</p>}
      <div className="s-card flush">
        <table className="s-table">
          <thead>
            <tr><th>시나리오</th><th>실험 결론</th><th>조사 에이전트 추측</th><th>상태</th><th>받은 시각</th></tr>
          </thead>
          <tbody>
            {capsules && mine.length === 0 && <tr><td colSpan={5} className="s-empty">인계된 실패가 오면 여기에 쌓여요</td></tr>}
            {mine.map((c) => {
              const s = stage(c);
              return (
                <tr key={c.capsule_key} className="link" onClick={() => router.push(`/cases/${c.capsule_key}`)}>
                  <td><div>{c.title}</div><div className="faint mono">{caseName(c)}</div></td>
                  <td>{LAYER[c.primary_layer.experiments] ?? "-"}</td>
                  <td className="muted">{LAYER[c.primary_layer.agent] ?? "-"}</td>
                  <td><span className={`s-pill ${s.tone}`}>{s.label}</span></td>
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
