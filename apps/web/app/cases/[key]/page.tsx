"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { Shell } from "../../../components/Shell";
import { HOME, type Account } from "../../../lib/account";
import {
  EXPERIMENT_STATUS, LAYER, call, caseName, formatTime, stage,
  type AuditEntry, type CapsuleView, type RunResult,
} from "../../../lib/handoff";

const STEPS: [string, string][] = [
  ["수집", "SIMPHERA → EventBridge"],
  ["조사 에이전트", "Step Functions"],
  ["개발팀 인계", "인계 카드"],
  ["재실행 승인", "개발팀"],
  ["SIL 재실행", "테스트팀"],
  ["결론", "실험으로만"],
];

function currentStep(view: CapsuleView): number {
  if (view.status !== "diagnosed") return 1;
  const sim = view.experiments.sil_simulator_local?.status;
  if (sim === "waiting_for_approval") return 3;
  if (sim === "waiting_for_result") return 4;
  return STEPS.length; // all done
}

export default function CasePage() {
  const { key } = useParams<{ key: string }>();
  return (
    <Shell crumbs={<CaseCrumbs />}>
      {(account) => <Case id={key} account={account} />}
    </Shell>
  );
}

function CaseCrumbs() {
  return <>Projects / NewEra-ADS / <b>Case</b></>;
}

