"use client";

import { useCallback, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { SCENARIO_TITLE, call, formatTime } from "../lib/handoff";
import { ResultDetails, type LocalPackageData, type ResultDetailsData } from "./ResultDetails";

/** The CARLA job queue (handoff.carla_jobs): runner status, jobs, and each real CARLA result. */
export type CarlaResult = { verdict: "PASS" | "FAIL"; contact_s: number | null; contact_speed_mps: number | null; min_gap_m: number | null; min_ttc_s: number | null; brake_request_s: number | null; ticks: number };
export type CarlaJob = {
  id: string; origin: "handover" | "version"; capsule_key: string | null; version: string | null; by: string; scenario: string; value: number | null; seed: number;
  code_sha: string; state: "queued" | "running" | "done" | "failed"; state_label: string; progress: number; message: string; runner_id: string | null;
  created_at: string; claimed_at: string | null; finished_at: string | null; total_s: number | null; filename: string | null; kind: string | null;
  changed: { path: string; constants: { name: string; from: string; to: string }[] }[]; predicted: { verdict: string; contact_s: number | null; min_gap_m: number | null } | null;
  baseline: boolean; result: CarlaResult | null; analysis: string[]; video: { id: string; url: string; simulator_label: string; duration_s: number } | null;
  log: { at: string; who: string; text: string }[]; case_key: string | null; case_note: string | null; wall_s: number | null; server_version: string | null; town: string | null;
  xsim_key?: string | null; title?: string | null; details?: ResultDetailsData | null; local_package?: LocalPackageData | null;
};
export type CarlaStatus = {
  label: string; token_configured: boolean; online: boolean; queued: number; jobs: CarlaJob[];
  runner: { id: string; name: string; info: Record<string, string | boolean>; job_id: string | null; last_seen: string; age_s: number; online: boolean } | null;
};

export function useCarlaStatus(capsuleKey?: string, everyMs = 2000) {
  const [status, setStatus] = useState<CarlaStatus | null>(null);
  const load = useCallback(() => {
    call<CarlaStatus>("/v1/carla/status" + (capsuleKey ? "?capsule_key=" + capsuleKey : "")).then(setStatus).catch(() => undefined);
  }, [capsuleKey]);
  useEffect(() => {
    load();
    const timer = window.setInterval(load, everyMs);
    return () => window.clearInterval(timer);
  }, [load, everyMs]);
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
      {jobs.length === 0 && <p className="s-empty" style={{ margin: "10px 0 0" }}>아직 CARLA 작업이 없어요. 개발팀이 코드를 인계하면 여기서 자동으로 돌아요.</p>}
      {jobs.map((j, i) => <JobCard key={j.id} job={j} open={i === 0} onChange={reload} />)}
    </div>
  );
}

function verdictText(r: CarlaResult) {
  return r.verdict === "FAIL" ? "FAIL · " + r.contact_s + "초 충돌" : "PASS · 최소 간격 " + r.min_gap_m + " m";
}

export function JobCard({ job, open, onChange }: { job: CarlaJob; open?: boolean; onChange?: () => void }) {
  const router = useRouter();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const r = job.result;
  const what = job.origin === "version" ? job.capsule_key + " · " + job.version : "코드 인계 · " + (job.filename ?? "코드");
  const changes = job.changed.flatMap((c) => c.constants.map((k) => k.name + " " + k.from + " → " + k.to));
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
  return (
    <details className={"cr-job " + job.state} open={open} data-testid={"carla-job-" + job.state}>
      <summary>
        <span className={"s-pill " + TONE[job.state]}>{job.state_label}{job.state === "running" ? " " + Math.round(job.progress * 100) + "%" : ""}</span>
        <b>{job.title ?? SCENARIO_TITLE[job.scenario] ?? job.scenario}</b>
        <span className="mono faint">{what}</span>
        {r && <span className={"s-pill " + (r.verdict === "PASS" ? "success" : "danger")}>{verdictText(r)}</span>}
        <span className="faint">{job.by} · {formatTime(job.created_at)}{job.total_s != null ? " · 인계→결과 " + job.total_s + "초" : ""}</span>
      </summary>
      <div className="cr-body">
        {(job.state === "running" || job.state === "queued") && (
          <div className="cr-progress"><div style={{ width: Math.max(2, job.progress * 100) + "%" }} /></div>
        )}
        <p className={job.state === "failed" ? "s-error" : "muted"} style={{ margin: "6px 0" }}>{job.message}</p>
        {changes.length > 0 && <p className="faint" style={{ margin: "0 0 6px" }}>바뀐 코드: <span className="mono">{changes.join(", ")}</span> · 코드 {job.code_sha}</p>}
        {job.baseline && job.origin === "handover" && <p className="faint" style={{ margin: "0 0 6px" }}>저장소 기준 코드(v1)와 같은 코드 · 코드 {job.code_sha}</p>}
        {r && job.video && (
          <div className="cr-result">
            <div className="cr-video">
              <video src={job.video.url} controls muted playsInline autoPlay preload="auto" className="sv-video" data-testid="carla-job-video" />
              <div className="faint">실제 CARLA 녹화 · {job.video.simulator_label} · 자차 추적 카메라 · {job.video.duration_s}초{job.wall_s != null ? " · 실행 " + job.wall_s + "초" : ""}</div>
            </div>
            <div>
              <div className="cr-kpis">
                <div><p>판정</p><b className={r.verdict === "PASS" ? "ok" : "bad"}>{r.verdict}</b></div>
                <div><p>충돌 시각</p><b>{r.contact_s != null ? r.contact_s + "초" : "없음"}</b></div>
                <div><p>최소 간격</p><b>{r.min_gap_m != null ? r.min_gap_m + " m" : "-"}</b></div>
                <div><p>최소 TTC</p><b>{r.min_ttc_s != null ? r.min_ttc_s + "초" : "-"}</b></div>
                <div><p>제동 요청</p><b>{r.brake_request_s != null ? r.brake_request_s + "초" : "-"}</b></div>
              </div>
              <h4 style={{ margin: "10px 0 4px" }}>분석 로그</h4>
              <ul className="cr-analysis">{job.analysis.map((line, i) => <li key={i}>{line}</li>)}</ul>
              {job.case_note && <p className="faint">{job.case_note}</p>}
              {job.case_key ? (
                <button className="s-btn small" onClick={() => router.push("/cases/" + job.case_key)}>케이스 보기 ({job.case_key})</button>
              ) : r.verdict === "FAIL" && job.origin === "handover" && job.baseline && !job.details ? (
                <button className="s-btn primary small" data-testid="carla-open-case" disabled={busy} onClick={openCase}>{busy ? "여는 중…" : "케이스로 열기 (AI 분석 → 개발팀)"}</button>
              ) : null}
              {error && <p className="s-error">{error}</p>}
            </div>
          </div>
        )}
        {r && job.details && <ResultDetails jobId={job.id} details={job.details} pkg={job.local_package} failed={r.verdict === "FAIL"} onChange={onChange} />}
        <details className="cr-log">
          <summary>실행 로그 ({job.log.length}줄)</summary>
          <pre className="s-pre">{job.log.map((l) => formatTime(l.at) + "  [" + (l.who === "runner" ? "실행기" : "서버") + "] " + l.text).join("\n")}</pre>
        </details>
      </div>
    </details>
  );
}
