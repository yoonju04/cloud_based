"use client";

import { useCallback, useEffect, useState, type ReactNode } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { Shell } from "../../../components/Shell";
import { HOME, type Account } from "../../../lib/account";
import {
  EXPERIMENT_STATUS, LAYER, call, caseName, formatTime, stage,
  type AuditEntry, type CapsuleView, type RunResult,
} from "../../../lib/handoff";

type StepState = "done" | "now" | "todo" | "skip";
type Step = { label: string; owner: string; state: StepState; when: string | null; note: string; mine: boolean };

const LOG = -1; // the audit log, chosen from under the timeline

/** The six stages of a case, read from the capsule and the orchestrator's audit steps. */
function buildSteps(view: CapsuleView, audit: AuditEntry[], account: Account): Step[] {
  const at = (step: string) => audit.filter((a) => a.actor === "orchestrator" && a.tool_name === step).at(-1)?.created_at ?? null;
  const diagnosed = view.status === "diagnosed";
  const failed = view.status === "failed";
  const sim = view.experiments.sil_simulator_local;
  const asked = !!sim?.decided_by || sim?.status === "waiting_for_approval";
  const conclusion = view.diagnoses.experiments;
  const runs = conclusion?.meta?.simulations;
  const verdict = sim ? EXPERIMENT_STATUS[sim.status]?.label ?? sim.status : "";

  const approval: Step = !diagnosed
    ? { label: "재실행 승인", owner: "개발팀", state: "todo", when: null, note: "필요하면 개발팀이 정해요", mine: false }
    : !asked
      ? { label: "재실행 승인", owner: "개발팀", state: "skip", when: null, note: "필요 없음 · 같은 시뮬레이터에서 이미 실행됨", mine: false }
      : sim!.status === "waiting_for_approval"
        ? { label: "재실행 승인", owner: "개발팀", state: "now", when: null, note: "개발팀이 정하는 중", mine: account.role === "dev" }
        : { label: "재실행 승인", owner: "개발팀", state: "done", when: at("Approval"), note: `${sim!.decided_by} · ${sim!.status === "declined" ? "안 함" : "승인"}`, mine: false };

  const rerun: Step = !diagnosed || sim?.status === "waiting_for_approval"
    ? { label: "SIL 재실행", owner: "테스트팀", state: "todo", when: null, note: "승인되면 테스트팀이 돌려요", mine: false }
    : !asked || sim!.status === "declined"
      ? { label: "SIL 재실행", owner: "테스트팀", state: "skip", when: null, note: "하지 않음", mine: false }
      : sim!.status === "waiting_for_result"
        ? { label: "SIL 재실행", owner: "테스트팀", state: "now", when: null, note: "테스트팀이 실행 중", mine: account.role === "test" }
        : { label: "SIL 재실행", owner: "테스트팀", state: "done", when: at("SilSimulatorResult"), note: `결과 올라옴 · ${verdict}`, mine: false };

  const open = approval.state === "now" || rerun.state === "now";
  return [
    { label: "수집", owner: "SIMPHERA", state: "done", when: at("CheckIdempotency"), note: `SIL ${view.result.sil.verdict ?? "-"} · ${view.result.sil.simulator.split(" ")[0]}`, mine: false },
    diagnosed
      ? { label: "조사 에이전트", owner: "테스트팀 에이전트", state: "done", when: at("RunExperiments"), note: runs != null ? `${runs}번 시뮬레이션` : "실험 끝", mine: false }
      : { label: "조사 에이전트", owner: "테스트팀 에이전트", state: "now", when: null, note: failed ? "조사 실패" : "증거 모으고 실험하는 중", mine: false },
    diagnosed
      ? { label: "개발팀 인계", owner: "개발팀", state: "done", when: at("PersistHypotheses"), note: "개발팀에 알림", mine: false }
      : { label: "개발팀 인계", owner: "개발팀", state: "todo", when: null, note: "조사가 끝나면 넘어가요", mine: false },
    approval,
    rerun,
    diagnosed && !open
      ? { label: "결론", owner: "실험 결과", state: "done", when: null, note: LAYER[conclusion?.primary_layer ?? ""] ?? "-", mine: false }
      : { label: "결론", owner: "실험 결과", state: "todo", when: null, note: "실험 결과로만 정해져요", mine: false },
  ];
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
  const [picked, setPicked] = useState<number | null>(null); // null follows the current step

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
  const steps = buildSteps(view, audit, account);
  const current = Math.max(0, steps.findIndex((x) => x.state === "now"));
  const now = steps.some((x) => x.state === "now") ? current : steps.length - 1;
  const shown = picked ?? now;
  const done = () => { setPicked(null); load(); };

  return (
    <>
      <p style={{ margin: "0 0 6px" }}><Link className="faint" href={HOME[account.role]}>← 목록으로</Link></p>
      <div style={{ display: "flex", alignItems: "center", gap: 12, marginBottom: 4 }}>
        <h1>{view.title}</h1>
        <span className={`s-pill ${s.tone}`}>{s.label}</span>
        <span className="s-spacer" />
        <button className={`s-btn small${shown === LOG ? " primary" : ""}`} onClick={() => setPicked(shown === LOG ? null : LOG)}>전체 기록</button>
      </div>
      <p className="faint mono" style={{ margin: "0 0 18px" }}>{caseName(view)} · {view.capsule_key}</p>

      <div className="s-case">
        <ol className="s-hs" aria-label="진행 단계">
          {steps.map((step, i) => (
            <li key={step.label} className={step.state}>
              <button
                className={`s-hs-step ${step.state}${shown === i ? " sel" : ""}`}
                aria-current={step.state === "now" ? "step" : undefined}
                onClick={() => setPicked(i)}
              >
                <span className="dot" aria-hidden />
                <span className="nm">{step.label}</span>
                <span className="sub">{step.state === "now" ? "지금" : step.when ? formatTime(step.when) : step.state === "skip" ? "건너뜀" : step.owner}</span>
                {step.mine && <span className="s-pill accent mine">내 차례</span>}
              </button>
            </li>
          ))}
        </ol>

        <section className="s-card s-detail">
          <Detail index={shown} step={steps[shown]} view={view} audit={audit} account={account} onDone={done} />
        </section>
      </div>
    </>
  );
}

