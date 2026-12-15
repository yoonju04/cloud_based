"use client";

import { useCallback, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import Link from "next/link";
import { SCENARIO_TITLE, call, formatTime } from "../lib/handoff";
import type { ResultDetailsData } from "./ResultDetails";

/** The CARLA job queue (handoff.carla_jobs): runner status, jobs, and each real CARLA result. */
export type CarlaResult = { verdict: "PASS" | "FAIL"; contact_s: number | null; contact_speed_mps: number | null; min_gap_m: number | null; min_ttc_s: number | null; brake_request_s: number | null; ticks: number };
export type CarlaJob = {
  id: string; origin: "handover" | "version" | "capsule_run" | "sweep"; capsule_key: string | null; version: string | null; by: string; scenario: string; value: number | null; seed: number;
  code_sha: string; state: "queued" | "running" | "done" | "failed"; state_label: string; progress: number; message: string; runner_id: string | null;
  created_at: string; claimed_at: string | null; finished_at: string | null; total_s: number | null; filename: string | null; kind: string | null;
  changed: { path: string; constants: { name: string; from: string; to: string }[] }[]; predicted: { verdict: string; contact_s: number | null; min_gap_m: number | null } | null;
  baseline: boolean; result: CarlaResult | null; analysis: string[]; video: JobVideo | null;
  log: { at: string; who: string; text: string }[]; case_key: string | null; case_note: string | null; wall_s: number | null; server_version: string | null; town: string | null;
  xsim_key?: string | null; title?: string | null; details?: ResultDetailsData | null;
  local_video?: JobVideo | null;
};
/** A job's recording as the job keeps it (pipeline/handoff/carla_jobs.py _video_brief). Older jobs have only id/url/label/duration. */
export type JobVideo = {
  id?: string; url?: string; simulator?: string; simulator_label?: string; duration_s?: number; t0?: number; object_key?: string; verdict?: string | null;
  contact_s?: number | null; min_gap_m?: number | null; brake_request_s?: number | null; level?: string; settings_label?: string; how?: string; source_label?: string; error?: string;
};
export type CarlaStatus = {
  label: string; token_configured: boolean; online: boolean; queued: number; jobs: CarlaJob[];
  runner: { id: string; name: string; info: Record<string, string | boolean>; job_id: string | null; last_seen: string; age_s: number; online: boolean } | null;
};

export function useCarlaStatus(capsuleKey?: string, everyMs = 2000, origin?: string, enabled = true) {
  const [status, setStatus] = useState<CarlaStatus | null>(null);
  const load = useCallback(() => {
    const q = [capsuleKey ? "capsule_key=" + capsuleKey : "", origin ? "origin=" + origin + "&limit=40" : ""].filter(Boolean).join("&");
    call<CarlaStatus>("/v1/carla/status" + (q ? "?" + q : "")).then(setStatus).catch(() => undefined);
  }, [capsuleKey, origin]);
  useEffect(() => {
    if (!enabled) return;
    load();
    const timer = window.setInterval(load, everyMs);
    return () => window.clearInterval(timer);
  }, [load, everyMs, enabled]);
  return { status, reload: load };
}

const TONE: Record<CarlaJob["state"], string> = { queued: "neutral", running: "accent", done: "success", failed: "danger" };

export function RunnerBadge({ status }: { status: CarlaStatus | null }) {
  if (!status) return <span className="s-pill neutral">확인 중…</span>;
  const r = status.runner;
  if (status.online && r) return <span className="s-pill success" data-testid="runner-online">● 연결됨 · {r.name}{r.info?.gpu ? " · " + r.info.gpu : ""}</span>;
  return <span className="s-pill danger" data-testid="runner-offline">● 오프라인{r ? " · 마지막 신호 " + Math.round(r.age_s) + "초 전" : " · 아직 연결된 적 없음"}</span>;
}

export function CarlaRunnerPanel({ capsuleKey, title }: { capsuleKey?: string; title?: string }) {
  const { status, reload } = useCarlaStatus(capsuleKey);
  const jobs = status?.jobs ?? [];
  const [showSweeps, setShowSweeps] = useState(false);
  const sweeps = useCarlaStatus(capsuleKey, 4000, "sweep", showSweeps);
  return (
    <div className="s-card cr" data-testid="carla-runner">
      <div className="cr-head">
        <div>
          <h2 style={{ margin: 0 }}>{title ?? "클라우드 SIL (CARLA) 실행기"}</h2>
          <div className="faint">{status?.label ?? "CARLA 실행기: 사내 PC (GPU) · AWS GPU 서버 승인 후 이전 예정"}</div>
        </div>
        <div style={{ textAlign: "right" }}>
          <RunnerBadge status={status} />
          <div className="faint" style={{ marginTop: 4 }}>대기 {status?.queued ?? 0}건 · 2초마다 새로고침</div>
        </div>
      </div>
      {status && !status.token_configured && <p className="faint" style={{ margin: "8px 0 0" }}>이 서버에는 실행기 토큰이 설정되지 않아서 실행기가 연결할 수 없어요.</p>}
      {jobs.length === 0 && <p className="s-empty" style={{ margin: "10px 0 0" }}>아직 CARLA 작업이 없어요. 개발팀이 코드를 인계하면 여기서 자동으로 돌아요. 결과(영상·AI 분석)는 ‘결과 보기’에서 따로 열려요.</p>}
      {jobs.length > 0 && <JobTable jobs={jobs} onChange={reload} />}
      <div style={{ marginTop: 10 }}>
        <button className="s-btn small" onClick={() => setShowSweeps(!showSweeps)} data-testid="show-sweep-jobs">{showSweeps ? "경계 찾기 실행 숨기기" : "경계 찾기 실행 보기"}</button>
        <span className="faint" style={{ marginLeft: 8 }}>경계 찾기의 점마다 도는 CARLA 실행은 위 목록에 섞이지 않고 여기서 따로 봐요</span>
      </div>
      {showSweeps && (sweeps.status?.jobs.length ? <JobTable jobs={sweeps.status.jobs} onChange={sweeps.reload} /> : <p className="faint" style={{ margin: "8px 0 0" }}>경계 찾기 실행이 없어요.</p>)}
    </div>
  );
}

export function verdictText(r: CarlaResult) {
  return r.verdict === "FAIL" ? "FAIL · " + r.contact_s + "초 충돌" : "PASS · 최소 간격 " + r.min_gap_m + " m";
}

export const jobName = (job: CarlaJob) => job.title ?? SCENARIO_TITLE[job.scenario] ?? job.scenario;
export const jobSource = (job: CarlaJob) => (job.origin === "version" ? job.capsule_key + " · " + job.version : job.origin === "capsule_run" ? job.capsule_key + " · " + job.version + " · 개발팀 캡슐 실행" : job.origin === "sweep" ? job.capsule_key + " · 경계 탐색 · " + (job.filename ?? "") : "코드 인계 · " + (job.filename ?? "코드"));

/** The work area only lists jobs compactly; the video, AI analysis and repeats are on the job's own page (/jobs/<id>). */
export function JobTable({ jobs, onChange }: { jobs: CarlaJob[]; onChange?: () => void }) {
  return (
    <table className="s-table cr-table" data-testid="carla-jobs">
      <thead><tr><th>시나리오 · 파일</th><th>올린 사람 · 시각</th><th>상태</th><th>판정</th><th>한 줄 메시지</th><th /></tr></thead>
      <tbody>{jobs.map((j) => <JobRow key={j.id} job={j} onChange={onChange} />)}</tbody>
    </table>
  );
}

export function JobRow({ job, onChange }: { job: CarlaJob; onChange?: () => void }) {
  const router = useRouter();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const r = job.result;
  async function openCase() {
    setBusy(true);
    setError(null);
    try {
      const got = await call<{ capsule_key: string }>("/v1/carla/jobs/" + job.id + "/case", { method: "POST" });
      onChange?.();
      router.push("/cases/" + got.capsule_key);
    } catch (e) {
      setError(e instanceof Error ? e.message : "케이스를 열지 못했어요");
      setBusy(false);
    }
  }
  const canOpenCase = !!r && !job.case_key && r.verdict === "FAIL" && job.origin === "handover" && job.baseline;
  return (
    <tr className={"cr-row " + job.state} data-testid={"carla-job-" + job.state}>
      <td><div>{jobName(job)}</div><div className="faint mono">{jobSource(job)}</div></td>
      <td className="faint">{job.by}<div>{formatTime(job.created_at)}</div></td>
      <td>
        <span className={"s-pill " + TONE[job.state]}>{job.state_label}{job.state === "running" ? " " + Math.round(job.progress * 100) + "%" : ""}</span>
        {(job.state === "running" || job.state === "queued") && <div className="cr-progress mini"><div style={{ width: Math.max(2, job.progress * 100) + "%" }} /></div>}
      </td>
      <td>{r ? <span className={"s-pill " + (r.verdict === "PASS" ? "success" : "danger")}>{verdictText(r)}</span> : <span className="faint">-</span>}</td>
      <td className={"cr-msg " + (job.state === "failed" ? "s-error" : "muted")} title={job.message}><div className="cr-clamp">{job.message}</div>{error && <div className="s-error">{error}</div>}</td>
      <td className="cr-actions">
        <Link className="s-btn small" href={"/jobs/" + job.id} data-testid="job-result-link">결과 보기</Link>
        {job.case_key && <Link className="s-btn small" href={"/cases/" + job.case_key}>케이스 보기</Link>}
        {canOpenCase && <button className="s-btn primary small" data-testid="carla-open-case" disabled={busy} onClick={openCase}>{busy ? "여는 중…" : "케이스로 열기"}</button>}
      </td>
    </tr>
  );
}
