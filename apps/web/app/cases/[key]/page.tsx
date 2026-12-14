"use client";

import { useCallback, useEffect, useMemo, useState, type ReactNode } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { Shell } from "../../../components/Shell";
import { Replay, type Mark } from "../../../components/Replay";
import { CodePane, withConstant } from "../../../components/CodePane";
import { A2ATimeline } from "../../../components/A2ATimeline";
import { A2APanel } from "../../../components/A2APanel";
import { LocalPackage } from "../../../components/LocalPackage";
import { SimVideos, type VideoSlot } from "../../../components/SimVideos";
import { HOME, type Account, type Role } from "../../../lib/account";
import {
  TEAM, call, caseName, formatTime, kpiText, shortSim, turnLabel,
  type Analysis, type AuditEntry, type CapsuleView, type CarlaCheck, type CaseVideos, type Flow, type Kpi, type ReplayRun, type Suggestion,
  type UploadResult, type VersionVideos,
} from "../../../lib/handoff";

type StepState = "done" | "now" | "todo";
type Owner = "dev" | "test" | "ai" | "result";
type Step = { label: string; owner: Owner; state: StepState; note: string };

const OWNER_NAME: Record<Owner, string> = { dev: "개발팀", test: "테스트팀", ai: "AI (자동)", result: "결과" };
const LOG = -1;

function buildSteps(view: CapsuleView): Step[] {
  const s = view.stage;
  const flow = view.flow;
  const v = flow?.current ?? "v1";
  const passed = s.state === "passed";
  const at = (i: number): StepState => (passed || i < s.index ? "done" : i === s.index ? "now" : "todo");
  const sil = view.result.sil;
  const last = flow?.reruns.at(-1);
  return [
    { label: "코드 인계", owner: "dev", state: "done", note: (flow?.package.version ?? "v1") + " · " + (flow?.package.commit ?? "") },
    { label: "클라우드 SIL 실행", owner: "test", state: "done", note: shortSim(sil.simulator) + " · " + (sil.verdict === "FAIL" ? "FAIL(충돌)" : sil.verdict) },
    { label: "AI 분석", owner: "ai", state: at(2), note: s.index === 2 ? (s.state === "failed" ? "분석 실패" : "분석 중") : (flow ? flow.analyses.length + "번 분석" : "") },
    { label: "개발팀 수정", owner: "dev", state: at(3), note: s.index === 3 ? v + " 고치는 중" : flow && flow.versions.length > 1 ? "v" + flow.versions.length + "까지 보냄" : "AI 분석 뒤" },
    { label: "재실행", owner: "test", state: at(4), note: s.index === 4 ? v + " 재실행 대기" : last ? last.version + " " + last.verdict : "새 버전이 오면" },
    { label: "결론", owner: "result", state: passed ? "done" : "todo", note: passed ? v + " 통과" : flow && flow.round > 1 ? "FAIL → " + flow.round + "번째 수정 중" : "PASS면 통과" },
  ];
}

export default function CasePage() {
  const { key } = useParams<{ key: string }>();
  return (
    <Shell wide crumbs={<>Projects / NewEra-ADS / <b>Case</b></>}>
      {(account) => <Case id={key} account={account} />}
    </Shell>
  );
}

function Case({ id, account }: { id: string; account: Account }) {
  const [view, setView] = useState<CapsuleView | null>(null);
  const [audit, setAudit] = useState<AuditEntry[]>([]);
  const [runs, setRuns] = useState<ReplayRun[]>([]);
  const [vids, setVids] = useState<CaseVideos | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [picked, setPicked] = useState<number | null>(null);
  const [showLog, setShowLog] = useState(true);

  const load = useCallback(() => {
    call<CapsuleView>("/v1/capsules/" + id).then(setView).catch((e: Error) => setError(e.message));
    call<{ entries: AuditEntry[] }>("/v1/capsules/" + id + "/audit").then((d) => setAudit(d.entries)).catch(() => undefined);
  }, [id]);
  const reruns = view?.flow?.reruns.length ?? -1;
  useEffect(() => {
    if (reruns < 0) return;
    call<{ runs: ReplayRun[] }>("/v1/capsules/" + id + "/replay").then((d) => setRuns(d.runs)).catch(() => undefined);
  }, [id, reruns]);

  const nVersions = view?.flow?.versions.length ?? 0;
  const nAudit = audit.length;
  useEffect(() => {
    call<CaseVideos>("/v1/capsules/" + id + "/videos").then(setVids).catch(() => undefined);
  }, [id, nVersions, reruns, nAudit]);  // new versions, reruns and "video saved" messages bring new videos
  const filming = (vids?.renderer.rendering.length ?? 0) > 0;
  useEffect(() => {
    if (!filming) return;
    const timer = window.setInterval(() => call<CaseVideos>("/v1/capsules/" + id + "/videos").then(setVids).catch(() => undefined), 4000);
    return () => window.clearInterval(timer);
  }, [id, filming]);

  useEffect(() => {
    load();
    const timer = window.setInterval(load, 3000);
    return () => window.clearInterval(timer);
  }, [load]);

  if (error && !view) return <p className="s-error">{error}</p>;
  if (!view) return <p className="muted">불러오는 중…</p>;

  const steps = buildSteps(view);
  const now = view.stage.state === "passed" ? 5 : view.stage.index;
  const shown = picked ?? now;
  const done = () => { setPicked(null); load(); };
  const turn = turnLabel(view.stage.turn, account.role);

  return (
    <>
      <p style={{ margin: "0 0 6px" }}><Link className="faint" href={HOME[account.role]}>← 목록으로</Link></p>
      <div style={{ display: "flex", alignItems: "center", gap: 12, marginBottom: 4 }}>
        <h1>{view.title}</h1>
        <span className={"s-pill " + view.stage.tone}>{view.stage.label}</span>
        {turn && <span className={"s-pill " + (turn === "내 차례" ? "accent mine-big" : "neutral")}>{turn}</span>}
        <span className="s-spacer" />
        <button className={"s-btn small" + (shown === LOG ? " primary" : "")} onClick={() => setPicked(shown === LOG ? null : LOG)}>전체 기록</button>
      </div>
      <p className="faint mono" style={{ margin: "0 0 18px" }}>{caseName(view)} · {view.capsule_key}{view.flow ? " · 지금 버전 " + view.flow.current : ""}</p>

      <div className="s-case">
        <ol className="s-hs" aria-label="진행 단계">
          {steps.map((step, i) => {
            const mine = step.state === "now" && (step.owner === account.role);
            const other = step.state === "now" && (step.owner === "dev" || step.owner === "test") && step.owner !== account.role;
            return (
              <li key={step.label} className={step.state}>
                <button className={"s-hs-step " + step.state + (shown === i ? " sel" : "")} aria-current={step.state === "now" ? "step" : undefined} onClick={() => setPicked(i)}>
                  <span className="dot" aria-hidden />
                  <span className="nm">{i + 1}. {step.label}</span>
                  <span className={"owner " + step.owner}>{OWNER_NAME[step.owner]}</span>
                  <span className="sub">{step.note}</span>
                  {mine && <span className="s-pill accent mine">내 차례</span>}
                  {other && <span className="s-pill neutral mine">{OWNER_NAME[step.owner]} 차례</span>}
                </button>
              </li>
            );
          })}
        </ol>

        <section className="s-card s-detail">
          {shown === LOG ? <Log audit={audit} /> : <Detail index={shown} view={view} runs={runs} vids={vids} account={account} onDone={done} />}
        </section>

        <section className="s-card">
          <div className="s-detail-head" style={{ marginBottom: 8 }}>
            <div>
              <h2>에이전트끼리 주고받은 작업 (A2A · 테스트팀 ↔ 개발팀)</h2>
              <p className="faint" style={{ margin: 0 }}>흩어진 로그를 사람이 뒤지지 않도록, 각 팀 에이전트가 필요한 것만 요청하고 근거(기록 파일 · 필드/행)가 달린 답을 받아요. 줄마다 실제로 주고받은 JSON-RPC 요청·응답 원본을 펼쳐 볼 수 있어요.</p>
            </div>
            <button className="s-btn small" onClick={() => setShowLog(!showLog)}>{showLog ? "접기" : "펼치기"}</button>
          </div>
          {showLog && <A2APanel capsuleKey={id} refresh={audit.length} />}
        </section>
      </div>
    </>
  );
}

