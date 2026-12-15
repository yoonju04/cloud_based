"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { Shell } from "../../components/Shell";
import { HandoverCard } from "../../components/Handover";
import { SEVERITY, call, caseName, formatTime, kpiText, turnLabel, type CapsuleSummary } from "../../lib/handoff";

export default function InboxPage() {
  return (
    <Shell role="dev" crumbs={<>Projects / NewEra-ADS / <b>개발팀 작업함</b></>}>
      {(account) => <Inbox by={account.name} />}
    </Shell>
  );
}

function Inbox({ by }: { by: string }) {
  const router = useRouter();
  const [capsules, setCapsules] = useState<CapsuleSummary[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const load = () => call<{ capsules: CapsuleSummary[] }>("/v1/capsules").then((d) => setCapsules(d.capsules)).catch((e: Error) => setError(e.message));
    load();
    const timer = window.setInterval(load, 3000);
    return () => window.clearInterval(timer);
  }, []);

  // Only capsules the test team has sent (전송). A draft is still with the test team; cases made before bundling existed have no dispatch.
  const all = [...(capsules ?? [])].filter((c) => (c.dispatch ? c.dispatch.state === "sent" : c.status === "diagnosed"))
    .sort((a, b) => Number(b.stage?.turn === "dev") - Number(a.stage?.turn === "dev"));
  const count = (f: (c: CapsuleSummary) => boolean) => all.filter(f).length;

  return (
    <>
      <h1>개발팀 작업함</h1>
      <p className="muted" style={{ margin: "4px 0 18px" }}>
        클라우드 SIL에서 실패한 케이스예요. 시뮬레이션과 AI 분석을 보고 코드를 고쳐 새 버전을 보내면 테스트팀이 다시 돌려요.
      </p>
      <div className="s-kpis">
        <div className="s-kpi"><p>내 차례 (고칠 케이스)</p><b>{count((c) => c.stage?.turn === "dev")}</b></div>
        <div className="s-kpi"><p>테스트팀 재실행 대기</p><b>{count((c) => c.stage?.turn === "test")}</b></div>
        <div className="s-kpi"><p>통과</p><b>{count((c) => c.stage?.state === "passed")}</b></div>
      </div>
      <HandoverCard by={by} />
      {error && <p className="s-error">{error}</p>}
      <div className="s-card flush">
        <table className="s-table">
          <thead>
            <tr><th>시나리오</th><th>단계</th><th>차례</th><th>버전</th><th>AI가 짚은 고칠 곳</th><th>심각도</th><th>받은 시각</th></tr>
          </thead>
          <tbody>
            {capsules && all.length === 0 && <tr><td colSpan={7} className="s-empty">테스트팀이 캡슐을 전송하면 여기에 쌓여요</td></tr>}
            {all.map((c) => {
              const turn = turnLabel(c.stage?.turn, "dev");
              return (
                <tr key={c.capsule_key} className="link" onClick={() => router.push("/cases/" + c.capsule_key)}>
                  <td><div>{c.title}</div><div className="faint mono">{caseName(c)}</div><div className="faint">SIL {kpiText(c.kpi?.sil)}</div></td>
                  <td><span className={"s-pill " + (c.stage?.tone ?? "neutral")}>{c.stage ? (c.stage.index + 1) + ". " + c.stage.label : c.status}</span></td>
                  <td>{turn ? <span className={"s-pill " + (turn === "내 차례" ? "accent" : "neutral")}>{turn}</span> : <span className="faint">-</span>}</td>
                  <td className="mono">{c.version ?? "-"}</td>
                  <td className="muted" style={{ maxWidth: 340 }}>{c.status === "diagnosed" ? c.headline ?? "-" : "AI 분석 중…"}</td>
                  <td>{c.dispatch?.severity ? <span className={"s-pill " + SEVERITY[c.dispatch.severity].tone}>{SEVERITY[c.dispatch.severity].label}</span> : <span className="faint">-</span>}</td>
                  <td className="faint">{formatTime(c.dispatch?.sent_at ?? c.created_at)}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </>
  );
}