function Case({ id, account }: { id: string; account: Account }) {
  const [view, setView] = useState<CapsuleView | null>(null);
  const [audit, setAudit] = useState<AuditEntry[]>([]);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => {
    call<CapsuleView>(`/v1/capsules/${id}`).then(setView).catch((e: Error) => setError(e.message));
    call<{ entries: AuditEntry[] }>(`/v1/capsules/${id}/audit`).then((d) => setAudit(d.entries)).catch(() => undefined);
  }, [id]);

  useEffect(() => {
    load();
    const timer = window.setInterval(load, 3000);
    return () => window.clearInterval(timer);
  }, [load]);

  if (error && !view) return <p className="s-error">{error}</p>;
  if (!view) return <p className="muted">불러오는 중…</p>;

  const s = stage(view);
  const now = currentStep(view);
  const conclusion = view.diagnoses.experiments;

  return (
    <>
      <p style={{ margin: "0 0 6px" }}><Link className="faint" href={HOME[account.role]}>← 목록으로</Link></p>
      <div style={{ display: "flex", alignItems: "center", gap: 12, marginBottom: 4 }}>
        <h1>{view.title}</h1>
        <span className={`s-pill ${s.tone}`}>{s.label}</span>
      </div>
      <p className="faint mono" style={{ margin: "0 0 14px" }}>{caseName(view)} · {view.capsule_key}</p>

      <div className="s-steps">
        {STEPS.map(([label, sub], i) => (
          <div key={label} className={`s-step ${i < now ? "done" : i === now ? "now" : ""}`}>{label}<small>{sub}</small></div>
        ))}
      </div>

      <Action view={view} account={account} onDone={load} />

      <div className="s-grid2">
        <div className="s-card flush">
          <div className="head"><h2>실행 결과</h2></div>
          <table className="s-table">
            <thead><tr><th>실행</th><th>결과</th><th>제동 요청</th></tr></thead>
            <tbody>
              <ResultRow label="로컬" run={view.result.local} />
              <ResultRow label="SIL" run={view.result.sil} />
            </tbody>
          </table>
        </div>
        <div className="s-card">
          <h2>실험 결론</h2>
          {conclusion ? (
            <>
              <div style={{ fontSize: 18, fontWeight: 500, marginBottom: 6 }}>{LAYER[conclusion.primary_layer] ?? conclusion.primary_layer}</div>
              <p className="muted" style={{ margin: 0 }}>{conclusion.summary}</p>
              <p className="faint" style={{ margin: "10px 0 0" }}>근본 원인(root cause)은 비워 두었어요. 개발자가 정해요.</p>
            </>
          ) : <p className="muted">조사 에이전트가 아직 실험 중이에요.</p>}
        </div>
      </div>

      {view.investigation && (
        <div className="s-card">
          <h2>테스트팀 조사 에이전트가 넘긴 추측</h2>
          <p className="faint" style={{ marginTop: -4 }}>실험 전에 쓴 추측이라 결론에는 쓰지 않아요.</p>
          {view.investigation.suspicions.map((item, i) => {
            const result = view.experiments[item.experiment];
            const tag = result ? EXPERIMENT_STATUS[result.status] : undefined;
            return (
              <div key={i} style={{ borderTop: "1px solid var(--s-line)", padding: "10px 0" }}>
                <div style={{ display: "flex", justifyContent: "space-between", gap: 12 }}>
                  <span className="muted">{i + 1}. 확인할 실험: {result?.claim ?? item.experiment}</span>
                  {tag && <span className={`s-pill ${tag.tone}`}>{tag.label}</span>}
                </div>
                <div className="s-pre">{item.claim}</div>
              </div>
            );
          })}
        </div>
      )}

      <div className="s-card flush">
        <div className="head"><h2>실험</h2><span className="faint">{String(conclusion?.meta?.simulations ?? "-")}번 시뮬레이션 · {String(conclusion?.meta?.simulator ?? "")}</span></div>
        <table className="s-table">
          <thead><tr><th>확인한 문장</th><th>영역</th><th>판정</th></tr></thead>
          <tbody>
            {Object.entries(view.experiments).map(([name, item]) => {
              const tag = EXPERIMENT_STATUS[item.status] ?? { label: item.status, tone: "neutral" as const };
              return (
                <tr key={name}>
                  <td>{item.claim}{item.decided_by && <div className="faint">결정: {item.decided_by}</div>}</td>
                  <td className="muted">{LAYER[layerOf(name)] ?? "-"}</td>
                  <td><span className={`s-pill ${tag.tone}`}>{tag.label}</span></td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>

      <div className="s-card flush">
        <div className="head"><h2>기록</h2><span className="faint">감사 로그 · Step Functions 상태 이름</span></div>
        <table className="s-table">
          <tbody>
            {audit.filter((a) => a.actor === "orchestrator").map((a) => (
              <tr key={a.id}>
                <td className="faint" style={{ width: 120 }}>{formatTime(a.created_at)}</td>
                <td className="mono" style={{ width: 190 }}>{a.tool_name}</td>
                <td className="muted">{a.reason}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}

function layerOf(name: string) {
  return ({ remove_sight: "perception", remove_sensor: "perception", replay_software: "planning", remove_brake: "control", sil_simulator_local: "environment" } as Record<string, string>)[name] ?? "";
}

function ResultRow({ label, run }: { label: string; run: RunResult }) {
  return (
    <tr>
      <td>{label}<div className="faint">{run.simulator}</div></td>
      <td>
        <span className={`s-pill ${run.verdict === "PASS" ? "success" : "danger"}`}>{run.verdict}</span>
        <div className="faint">
          {run.contact_s != null ? `충돌 ${run.contact_s}초, 상대속도 ${run.contact_speed_mps} m/s` : `최소 간격 ${run.min_gap_m} m`}
        </div>
      </td>
      <td className="muted">{run.brake_request_s != null ? `${run.brake_request_s}초` : "-"}</td>
    </tr>
  );
}

function Action({ view, account, onDone }: { view: CapsuleView; account: Account; onDone: () => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const sim = view.experiments.sil_simulator_local;
  const url = `/v1/capsules/${view.capsule_key}/sil-simulator`;

  async function send(path: string, body: unknown) {
    setBusy(true);
    setError(null);
    try {
      await call(`${url}/${path}`, { method: "POST", body: JSON.stringify(body) });
      onDone();
    } catch (e) {
      setError(e instanceof Error ? e.message : "보내지 못했어요");
    } finally {
      setBusy(false);
    }
  }

  async function upload(file: File | undefined) {
    if (!file) return;
    let run: unknown;
    try {
      run = JSON.parse(await file.text());
    } catch {
      setError("JSON 파일이 아니에요");
      return;
    }
    await send("result", run);
  }

  if (view.status !== "diagnosed") {
    return <div className="s-callout accent">조사 에이전트가 증거를 모으고 실험하는 중이에요. 끝나면 개발팀에 알림이 가요.</div>;
  }
  if (!sim) return null;

  const command = (sim.evidence as { command?: string } | null)?.command;

  if (sim.status === "waiting_for_approval") {
    return account.role === "dev" ? (
      <div className="s-callout accent">
        <div style={{ fontWeight: 500 }}>테스트팀 SIL 시뮬레이터에서 재실행할까요?</div>
        <p className="muted" style={{ margin: "4px 0 10px" }}>{sim.claim}. 이 실험은 테스트팀 장비가 필요해서 사람이 승인해야 해요.</p>
        <div style={{ display: "flex", gap: 8 }}>
          <button className="s-btn primary" data-testid="approve" disabled={busy} onClick={() => send("decision", { approved: true, by: account.name })}>승인하고 테스트팀에 요청</button>
          <button className="s-btn" disabled={busy} onClick={() => send("decision", { approved: false, by: account.name })}>재실행 안 함</button>
        </div>
        {error && <p className="s-error">{error}</p>}
      </div>
    ) : <div className="s-callout accent">개발팀이 재실행 여부를 정하는 중이에요. 승인되면 알림이 와요.</div>;
  }

  if (sim.status === "waiting_for_result") {
    return account.role === "test" ? (
      <div className="s-callout">
        <div style={{ fontWeight: 500 }}>{sim.decided_by}님이 SIL 재실행을 요청했어요</div>
        <p className="muted" style={{ margin: "4px 0 6px" }}>SIL 조건을 뺀 이상적인 조건으로 테스트팀 시뮬레이터에서 돌리고, 나온 실행 JSON을 올려 주세요.</p>
        {command && <div className="s-pre">{command}</div>}
        <label className="s-btn primary" style={{ display: "inline-block", marginTop: 10 }}>
          {busy ? "올리는 중…" : "실행 JSON 올리기"}
          <input type="file" accept="application/json,.json" data-testid="upload" hidden disabled={busy} onChange={(e) => upload(e.target.files?.[0])} />
        </label>
        {error && <p className="s-error">{error}</p>}
      </div>
    ) : <div className="s-callout">테스트팀이 SIL 시뮬레이터에서 재실행하는 중이에요. 결과가 올라오면 알림이 와요.</div>;
  }

  if (!sim.decided_by) return null; // the capsule already held a run on that simulator, so nobody was asked
  if (sim.status === "declined") return <div className="s-callout accent">{sim.decided_by}님이 재실행하지 않기로 했어요.</div>;
  return (
    <div className="s-callout success">
      테스트팀 재실행 결과: <b>{EXPERIMENT_STATUS[sim.status]?.label ?? sim.status}</b>{sim.decided_by ? ` (승인 ${sim.decided_by})` : ""}. 실험 결론에 반영했어요.
    </div>
  );
}