/** 누가 / 무엇을 / 왜 / 다음은, at the top of every stage. */
function WhoWhat({ owner, role, now, what, why, next, other }: {
  owner: Owner; role: Role; now: boolean; what: ReactNode; why: ReactNode; next: ReactNode; other?: ReactNode;
}) {
  const team = owner === "dev" || owner === "test";
  const mine = now && team && owner === role;
  const theirs = now && team && owner !== role;
  return (
    <div className={"sh" + (mine ? " mine" : "")}>
      <div className="sh-row"><span className="sh-k">누가</span><span className="sh-v">
        <span className={"owner big " + owner}>{OWNER_NAME[owner]}</span>
        {mine && <span className="s-pill accent">내 차례</span>}
        {theirs && <span className="s-pill neutral">{OWNER_NAME[owner]} 차례</span>}
        {!now && <span className="faint">끝난 단계</span>}
      </span></div>
      {theirs && other ? (
        <div className="sh-row"><span className="sh-k">지금</span><span className="sh-v">{other}</span></div>
      ) : (
        <div className="sh-row"><span className="sh-k">무엇을</span><span className="sh-v">{what}</span></div>
      )}
      <div className="sh-row"><span className="sh-k">왜</span><span className="sh-v muted">{why}</span></div>
      <div className="sh-row"><span className="sh-k">다음은</span><span className="sh-v muted">{next}</span></div>
    </div>
  );
}

function Log({ audit }: { audit: AuditEntry[] }) {
  return (
    <>
      <div className="s-detail-head"><div><h2>전체 기록</h2><p className="faint" style={{ margin: 0 }}>감사 로그 · Step Functions 상태 이름</p></div></div>
      <table className="s-table">
        <tbody>
          {audit.filter((a) => a.actor === "orchestrator").map((a) => (
            <tr key={a.id}><td className="faint" style={{ width: 110 }}>{formatTime(a.created_at)}</td><td className="mono" style={{ width: 170 }}>{a.tool_name}</td><td className="muted">{a.reason}</td></tr>
          ))}
        </tbody>
      </table>
      <h3 className="s-sub">팀 메시지 · 에이전트 도구 호출 (감사 로그)</h3>
      <A2ATimeline audit={audit} />
    </>
  );
}

