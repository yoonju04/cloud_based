"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { Shell } from "../../../components/Shell";
import { jobName, jobSource, verdictText, type CarlaJob } from "../../../components/CarlaRunner";
import { ResultDetails } from "../../../components/ResultDetails";
import { HOME, type Account } from "../../../lib/account";
import { call, formatTime } from "../../../lib/handoff";

/** One page per CARLA job, for any uploaded scenario: the verdict, the video, the AI analysis and the repeats table. */
export default function JobResultPage() {
  const { id } = useParams<{ id: string }>();
  return (
    <Shell crumbs={<>Projects / NewEra-ADS / <b>CARLA 결과</b></>}>
      {(account) => <JobResult id={id} account={account} />}
    </Shell>
  );
}

const TONE: Record<CarlaJob["state"], string> = { queued: "neutral", running: "accent", done: "success", failed: "danger" };

function JobResult({ id, account }: { id: string; account: Account }) {
  const router = useRouter();
  const [job, setJob] = useState<CarlaJob | null>(null);
  const [missing, setMissing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => {
    call<CarlaJob>("/v1/carla/jobs/" + id).then((j) => { setJob(j); setMissing(false); }).catch((e: Error) => { if (/없는 작업|404/.test(e.message)) setMissing(true); });
  }, [id]);
  const live = !job || job.state === "queued" || job.state === "running";
  useEffect(() => {
    load();
    if (!live) return;
    const timer = window.setInterval(load, 2000);
    return () => window.clearInterval(timer);
  }, [load, live]);

  const back = HOME[account.role];
  const backLabel = account.role === "test" ? "← 테스트팀 작업함" : "← 개발팀 작업함";
  if (missing) return <><p><Link href={back}>{backLabel}</Link></p><p className="s-empty" data-testid="job-missing">없는 작업이에요. 작업이 지워졌을 수 있어요.</p></>;
  if (!job) return <><p><Link href={back}>{backLabel}</Link></p><p className="faint">불러오는 중…</p></>;

  const r = job.result;
  const changes = job.changed.flatMap((c) => c.constants.map((k) => k.name + " " + k.from + " → " + k.to));
  async function openCase() {
    setBusy(true);
    setError(null);
    try {
      const got = await call<{ capsule_key: string }>("/v1/carla/jobs/" + id + "/case", { method: "POST" });
      router.push("/cases/" + got.capsule_key);
    } catch (e) {
      setError(e instanceof Error ? e.message : "케이스를 열지 못했어요");
      setBusy(false);
    }
  }
  const canOpenCase = !!r && !job.case_key && r.verdict === "FAIL" && job.origin === "handover" && job.baseline;
  // Only the facts the server has: nothing is invented for a job that lacks them.
  const facts: [string, string][] = ([
    ["시나리오", job.scenario], ["장면 seed", String(job.seed)], ["코드", job.code_sha], ["실행기", job.runner_id ?? ""],
    ["CARLA 서버", job.server_version ?? ""], ["맵", job.town ?? ""], ["실행 시간", job.wall_s != null ? job.wall_s + "초" : ""],
    ["인계→결과", job.total_s != null ? job.total_s + "초" : ""], ["작업 번호", job.id],
  ] as [string, string][]).filter(([, v]) => v && v !== "undefined");

  return (
    <>
      <p style={{ margin: "0 0 8px" }}><Link href={back} data-testid="job-back">{backLabel}</Link></p>
      <div className="jr-head" data-testid="job-head">
        <div>
          <h1 style={{ margin: 0 }}>{jobName(job)}</h1>
          <div className="faint mono">{jobSource(job)}</div>
          <div className="faint">{job.by} · {formatTime(job.created_at)}</div>
        </div>
        <div className="jr-verdict">
          <span className={"s-pill " + TONE[job.state]}>{job.state_label}{job.state === "running" ? " " + Math.round(job.progress * 100) + "%" : ""}</span>
          {r && <span className={"s-pill " + (r.verdict === "PASS" ? "success" : "danger")} data-testid="job-verdict">{verdictText(r)}</span>}
        </div>
      </div>

      {(job.state === "running" || job.state === "queued") && <div className="cr-progress"><div style={{ width: Math.max(2, job.progress * 100) + "%" }} /></div>}
      <p className={job.state === "failed" ? "s-error" : "muted"} style={{ margin: "8px 0" }}>{job.message}</p>
      {changes.length > 0 && <p className="faint" style={{ margin: "0 0 6px" }}>바뀐 코드: <span className="mono">{changes.join(", ")}</span> · 코드 {job.code_sha}</p>}
      {job.baseline && job.origin === "handover" && <p className="faint" style={{ margin: "0 0 6px" }}>저장소 기준 코드(v1)와 같은 코드 · 코드 {job.code_sha}</p>}

      {r && (
        <div className="s-card" data-testid="job-result">
          <div className="cr-kpis">
            <div><p>판정</p><b className={r.verdict === "PASS" ? "ok" : "bad"}>{r.verdict}</b></div>
            <div><p>충돌 시각</p><b>{r.contact_s != null ? r.contact_s + "초" : "없음"}</b></div>
            <div><p>최소 간격</p><b>{r.min_gap_m != null ? r.min_gap_m + " m" : "-"}</b></div>
            <div><p>최소 TTC</p><b>{r.min_ttc_s != null ? r.min_ttc_s + "초" : "-"}</b></div>
            <div><p>제동 요청</p><b>{r.brake_request_s != null ? r.brake_request_s + "초" : "-"}</b></div>
          </div>
        </div>
      )}

      {r && job.video && (
        <div className="s-card" data-testid="job-video-card">
          <h2 style={{ marginTop: 0 }}>CARLA 영상</h2>
          <video src={job.video.url} controls muted playsInline autoPlay preload="auto" className="sv-video jr-video" data-testid="carla-job-video" />
          <div className="faint" style={{ marginTop: 6 }}>실제 CARLA 녹화 · {job.video.simulator_label} · 자차 추적 카메라 · {job.video.duration_s}초{job.wall_s != null ? " · 실행 " + job.wall_s + "초" : ""}</div>
        </div>
      )}

      {r && job.analysis.length > 0 && (
        <div className="s-card" data-testid="job-analysis">
          <h2 style={{ marginTop: 0 }}>분석</h2>
          <ul className="cr-analysis">{job.analysis.map((line, i) => <li key={i}>{line}</li>)}</ul>
        </div>
      )}

      {r && job.details && (job.details.fail_reason || job.details.metrics.length > 0 || job.details.repeats) && (
        <div className="s-card" data-testid="job-details">
          <h2 style={{ marginTop: 0 }}>{job.details.repeats ? "실행 상세 · 반복 실행" : "실행 상세"}</h2>
          <ResultDetails details={job.details} />
        </div>
      )}

      {(canOpenCase || job.case_key || job.case_note) && (
        <div className="s-card" data-testid="job-case">
          {job.case_note && <p className="faint" style={{ marginTop: 0 }}>{job.case_note}</p>}
          {job.case_key && <Link className="s-btn small" href={"/cases/" + job.case_key}>케이스 보기 ({job.case_key})</Link>}
          {canOpenCase && <button className="s-btn primary small" data-testid="carla-open-case" disabled={busy} onClick={openCase}>{busy ? "여는 중…" : "케이스로 열기 (AI 분석 → 개발팀)"}</button>}
          {error && <p className="s-error">{error}</p>}
        </div>
      )}

      <div className="s-card" data-testid="job-facts">
        <h2 style={{ marginTop: 0 }}>실행 정보</h2>
        <dl className="jr-facts">{facts.map(([k, v]) => <div key={k}><dt>{k}</dt><dd className="mono">{v}</dd></div>)}</dl>
        <details className="cr-log">
          <summary>실행 로그 ({job.log.length}줄)</summary>
          <pre className="s-pre">{job.log.map((l) => formatTime(l.at) + "  [" + (l.who === "runner" ? "실행기" : "서버") + "] " + l.text).join("\n")}</pre>
        </details>
      </div>
    </>
  );
}