function Head({ step, children }: { step?: Step; children?: ReactNode }) {
  return (
    <div className="s-detail-head">
      <div>
        <h2>{step ? step.label : "전체 기록"}</h2>
        <p className="faint" style={{ margin: 0 }}>{step ? `${step.owner}${step.when ? ` · ${formatTime(step.when)}` : ""} · ${step.note}` : "감사 로그 · Step Functions 상태 이름"}</p>
      </div>
      {children}
    </div>
  );
}

function Detail({ index, step, view, audit, account, onDone }: {
  index: number; step?: Step; view: CapsuleView; audit: AuditEntry[]; account: Account; onDone: () => void;
}) {
  const conclusion = view.diagnoses.experiments;
  const sim = view.experiments.sil_simulator_local;

  if (index === LOG) {
    return (
      <>
        <Head />
        <table className="s-table">
          <tbody>
            {audit.filter((a) => a.actor === "orchestrator").map((a) => (
              <tr key={a.id}>
                <td className="faint" style={{ width: 110 }}>{formatTime(a.created_at)}</td>
                <td className="mono" style={{ width: 170 }}>{a.tool_name}</td>
                <td className="muted">{a.reason}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </>
    );
  }
  if (!step) return null;
  const tag = step.state === "skip" ? <span className="s-pill neutral">건너뜀</span> : step.state === "now" ? <span className="s-pill accent">진행 중</span> : null;

  if (index === 0) {
    return (
      <>
        <Head step={step}>{tag}</Head>
        <p className="muted" style={{ marginTop: 0 }}>SIMPHERA에서 끝난 SIL 런이 로컬 런과 결과가 달라서 캡슐로 묶여 들어왔어요.</p>
        <table className="s-table boxed">
          <thead><tr><th>실행</th><th>결과</th><th>제동 요청</th></tr></thead>
          <tbody>
            <ResultRow label="로컬" run={view.result.local} />
            <ResultRow label="SIL" run={view.result.sil} />
          </tbody>
        </table>
      </>
    );
  }

  if (index === 1) {
    if (view.status !== "diagnosed") {
      return (
        <>
          <Head step={step}>{tag}</Head>
          <div className={`s-callout ${view.status === "failed" ? "" : "accent"}`}>
            {view.status === "failed" ? "조사 에이전트가 실패했어요. 기록에서 마지막 단계를 확인해 주세요." : "조사 에이전트가 증거를 모으고 실험하는 중이에요. 끝나면 개발팀에 알림이 가요."}
          </div>
        </>
      );
    }
    return (
      <>
        <Head step={step}><span className="faint">{String(conclusion?.meta?.simulations ?? "-")}번 시뮬레이션 · {String(conclusion?.meta?.simulator ?? "")}</span></Head>
        {view.investigation && (
          <>
            <h3 className="s-sub">실험 전에 세운 추측</h3>
            <p className="faint" style={{ margin: "-4px 0 4px" }}>추측이라 결론에는 쓰지 않아요.</p>
            {view.investigation.suspicions.map((item, i) => {
              const result = view.experiments[item.experiment];
              const t = result ? EXPERIMENT_STATUS[result.status] : undefined;
              return (
                <div key={i} style={{ padding: "8px 0" }}>
                  <div style={{ display: "flex", justifyContent: "space-between", gap: 12 }}>
                    <span className="muted">{i + 1}. 확인할 실험: {result?.claim ?? item.experiment}</span>
                    {t && <span className={`s-pill ${t.tone}`}>{t.label}</span>}
                  </div>
                  <div className="s-pre">{item.claim}</div>
                </div>
              );
            })}
          </>
        )}
        <h3 className="s-sub">실험</h3>
        <table className="s-table boxed">
          <thead><tr><th>확인한 문장</th><th>영역</th><th>판정</th></tr></thead>
          <tbody>
            {Object.entries(view.experiments).map(([name, item]) => {
              const t = EXPERIMENT_STATUS[item.status] ?? { label: item.status, tone: "neutral" as const };
              return (
                <tr key={name}>
                  <td>{item.claim}{item.decided_by && <div className="faint">결정: {item.decided_by}</div>}</td>
                  <td className="muted">{LAYER[layerOf(name)] ?? "-"}</td>
                  <td><span className={`s-pill ${t.tone}`}>{t.label}</span></td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </>
    );
  }

  if (index === 2) {
    return (
      <>
        <Head step={step}>{tag}</Head>
        {step.state === "todo" ? <p className="muted">조사가 끝나면 개발팀 인박스에 카드가 올라가고 알림이 가요.</p> : (
          <>
            <p className="muted" style={{ marginTop: 0 }}>조사가 끝나 개발팀 인박스에 이 카드가 올라갔어요.</p>
            <Conclusion view={view} />
          </>
        )}
      </>
    );
  }

  if (index === 3 || index === 4) {
    return (
      <>
        <Head step={step}>{tag}</Head>
        {step.state === "now" ? <Action view={view} account={account} onDone={onDone} />
          : step.state === "skip" ? <p className="muted">{index === 3 ? "캡슐에 이미 같은 시뮬레이터 실행이 있어서 사람에게 묻지 않았어요." : "재실행하지 않기로 해서 건너뛰었어요."}</p>
          : step.state === "todo" ? <p className="muted">{step.note}.</p>
          : index === 3 ? (
            <dl className="s-dl">
              <dt>결정</dt><dd>{sim?.decided_by} · {sim?.status === "declined" ? "재실행 안 함" : "승인하고 테스트팀에 요청"}</dd>
              <dt>요청 내용</dt><dd>{sim?.claim}</dd>
            </dl>
          ) : <Action view={view} account={account} onDone={onDone} />}
      </>
    );
  }

  return (
    <>
      <Head step={step}>{tag}</Head>
      {step.state === "todo" ? <p className="muted">진행 중인 단계가 끝나면 실험 결과로만 결론이 정해져요.</p> : <Conclusion view={view} />}
    </>
  );
}

function Conclusion({ view }: { view: CapsuleView }) {
  const conclusion = view.diagnoses.experiments;
  if (!conclusion) return <p className="muted">조사 에이전트가 아직 실험 중이에요.</p>;
  return (
    <div className="s-callout accent">
      <div className="faint">실험 결론</div>
      <div style={{ fontSize: 18, fontWeight: 500, margin: "2px 0 6px" }}>{LAYER[conclusion.primary_layer] ?? conclusion.primary_layer}</div>
      <p className="muted" style={{ margin: 0 }}>{conclusion.summary}</p>
      <p className="faint" style={{ margin: "10px 0 0" }}>근본 원인(root cause)은 비워 두었어요. 개발자가 정해요.</p>
    </div>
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