function KpiTable({ rows }: { rows: { label: string; sub?: string; k: Kpi | undefined }[] }) {
  return (
    <table className="s-table boxed">
      <thead><tr><th>실행</th><th>판정</th><th>충돌</th><th>최소 간격</th><th>제동 요청</th><th>충돌 시 상대속도</th></tr></thead>
      <tbody>
        {rows.map((r) => r.k && (
          <tr key={r.label}>
            <td>{r.label}<div className="faint">{r.sub ?? shortSim(r.k.simulator)}</div></td>
            <td><span className={"s-pill " + (r.k.verdict === "PASS" && !r.k.phantom_brake ? "success" : "danger")}>{r.k.verdict}{r.k.phantom_brake ? " (조기 제동)" : ""}</span></td>
            <td>{r.k.collision ? r.k.contact_s + "초" : "없음"}</td>
            <td className="mono">{r.k.min_gap_m} m</td>
            <td className="mono">{r.k.brake_request_s != null ? r.k.brake_request_s + "초" : "-"}</td>
            <td className="mono">{r.k.contact_speed_mps != null ? r.k.contact_speed_mps + " m/s" : "-"}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function pick(runs: ReplayRun[], ...ids: string[]) {
  return ids.map((i) => runs.find((r) => r.id === i)).filter((r): r is ReplayRun => !!r);
}

function divergenceMarks(a?: Analysis): Mark[] {
  return a?.divergence ? [{ t: a.divergence.t, label: "처음 갈라짐" }] : [];
}

function Detail({ index, view, runs, vids, account, onDone }: { index: number; view: CapsuleView; runs: ReplayRun[]; vids: CaseVideos | null; account: Account; onDone: () => void }) {
  const flow = view.flow;
  const s = view.stage;
  const passed = s.state === "passed";
  const nowIs = (i: number) => !passed && s.index === i;
  const last = flow?.analyses.at(-1);
  const base = pick(runs, "local", "sil");
  const title = (i: number, extra?: ReactNode) => (
    <div className="s-detail-head"><div><h2>{i + 1}. {["코드 인계", "클라우드 SIL 실행", "AI 분석", "개발팀 수정", "재실행", "결론"][i]}</h2></div>{extra}</div>
  );

  if (index === 0) {
    const p = flow?.package;
    return (
      <>
        {title(0, <span className="s-pill success">끝남</span>)}
        <WhoWhat owner="dev" role={account.role} now={false}
          what={<>코드 패키지 <b>{p?.version ?? "v1"}</b>(커밋 <span className="mono">{p?.commit}</span>, 파일 {p?.files.length ?? 3}개)를 시나리오·seed와 함께 테스트팀에 보냈어요.</>}
          why="테스트팀이 개발팀과 똑같은 코드·장면을 클라우드 SIL에서 그대로 돌려 보게 하려고요."
          next="테스트팀이 클라우드 SIL에서 이 패키지를 실행해요." />
        {p && (
          <div className="s-grid2" style={{ marginTop: 14 }}>
            <div>
              <h3 className="s-sub">패키지 내용</h3>
              <dl className="s-dl wide">
                <dt>버전</dt><dd>{p.version} · {p.label}</dd>
                <dt>커밋</dt><dd className="mono">{p.commit}</dd>
                <dt>시나리오</dt><dd>{p.title} (<span className="mono">{p.scenario}</span>)</dd>
                <dt>파라미터</dt><dd className="mono">{p.parameter} = {p.parameter_value} · seed {p.seed}</dd>
                <dt>로컬 시뮬</dt><dd>{shortSim(p.simulators.local)} <span className="faint">({p.simulators.local})</span></dd>
                <dt>클라우드 SIL</dt><dd>{shortSim(p.simulators.sil)} <span className="faint">({p.simulators.sil})</span></dd>
                <dt>변경분</dt><dd className="muted">{p.diff_summary}</dd>
              </dl>
            </div>
            <div>
              <h3 className="s-sub">들어 있는 코드 (테스트 대상 소프트웨어)</h3>
              <table className="s-table boxed">
                <thead><tr><th>파일</th><th>해시</th><th>줄</th></tr></thead>
                <tbody>{p.files.map((f) => <tr key={f.path}><td className="mono">{f.path}</td><td className="mono">{f.sha}</td><td>{f.lines}</td></tr>)}</tbody>
              </table>
            </div>
          </div>
        )}
        {flow && flow.versions.length > 1 && <Versions flow={flow} />}
      </>
    );
  }

  if (index === 1) {
    const r = view.result;
    return (
      <>
        {title(1, <span className="s-pill success">끝남</span>)}
        <WhoWhat owner="test" role={account.role} now={false}
          what={<>클라우드 SIL({shortSim(r.sil.simulator)})에서 v1을 돌렸더니 <b className="danger-t">{r.sil.verdict === "FAIL" ? "FAIL — " + r.sil.contact_s + "초에 충돌" : r.sil.verdict}</b>. 같은 장면이 로컬(이상 조건)에서는 {r.local.verdict}예요.</>}
          why="실제 차에 가까운 조건(라이다 주기·노이즈·브레이크 지연·노면)에서도 안전한지 확인하려고요."
          next="AI가 자동으로 원인과 고칠 코드를 찾아 개발팀에 넘겨요." />
        <h3 className="s-sub">합격 기준(KPI) 판정</h3>
        <KpiTable rows={[{ label: "로컬 (이상 조건)", k: kpiOf(r.local) }, { label: "클라우드 SIL", k: kpiOf(r.sil) }]} />
        {flow && <Conditions flow={flow} />}
        <h3 className="s-sub">어떻게 부딪혔나 — 로컬 vs 클라우드 SIL (같은 타임라인)</h3>
        {base.length === 2 ? <Replay runs={base} marks={divergenceMarks(flow?.analyses[0])} videos={pairSlots(vids, "v1")} videoNote={videoNote(vids, r.sil.simulator, r.sil.contact_s)} /> : <p className="muted">재생 데이터를 불러오는 중…</p>}
      </>
    );
  }

  if (index === 2) {
    if (!flow || !last) {
      return (
        <>
          {title(2, <span className="s-pill accent">진행 중</span>)}
          <WhoWhat owner="ai" role={account.role} now
            what={s.state === "failed" ? "분석이 실패했어요. 전체 기록에서 마지막 단계를 확인해 주세요." : "조사 에이전트와 재현 에이전트가 증거를 모으고 실험하는 중이에요."}
            why="개발팀이 재현에 시간을 쓰지 않고 바로 고치게 하려고요." next="끝나면 개발팀에 알림이 가요." />
        </>
      );
    }
    return (
      <>
        {title(2, <span className="s-pill success">{flow.analyses.length}번 분석 · 마지막 {last.version}</span>)}
        <WhoWhat owner="ai" role={account.role} now={false}
          what={<>로컬과 SIL이 어디서 갈라지는지 찾고, 고칠 코드 줄을 짚고, 고친 코드를 미리 돌려 봤어요.</>}
          why="이상 조건 재실행도 여기서 자동으로 해요. 이상 조건 PASS + SIL FAIL이면 '시뮬레이터 탓'이 아니라 '코드가 현실 조건을 못 버팀'이에요."
          next="개발팀이 이 분석을 보고 코드를 고쳐 새 버전을 보내요." />
        <AnalysisView flow={flow} />
        <h3 className="s-sub">내 PC에서 직접 돌려 보기</h3>
        <LocalPackage capsuleKey={view.capsule_key} flow={flow} version={last.version} />
        <h3 className="s-sub">어디서 갈라졌나 — 로컬 vs 클라우드 SIL</h3>
        {base.length === 2 && <Replay runs={latestPair(flow, runs)} marks={divergenceMarks(last)} />}
      </>
    );
  }

  if (index === 3) return <FixStage view={view} runs={runs} vids={vids} account={account} onDone={onDone} now={nowIs(3)} />;
  if (index === 4) return <RerunStage view={view} runs={runs} vids={vids} account={account} onDone={onDone} now={nowIs(4)} />;

  // 6. 결론
  const ok = flow?.reruns.filter((r) => r.verdict === "PASS").at(-1);
  // A real CARLA run of the same code outranks the Python world's PASS: then the case is not fixed yet.
  const carla = flow ? vids?.versions[flow.current]?.sil_carla : undefined;
  const doubt = passed && ok?.source !== "carla_pc" && carla?.verdict === "FAIL";
  return (
    <>
      {title(5, doubt ? <span className="s-pill warning" data-testid="carla-doubt">Python 월드만 통과 · CARLA는 충돌</span> : passed ? <span className="s-pill success">통과</span> : <span className="s-pill neutral">아직</span>)}
      <WhoWhat owner="result" role={account.role} now={false}
        what={doubt
          ? <><b>{flow?.current}</b>은(는) 서버 재실행(Python 월드)에서는 PASS지만, 같은 코드를 실제 {carla!.simulator_label}에서 돌린 녹화는 <b>{carla!.contact_s}초에 충돌(FAIL)</b>이에요. 고쳐졌다고 보면 안 돼요.</>
          : passed ? <><b>{flow?.current}</b>이(가) 같은 장면·seed에서 <b>PASS</b>했어요. 케이스를 닫아도 돼요.</> : "재실행이 PASS면 통과, FAIL이면 AI 분석(3단계)으로 돌아가 다시 고쳐요."}
        why="같은 조건에서 고치기 전과 후를 비교해야 '고쳤다'고 말할 수 있어요. 실제 시뮬레이터 결과가 Python 월드보다 우선이에요."
        next={doubt ? "케이스를 닫지 말고 개발팀이 더 고쳐야 해요(가려진 차를 확정하는 로직 자체, 또는 제동 여유). CARLA 녹화는 아래 영상에서 볼 수 있어요." : passed ? (ok?.source === "carla_pc" ? "CARLA 재실행까지 확인했어요." : "원하면 테스트 PC의 CARLA로도 한 번 더 확인하세요(5단계의 CARLA 칸).") : "지금은 " + (flow ? flow.round + "번째 수정 라운드" : "분석") + " 중이에요."} />
      {flow && (
        <>
          <h3 className="s-sub">근거 요약</h3>
          <KpiTable rows={[
            { label: "v1 · 클라우드 SIL 원본", k: kpiOf(view.result.sil) },
            ...flow.reruns.map((r) => ({ label: r.version + " · " + (r.source === "carla_pc" ? "테스트 PC CARLA" : "서버 재실행 (SIL 조건)"), sub: shortSim(r.simulator) + " · " + r.by, k: r.kpi.sil })),
          ]} />
          <Versions flow={flow} />
          {passed && runs.length > 0 && (
            <>
              <h3 className="s-sub">고치기 전 vs 후 (같은 시뮬레이터, SIL 조건)</h3>
              <Replay runs={pick(runs, "v1-server-sil", flow.current + "-server-sil", flow.current + "-carla-sil")} videos={beforeAfterSlots(vids, flow.current)} videoNote={vids?.note} />
            </>
          )}
        </>
      )}
    </>
  );
}

function kpiOf(r: CapsuleView["result"]["sil"]): Kpi {
  return { verdict: r.verdict, collision: r.verdict === "FAIL", contact_s: r.contact_s, contact_speed_mps: r.contact_speed_mps, min_gap_m: r.min_gap_m, brake_request_s: r.brake_request_s, phantom_brake: false, simulator: r.simulator };
}

const NO_CARLA = (v: string) => v + " 코드로 돌린 CARLA 실행이 아직 없어요. CARLA 러너(지금은 테스트 PC)가 이 버전을 돌리면 녹화가 자동으로 올라와 여기에 붙어요.";

function noEsmini(vids: CaseVideos, v: string) {
  const r = vids.renderer;
  if (r.rendering.includes(v)) return "서버가 " + v + " 코드를 esmini로 돌리며 찍는 중이에요… (수십 초)";
  if (!r.available) return "이 서버에서는 esmini 자동 녹화를 못 해요: " + r.reason + ". (AWS 컨테이너에는 들어 있어요)";
  if (r.error) return "esmini 녹화가 실패했어요: " + r.error;
  return v + " 코드의 esmini 영상은 서버 재실행 뒤 자동으로 찍혀요.";
}

/** Local (esmini) next to cloud SIL for one version: CARLA when the runner filmed it, else the server's esmini SIL film. */
function pairSlots(vids: CaseVideos | null, v: string): VideoSlot[] | undefined {
  if (!vids) return undefined;
  const x = vids.versions[v];
  const sil = x?.sil_carla ?? x?.sil_esmini ?? null;
  return [
    { key: "local-" + v, title: "로컬 · esmini · 이상 조건 · " + v, entry: x?.local_esmini ?? null, missing: noEsmini(vids, v) },
    { key: "sil-" + v, title: "클라우드 SIL · " + (sil?.simulator_kind === "esmini" ? "esmini" : "CARLA") + " · SIL 조건 · " + v, entry: sil, missing: NO_CARLA(v) },
  ];
}

/** Before (v1) and after (v) under SIL conditions, on the same simulator: CARLA when both exist, else esmini. */
function beforeAfterSlots(vids: CaseVideos | null, v: string): VideoSlot[] | undefined {
  if (!vids) return undefined;
  const before = vids.versions.v1, after = vids.versions[v];
  const carla = !!after?.sil_carla || !after?.sil_esmini;
  const sim = carla ? "CARLA" : "esmini";
  const pick = (x?: VersionVideos) => (carla ? x?.sil_carla : x?.sil_esmini) ?? null;
  const why = (ver: string) => (carla ? NO_CARLA(ver) : noEsmini(vids, ver));
  return [
    { key: "before", title: "고치기 전 · v1 · " + sim + " SIL", entry: pick(before), missing: why("v1") },
    { key: "after", title: "고친 뒤 · " + v + " · " + sim + " SIL", entry: pick(after), missing: why(v) },
  ];
}

function videoNote(vids: CaseVideos | null, recorded: string, contact: number | null) {
  if (!vids) return undefined;
  const sil = vids.versions.v1?.sil_carla;
  const again = sil ? " CARLA 영상은 같은 장면·seed·코드를 " + sil.simulator_label + "에서 돌린 실행의 녹화예요(SIL 기록: " + shortSim(recorded) + (contact != null ? ", " + contact + "초 충돌" : "") + " / 영상: " + (sil.contact_s != null ? sil.contact_s + "초 충돌" : "통과") + ")." : "";
  return vids.note + again;
}

/** The Python-world pre-run, and the real CARLA run of the same code when the runner has one. */
function SuggestionPills({ s }: { s: Suggestion & { carla?: CarlaCheck } }) {
  return (
    <>
      {s.passes ? <span className="s-pill success">Python 월드에서 미리 돌려 보니 PASS</span> : <span className="s-pill danger">아직 FAIL</span>}
      {s.carla && (s.carla.verdict === "PASS"
        ? <span className="s-pill success" style={{ marginLeft: 6 }}>실제 CARLA 녹화도 PASS</span>
        : <span className="s-pill danger" style={{ marginLeft: 6 }} data-testid="carla-fail">실제 CARLA에서는 {s.carla.contact_s}초에 충돌</span>)}
    </>
  );
}

function latestPair(flow: Flow, runs: ReplayRun[]) {
  const v = flow.analyses.at(-1)?.version ?? "v1";
  const pair = pick(runs, v + "-server-local", v + "-server-sil");
  return pair.length === 2 ? pair : pick(runs, "local", "sil");
}

function Conditions({ flow }: { flow: Flow }) {
  const a = flow.analyses[0];
  if (!a?.conditions.length) return null;
  return (
    <>
      <h3 className="s-sub">로컬과 SIL의 조건 차이</h3>
      <table className="s-table boxed">
        <thead><tr><th>조건</th><th>로컬 (이상)</th><th>클라우드 SIL (현실)</th></tr></thead>
        <tbody>{a.conditions.map((c) => <tr key={c.key}><td>{c.label}</td><td className="mono">{c.local}</td><td className="mono">{c.sil}</td></tr>)}</tbody>
      </table>
    </>
  );
}

function AnalysisView({ flow, compact }: { flow: Flow; compact?: boolean }) {
  const [at, setAt] = useState(flow.analyses.length - 1);
  const a = flow.analyses[Math.min(at, flow.analyses.length - 1)];
  return (
    <div className="an">
      {flow.analyses.length > 1 && (
        <div className="an-tabs">
          {flow.analyses.map((x, i) => <button key={i} className={"s-btn small" + (i === at ? " primary" : "")} onClick={() => setAt(i)}>{x.version} 분석</button>)}
        </div>
      )}
      <div className="s-callout accent">
        <div className="faint">AI 분석 · {a.version} · 근거: {a.evidence_from} · {a.author}</div>
        <div className="an-head">{a.headline}</div>
        {a.narrative && <p style={{ margin: "6px 0 0" }}>{a.narrative}</p>}
      </div>
      <div className={compact ? "" : "s-grid2"} style={{ marginTop: 12 }}>
        <div>
          <h3 className="s-sub">무슨 일이 있었나</h3>
          <ul className="an-list">{a.timeline.map((l, i) => <li key={i}>{l}</li>)}</ul>
          <h3 className="s-sub">원인 분류</h3>
          <p style={{ margin: 0 }}><span className="s-pill warning">{a.cause.kind === "code_robustness" ? "코드 견고성 (현실 조건에 약함)" : a.cause.kind === "code_logic" ? "코드 로직" : a.cause.kind}</span> {a.cause.text}</p>
          {a.proofs.length > 0 && <><h3 className="s-sub">근거가 된 실험 (자동)</h3><ul className="an-list">{a.proofs.map((l, i) => <li key={i}>{l}</li>)}</ul></>}
        </div>
        <div>
          {a.suspect && (
            <>
              <h3 className="s-sub">의심되는 코드</h3>
              <p style={{ margin: 0 }}><span className="mono">{a.suspect.path}</span> · <b className="mono">{a.suspect.symbol}</b> · {a.suspect.lines.join(", ")}번째 줄</p>
            </>
          )}
          {a.suggestion && (
            <>
              <h3 className="s-sub">제안하는 변경 <SuggestionPills s={a.suggestion} /></h3>
              <p style={{ margin: "0 0 6px" }}>{a.suggestion.why}</p>
              <pre className="s-pre diff">{a.suggestion.patch.split("\n").map((l, i) => <span key={i} className={l.startsWith("+") && !l.startsWith("+++") ? "add" : l.startsWith("-") && !l.startsWith("---") ? "del" : ""}>{l + "\n"}</span>)}</pre>
              <p className="faint" style={{ margin: "6px 0 0" }}>{a.suggestion.verified}</p>
            </>
          )}
          {!compact && a.alternatives.length > 0 && (
            <>
              <h3 className="s-sub">같이 시험한 다른 변경</h3>
              <table className="s-table boxed">
                <thead><tr><th>변경</th><th>SIL 결과</th></tr></thead>
                <tbody>{a.alternatives.map((x, i) => <tr key={i}><td className="mono">{x.path.split("/").at(-1)} {x.name} → {x.to}</td><td><span className={"s-pill " + (x.passes ? "success" : "danger")}>{x.passes ? "PASS" : "FAIL"}</span> <span className="faint">{kpiText(x.sil)}</span></td></tr>)}</tbody>
              </table>
            </>
          )}
        </div>
      </div>
    </div>
  );
}

function Versions({ flow }: { flow: Flow }) {
  return (
    <>
      <h3 className="s-sub">버전 기록</h3>
      <table className="s-table boxed">
        <thead><tr><th>버전</th><th>누가 · 언제</th><th>무엇을 왜</th><th>바뀐 곳</th><th>재실행</th></tr></thead>
        <tbody>
          {flow.versions.map((v) => {
            const r = flow.reruns.filter((x) => x.version === v.version && x.id !== "v1-server").at(-1) ?? (v.version === "v1" ? undefined : undefined);
            return (
              <tr key={v.version}>
                <td><b>{v.version}</b><div className="faint mono">{v.commit}</div></td>
                <td>{v.by}<div className="faint">{formatTime(v.at)}</div></td>
                <td>{v.why}</td>
                <td className="mono faint">{v.changed.length ? v.changed.map((c) => c.path.split("/").at(-1) + ":" + c.lines.join(",")).join(" ") : "기준 버전"}</td>
                <td>{v.version === "v1" ? <span className="s-pill danger">SIL FAIL</span> : r ? <span className={"s-pill " + (r.verdict === "PASS" ? "success" : "danger")}>{r.verdict}</span> : <span className="faint">대기</span>}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
      {flow.versions.filter((v) => v.patch).map((v) => (
        <details key={v.version} style={{ marginTop: 6 }}>
          <summary className="faint">{v.version} 패치 보기</summary>
          <pre className="s-pre diff">{v.patch.split("\n").map((l, i) => <span key={i} className={l.startsWith("+") && !l.startsWith("+++") ? "add" : l.startsWith("-") && !l.startsWith("---") ? "del" : ""}>{l + "\n"}</span>)}</pre>
        </details>
      ))}
    </>
  );
}

function FixStage({ view, runs, vids, account, onDone, now }: { view: CapsuleView; runs: ReplayRun[]; vids: CaseVideos | null; account: Account; onDone: () => void; now: boolean }) {
  const flow = view.flow;
  const a = flow?.analyses.at(-1);
  const [files, setFiles] = useState<Record<string, string> | null>(null);
  const [edited, setEdited] = useState<Record<string, string>>({});
  const [path, setPath] = useState<string | null>(null);
  const [why, setWhy] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const version = flow?.current;

  useEffect(() => {
    if (!version) return;
    call<{ files: Record<string, string> }>("/v1/capsules/" + view.capsule_key + "/code").then((d) => { setFiles(d.files); setEdited({}); }).catch(() => undefined);
  }, [view.capsule_key, version]);

  const current = path ?? a?.suspect?.path ?? Object.keys(files ?? {})[0] ?? "";
  const source = edited[current] ?? files?.[current] ?? "";
  const editable = now && account.role === "dev";
  const dirty = Object.entries(edited).filter(([p, src]) => files && src !== files[p]);
  const changedHere = useMemo(() => {
    if (!files || !edited[current]) return [];
    const a1 = files[current].split("\n"), b1 = edited[current].split("\n");
    return b1.map((l, i) => (l !== a1[i] ? i + 1 : 0)).filter(Boolean);
  }, [files, edited, current]);

  if (!flow || !a) return <><div className="s-detail-head"><div><h2>4. 개발팀 수정</h2></div></div><p className="muted">AI 분석이 끝나면 열려요.</p></>;

  const applySuggestion = () => {
    const sug = a.suggestion;
    if (!sug || !files) return;
    setPath(sug.path);
    setEdited({ ...edited, [sug.path]: withConstant(edited[sug.path] ?? files[sug.path], sug.name, sug.to) });
    if (!why) setWhy(sug.path.split("/").at(-1) + " " + sug.name + " " + sug.from + " → " + sug.to + " (AI 제안)");
  };

  async function send() {
    setBusy(true); setError(null);
    try {
      await call("/v1/capsules/" + view.capsule_key + "/versions", { method: "POST", body: JSON.stringify({ by: account.name, why, files: Object.fromEntries(dirty) }) });
      onDone();
    } catch (e) { setError(e instanceof Error ? e.message : "보내지 못했어요"); } finally { setBusy(false); }
  }

  const next = "v" + (flow.versions.length + 1);
  const hl = current === a.suspect?.path ? a.suspect.lines : [];
  return (
    <>
      <div className="s-detail-head"><div><h2>4. 개발팀 수정</h2></div>{now ? <span className="s-pill accent">진행 중 · {flow.current} 기준</span> : <span className="s-pill success">끝남</span>}</div>
      <WhoWhat owner="dev" role={account.role} now={now}
        what={<>시뮬레이션을 보고 <span className="mono">{a.suspect?.path.split("/").at(-1)}</span> {a.suspect?.lines.join(", ")}번째 줄을 고친 다음 <b>새 버전 보내기</b>를 눌러요.</>}
        other={<>개발팀이 {flow.current} 기준으로 코드를 고치는 중이에요. 끝나면 <b>{next}</b>(바뀐 줄·이유·패치)이 테스트팀에 오고 알림이 가요.</>}
        why={a.headline}
        next={"테스트팀이 " + next + "로 같은 장면·seed를 다시 돌려요."} />

      <h3 className="s-sub">1) 시뮬레이션 — 어떻게 부딪혔나</h3>
      {runs.length > 0 && <Replay runs={latestPair(flow, runs)} marks={divergenceMarks(a)} videos={pairSlots(vids, a.version)} videoNote={vids?.note} />}

      <h3 className="s-sub">2) 코드 {editable ? "— 여기서 바로 고치거나, 내 .py·주피터 파일을 올려요" : "(읽기 전용)"}</h3>
      <UploadPanel view={view} flow={flow} account={account} editable={editable} onDone={onDone}
        onLoadEditor={(f) => { setEdited({ ...edited, ...f }); setPath(Object.keys(f)[0] ?? null); }} />
      <LocalPackage capsuleKey={view.capsule_key} flow={flow} version={a.version} withUpload />
      <div className="fx">
        <div className="fx-code">
          <div className="fx-tabs">
            {Object.keys(files ?? {}).map((p) => (
              <button key={p} className={"s-btn small" + (p === current ? " primary" : "")} onClick={() => setPath(p)}>
                {p.split("/").at(-1)}{edited[p] && files && edited[p] !== files[p] ? " ●" : ""}{p === a.suspect?.path ? " · 의심" : ""}
              </button>
            ))}
          </div>
          <div className="faint mono" style={{ margin: "4px 0" }}>{current}</div>
          {files ? <CodePane path={current} source={source} highlight={hl} changed={changedHere} editable={editable} onChange={(src) => setEdited({ ...edited, [current]: src })} /> : <p className="muted">코드를 불러오는 중…</p>}
          <p className="faint" style={{ margin: "4px 0 0" }}>노란 줄: AI가 의심하는 곳 · 초록 줄: 내가 고친 곳. 저장소 파일은 그대로 두고, 고친 내용은 케이스에 패치로 남아요.</p>
        </div>
        <div className="fx-side">
          <h3 className="s-sub" style={{ marginTop: 0 }}>3) AI 분석과 제안</h3>
          <AnalysisView flow={flow} compact />
          {editable && (
            <div className="fx-send">
              <button className="s-btn" onClick={applySuggestion} disabled={!a.suggestion}>AI 제안을 코드에 적용</button>
              <label className="faint" htmlFor="why">무엇을 왜 고쳤나요 (테스트팀이 봐요)</label>
              <input id="why" className="s-input" value={why} onChange={(e) => setWhy(e.target.value)} placeholder="예: 끼어드는 차를 더 일찍 경로 안 물체로 봄" />
              <button className="s-btn primary" data-testid="send-version" disabled={busy || !dirty.length || !why.trim()} onClick={send}>
                {busy ? "보내는 중…" : "새 버전 보내기 (" + next + " → 테스트팀)"}
              </button>
              {!dirty.length && <span className="faint">코드를 고치면 버튼이 켜져요.</span>}
              {error && <p className="s-error">{error}</p>}
            </div>
          )}
        </div>
      </div>
      {flow.versions.length > 1 && <Versions flow={flow} />}
    </>
  );
}

function RerunStage({ view, runs, vids, account, onDone, now }: { view: CapsuleView; runs: ReplayRun[]; vids: CaseVideos | null; account: Account; onDone: () => void; now: boolean }) {
  const flow = view.flow;
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  if (!flow) return null;
  const v = flow.current;
  const ver = flow.versions.at(-1)!;
  const mine = now && account.role === "test";
  const lastRun = flow.reruns.filter((r) => r.id !== "v1-server").at(-1);
  const shownVersion = now ? v : lastRun?.version;

  const beforeAfter = shownVersion ? pick(runs, "v1-server-sil", shownVersion + "-server-sil", shownVersion + "-carla-sil") : [];

  async function run() {
    setBusy(true); setError(null);
    try {
      await call("/v1/capsules/" + view.capsule_key + "/reruns", { method: "POST", body: JSON.stringify({ by: account.name }) });
      onDone();
    } catch (e) { setError(e instanceof Error ? e.message : "재실행하지 못했어요"); } finally { setBusy(false); }
  }

  async function downloadBundle() {
    const data = await call<unknown>("/v1/capsules/" + view.capsule_key + "/bundle");
    const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: "application/json" }));
    const link = document.createElement("a");
    link.href = url; link.download = flow!.carla.bundle; link.click();
    URL.revokeObjectURL(url);
  }

  async function upload(file: File | undefined) {
    if (!file) return;
    setError(null);
    if (file.name !== flow!.carla.file) {
      setError("파일 이름이 " + file.name + "예요. 이 단계에는 " + flow!.carla.file + "가 필요해요. 아래 명령으로 만든 파일을 올려 주세요.");
      return;
    }
    let body: unknown;
    try { body = JSON.parse(await file.text()); } catch { setError("JSON 파일이 아니에요. " + flow!.carla.file + "를 그대로 올려 주세요."); return; }
    setBusy(true);
    try {
      await call("/v1/capsules/" + view.capsule_key + "/reruns/carla?by=" + encodeURIComponent(account.name), { method: "POST", body: JSON.stringify(body) });
      onDone();
    } catch (e) { setError(e instanceof Error ? e.message : "올리지 못했어요"); } finally { setBusy(false); }
  }

  return (
    <>
      <div className="s-detail-head"><div><h2>5. 재실행</h2></div>{now ? <span className="s-pill warning">대기 · {v}</span> : lastRun ? <span className={"s-pill " + (lastRun.verdict === "PASS" ? "success" : "danger")}>{lastRun.version} {lastRun.verdict}</span> : <span className="s-pill neutral">아직</span>}</div>
      <WhoWhat owner="test" role={account.role} now={now}
        what={<><b>{v}로 재실행</b> 버튼 한 번이면 돼요. 서버가 {v} 코드로 같은 장면(<span className="mono">{view.scenario} · {view.parameter_value} · seed {view.seed}</span>)을 SIL 조건과 이상 조건으로 다시 돌려요.</>}
        other={<>테스트팀이 {v}를 재실행하는 중이에요. 결과(PASS/FAIL, 고치기 전과 후 비교 영상)가 오면 알림이 가요.</>}
        why={<>개발팀이 보낸 변경({ver.why})이 정말 충돌을 없앴는지 같은 조건에서 확인하려고요.</>}
        next="PASS면 결론(통과), FAIL이면 AI가 다시 분석해서 개발팀으로 돌아가요." />

      {now && (
        <div className="s-grid2" style={{ marginTop: 14 }}>
          <div className="s-callout accent">
            <div style={{ fontWeight: 600 }}>서버에서 재실행 (권장)</div>
            <p className="muted" style={{ margin: "4px 0 10px" }}>
              시뮬레이터: 서버의 {shortSim(flow.reruns[0]?.simulator ?? "python")} — fidelity의 같은 실행기에 SIL 조건(라이다 10 Hz, 노이즈 0.1 m, 브레이크 지연 0.15초, 마찰 0.8 g)을 넣어 돌려요. CARLA는 아니에요.
              비교를 위해 v1도 같은 시뮬레이터로 같이 돌려요.
            </p>
            {mine ? (
              <button className="s-btn primary" data-testid="rerun" disabled={busy} onClick={run}>{busy ? "돌리는 중…" : v + "로 재실행"}</button>
            ) : <span className="faint">테스트팀이 누르는 버튼이에요.</span>}
          </div>
          <div className="s-callout">
            <div style={{ fontWeight: 600 }}>CARLA로도 확인 (선택 · 테스트 PC)</div>
            <ol className="muted carla-steps">
              <li><button className="s-btn small" onClick={downloadBundle}>코드 묶음 받기</button> → <span className="mono">{flow.carla.bundle}</span></li>
              <li>CARLA 0.9.16을 켠 PC의 <span className="mono">pipeline</span> 폴더에서 (포트 2000):</li>
            </ol>
            <div className="s-pre">{flow.carla.command}</div>
            <p className="muted" style={{ margin: "6px 0" }}>3. 만들어진 <b className="mono">{flow.carla.file}</b>를 올려요. 저장소 파일은 바꾸지 않고 묶음의 코드로 돌려요. CARLA 실행은 자차 추적 카메라로 자동 녹화되고, 영상이 이 파일 안에 같이 들어가 올리면 저장소(AWS에서는 S3)에 저장돼요.</p>
            {mine && (
              <label className="s-btn" style={{ display: "inline-block" }}>
                {flow.carla.file} 올리기
                <input type="file" accept="application/json,.json" data-testid="upload" hidden disabled={busy} onChange={(e) => upload(e.target.files?.[0])} />
              </label>
            )}
          </div>
        </div>
      )}
      {error && <div className="s-callout" style={{ borderLeftColor: "var(--s-danger)", background: "var(--s-danger-bg)", marginTop: 10 }}><b>올리지 못했어요.</b> {error}</div>}
      {now && beforeAfter.length < 2 && vids && (
        <>
          <h3 className="s-sub">CARLA 영상 — 고치기 전(v1) vs {v}</h3>
          <SimVideos slots={beforeAfterSlots(vids, v)!} note={vids.note} />
        </>
      )}

      {flow.reruns.length > 0 && (
        <>
          <h3 className="s-sub">재실행 결과</h3>
          <KpiTable rows={flow.reruns.flatMap((r) => [
            { label: r.version + " · SIL 조건", sub: (r.source === "carla_pc" ? "테스트 PC · " : "서버 · ") + shortSim(r.simulator) + " · " + r.by, k: r.kpi.sil },
            ...(r.kpi.local ? [{ label: r.version + " · 이상 조건", sub: "서버 · " + shortSim(r.simulator), k: r.kpi.local }] : []),
          ])} />
        </>
      )}
      {beforeAfter.length >= 2 && (
        <>
          <h3 className="s-sub">고치기 전(v1) vs 후({shownVersion}) — 같은 시뮬레이터, 같은 장면·seed</h3>
          <Replay runs={beforeAfter} videos={beforeAfterSlots(vids, shownVersion!)} videoNote={vids?.note} />
        </>
      )}
    </>
  );
}


function diffLines(text: string) {
  return text.split("\n").map((l, i) => <span key={i} className={l.startsWith("+") && !l.startsWith("+++") ? "add" : l.startsWith("-") && !l.startsWith("---") ? "del" : ""}>{l + "\n"}</span>);
}

function uploadWhy(u: UploadResult, withSuggestion: boolean) {
  const parts = u.changed.flatMap((f) => f.constants.length ? f.constants.map((c) => c.name + " " + c.from + "→" + c.to) : f.symbols.map((x) => f.path.split("/").at(-1) + " " + x));
  const sug = u.analysis.suggestion;
  return ("업로드 " + u.filename + ": " + parts.join(", ") + (withSuggestion && sug ? " + " + sug.name + " " + sug.from + "→" + sug.to + " (AI 제안)" : "")).slice(0, 480);
}

/** Stage 4: the dev team uploads a .py or .ipynb; the server maps, diffs, runs and explains it. */
function UploadPanel({ view, flow, account, editable, onDone, onLoadEditor }: {
  view: CapsuleView; flow: Flow; account: Account; editable: boolean; onDone: () => void; onLoadEditor: (files: Record<string, string>) => void;
}) {
  const last = flow.uploads?.filter((u) => u.version === flow.current).at(-1) ?? null;
  const [res, setRes] = useState<UploadResult | null>(last);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const next = "v" + (flow.versions.length + 1);

  async function pickFile(file: File | undefined) {
    if (!file) return;
    setError(null);
    const ext = file.name.includes(".") ? "." + file.name.split(".").at(-1)!.toLowerCase() : "확장자 없음";
    if (ext !== ".py" && ext !== ".ipynb") {
      setError("지원하지 않는 파일 형식이에요(" + ext + "). 파이썬 파일(.py)이나 주피터 노트북(.ipynb)만 올릴 수 있어요.");
      return;
    }
    setBusy("analyse");
    try {
      const content = await file.text();
      const out = await call<UploadResult>("/v1/capsules/" + view.capsule_key + "/uploads", { method: "POST", body: JSON.stringify({ by: account.name, filename: file.name, content }) });
      setRes(out);
    } catch (e) { setError(e instanceof Error ? e.message : "올리지 못했어요"); } finally { setBusy(null); }
  }

  async function send(files: Record<string, string>, why: string, source: string) {
    setBusy("send"); setError(null);
    try {
      await call("/v1/capsules/" + view.capsule_key + "/versions", { method: "POST", body: JSON.stringify({ by: account.name, why, files, source }) });
      onDone();
    } catch (e) { setError(e instanceof Error ? e.message : "보내지 못했어요"); } finally { setBusy(null); }
  }

  const a = res?.analysis;
  return (
    <div className="up" data-testid="upload-panel">
      <div className="up-drop">
        <b>내 코드 파일 올리기</b>
        <span className="faint">.py 파일이나 주피터 노트북(.ipynb, 코드 셀만 읽어요). 함수·클래스·상수 이름으로 패키지 파일(stack.py · planning.py · control.py)에 맞춰 넣고, 지금 {flow.current}와 비교해 미리 돌려 봐요.</span>
        <span className="s-spacer" />
        {editable ? (
          <label className="s-btn primary" style={{ display: "inline-block" }}>
            {busy === "analyse" ? "올린 코드 분석 중…" : "파일 선택 (.py / .ipynb)"}
            <input type="file" accept=".py,.ipynb,text/x-python,application/x-ipynb+json" data-testid="code-upload" hidden disabled={!!busy} onChange={(e) => { pickFile(e.target.files?.[0]); e.target.value = ""; }} />
          </label>
        ) : <span className="faint">개발팀 차례에 올릴 수 있어요.</span>}
      </div>
      {error && <div className="up-err" data-testid="upload-error"><b>올리지 못했어요.</b> {error}</div>}
      {res && a && (
        <div data-testid="upload-result" style={{ marginTop: 12 }}>
          <div className="s-callout accent">
            <div className="faint">AI 분석 · 올린 코드 기준 · <span className="mono">{res.filename}</span>{res.kind === "ipynb" ? " (코드 셀 " + res.cells.join(", ") + ")" : ""} · {a.author}</div>
            <div className="an-head">{a.headline}</div>
          </div>
          <div className="s-grid2" style={{ marginTop: 12 }}>
            <div>
              <h3 className="s-sub">어떻게 읽었나</h3>
              <ul className="an-list">{a.summary.map((l, i) => <li key={i}>{l}</li>)}</ul>
              <h3 className="s-sub">바뀐 코드 (지금 {res.version} 대비)</h3>
              {res.changed.map((f) => <pre key={f.path} className="s-pre diff">{diffLines(f.diff)}</pre>)}
            </div>
            <div>
              <h3 className="s-sub">미리 돌려본 결과 (같은 장면·seed, 서버 Python 월드)</h3>
              <KpiTable rows={[
                ...(res.kpi.current.sil ? [{ label: "지금 " + res.version + " · SIL 조건", k: res.kpi.current.sil }] : []),
                { label: "올린 코드 · SIL 조건", k: res.kpi.upload.sil },
                { label: "올린 코드 · 이상 조건", k: res.kpi.upload.local },
              ]} />
              <h3 className="s-sub">왜 늦게 브레이크를 밟나 — 올린 코드에서</h3>
              <ul className="an-list">{a.explain.map((l, i) => <li key={i}>{l}</li>)}</ul>
              {a.suggestion && (
                <>
                  <h3 className="s-sub">올린 코드에 더할 변경 <SuggestionPills s={a.suggestion} /></h3>
                  <p style={{ margin: "0 0 6px" }}>{a.suggestion.why}</p>
                  <pre className="s-pre diff">{diffLines(a.suggestion.patch)}</pre>
                  <p className="faint" style={{ margin: "6px 0 0" }}>{a.suggestion.verified}</p>
                </>
              )}
            </div>
          </div>
          <h3 className="s-sub">이 코드의 실제 시뮬레이터 영상</h3>
          {res.videos.sil || res.videos.local ? (
            <SimVideos slots={[
              { key: "u-local", title: "로컬 · esmini · 올린 코드", entry: res.videos.local, missing: "이 코드로 녹화한 esmini 영상이 없어요." },
              { key: "u-sil", title: "SIL · CARLA · 올린 코드", entry: res.videos.sil, missing: "이 코드로 녹화한 CARLA 영상이 없어요." },
            ]} note="올린 코드와 글자 하나까지 같은 코드로 녹화해 둔 영상이 있어서 붙였어요." />
          ) : <p className="faint" style={{ margin: 0 }}>올린 코드와 똑같은 코드로 녹화한 CARLA·esmini 영상은 아직 없어요. 새 버전으로 보내면 서버 재실행 뒤 esmini 영상이 자동으로 찍히고, 테스트 PC의 CARLA 재실행도 영상을 자동으로 같이 올려요.</p>}
          {editable && (
            <div className="up-actions">
              <button className="s-btn primary" data-testid="send-upload" disabled={!!busy} onClick={() => send(res.files, uploadWhy(res, false), "upload:" + res.filename)}>
                {busy === "send" ? "보내는 중…" : "올린 코드 그대로 새 버전 보내기 (" + next + " → 테스트팀)"}
              </button>
              {a.suggestion && (
                <button className="s-btn" data-testid="send-upload-suggestion" disabled={!!busy} onClick={() => send(a.suggestion!.files, uploadWhy(res, true), "upload:" + res.filename + "+ai")}>
                  AI 제안까지 적용해서 보내기
                </button>
              )}
              <button className="s-btn" disabled={!!busy} onClick={() => onLoadEditor(res.files)}>편집기에 불러와서 더 고치기</button>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

