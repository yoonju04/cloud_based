"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { useParams } from "next/navigation";
import { DependencyGraph } from "../../../components/DependencyGraph";
import { SignalChart } from "../../../components/SignalChart";
import { api } from "../../../lib/api";
import type { CapsuleView } from "../../../lib/types";

const FLOW = [
  "DeliverPackage",
  "Reproduce",
  "AttachRevision",
  "Diagnose",
  "WaitForGpuApproval",
  "RunSimulation",
  "BuildHandoff",
];

export default function WorkspacePage() {
  const params = useParams<{ id: string }>();
  const id = params.id;
  const [view, setView] = useState<CapsuleView | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const reload = useCallback(async () => {
    const data = await api<CapsuleView>(`/api/v1/capsules/${id}`);
    setView(data);
  }, [id]);

  useEffect(() => {
    reload().catch((err: Error) => setError(err.message));
  }, [reload]);

  async function run(path: string, body?: unknown) {
    setBusy(true);
    setError(null);
    try {
      await api(path, { method: "POST", body: JSON.stringify(body ?? {}) });
      await reload();
    } catch (err) {
      setError(err instanceof Error ? err.message : "요청 실패");
    } finally {
      setBusy(false);
    }
  }

  if (!view) return <p className="muted">{error || "불러오는 중…"}</p>;
  const swap = view.experiments.find((item) => item.dedupe_key === "compare:planning-reference");
  const repro = view.experiments.find((item) => item.dedupe_key === "repro:aeb-137");
  const context = view.document.failure_context;
  const seen = new Set(view.audit.map((item) => item.asl_state));

  return (
    <div className="grid">
      <div className="split">
        <div>
          <h1>{context.requirement_id}</h1>
          <p className="muted">{context.observed_behavior} · {context.expected_behavior}</p>
        </div>
        <div className="row">
          <Link className="btn" href={`/capsules/${id}/a2a`}>A2A</Link>
          <Link className="btn" href={`/capsules/${id}/handoff`}>인계</Link>
        </div>
      </div>
      {error && <p className="error">{error}</p>}
      <div className="steps">
        {FLOW.map((state) => (
          <span key={state} className={seen.has(state) || view.capsule.flow_state === state ? "on" : ""}>{state}</span>
        ))}
      </div>
      <section className="grid stats">
        <article className="card stat"><div className="k">실패 시각</div><div className="v">{context.failure_time_s.toFixed(1)}s</div></article>
        <article className="card stat"><div className="k">최소 TTC</div><div className="v">{context.min_ttc_s.toFixed(1)}s</div></article>
        <article className="card stat"><div className="k">리비전</div><div className="v">{view.capsule.current_revision}</div></article>
        <article className="card stat"><div className="k">근본 원인</div><div className="v">{view.root_cause ? "확정" : "미확정"}</div></article>
      </section>
      <section className="card">
        <h2>로그 관리 에이전트가 고른 그래프</h2>
        <p className="small">구간 {view.document.window.t_start}s–{view.document.window.t_end}s · 초기 가설({view.document.initial_hypothesis.status_label}): {view.document.initial_hypothesis.statement}</p>
        <DependencyGraph nodes={view.document.graph.nodes} edges={view.document.graph.edges} />
        <SignalChart signals={view.document.signals} />
      </section>
      <section className="card">
        <h2>조사 단계</h2>
        <div className="row">
          <button className="btn primary" data-testid="reproduce" disabled={busy} onClick={() => run(`/api/v1/capsules/${id}/reproduce`)}>
            재현 에이전트
          </button>
          <button className="btn" data-testid="diagnose" disabled={busy} onClick={() => run(`/api/v1/capsules/${id}/diagnose`)}>
            원인 분석
          </button>
          <button
            className="btn"
            data-testid="approve-run"
            disabled={busy || !swap || swap.approval_status !== "pending"}
            onClick={() => swap && run(`/api/v1/experiments/${swap.id}/approval`, { approved: true, actor: "dev.planner" })}
          >
            GPU 재실행 승인
          </button>
          <button
            className="btn"
            data-testid="run-experiment"
            disabled={busy || !swap || swap.approval_status !== "approved" || swap.execution_status === "succeeded"}
            onClick={() => swap && run(`/api/v1/experiments/${swap.id}/run`, { actor: "dev.planner" })}
          >
            비교 실험 실행
          </button>
          <button className="btn" data-testid="build-handoff" disabled={busy} onClick={() => run(`/api/v1/capsules/${id}/handoff`)}>
            인계 카드
          </button>
        </div>
        {repro && <p className="small">{repro.result.summary}</p>}
        {swap && (
          <p className="small">
            비교 실험 {swap.execution_status} / 판정 {swap.verdict ?? "없음"} / 승인 {swap.approval_status} · {swap.phase} {swap.result.implementation}
          </p>
        )}
      </section>
      <section className="grid two">
        <article className="card">
          <h2>가설</h2>
          <table>
            <thead><tr><th>모듈</th><th>상태</th><th>내용</th></tr></thead>
            <tbody>
              {view.hypotheses.map((item) => (
                <tr key={item.id}>
                  <td>{item.target_module}</td>
                  <td><span className={`chip ${item.state}`}>{item.state_label}</span></td>
                  <td>{item.rationale}<div className="small">{item.statement}</div></td>
                </tr>
              ))}
            </tbody>
          </table>
        </article>
        <article className="card">
          <h2>실험</h2>
          {view.experiments.length === 0 && <p className="muted">아직 없다.</p>}
          {view.experiments.map((item) => (
            <p key={item.id}>
              <strong>{item.name}</strong>
              <span className="small"> · {item.mode} · 실행 {item.execution_status} · 판정 {item.verdict ?? "없음"}</span>
            </p>
          ))}
          <p className="small">시드 {view.document.manifest.seed} · 자차 {view.document.manifest.ego_speed_kmh} km/h · 끼어들기 {view.document.manifest.cut_in_distance_m} m · 앞차 감속 {view.document.manifest.lead_decel_mps2} m/s²</p>
        </article>
      </section>
    </div>
  );
}
