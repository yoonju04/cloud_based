"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { Shell } from "../../../components/Shell";
import { jobName, jobSource, verdictText, type CarlaJob, type JobVideo } from "../../../components/CarlaRunner";
import { SimVideos, type VideoSlot } from "../../../components/SimVideos";
import { ResultDetails } from "../../../components/ResultDetails";
import { HOME, type Account } from "../../../lib/account";
import { call, formatTime, type VideoEntry } from "../../../lib/handoff";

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
  // The test team sees results, not what the dev team changed in the code (only the dev team reads the change).
  const isDev = account.role === "dev";
  const changes = isDev ? job.changed.flatMap((c) => c.constants.map((k) => k.name + " " + k.from + " → " + k.to)) : [];
  const lines = isDev || job.baseline ? job.analysis : job.analysis.filter((line) => !line.startsWith("코드:"));
  async function openCase() {
    setBusy(true);
    setError(null);
    try {
      const got = await call<{ capsule_key: string }>("/v1/carla/jobs/" + id + "/case?by=" + encodeURIComponent(account.name), { method: "POST" });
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

      {r && (job.video || job.local_video || job.xsim_key) && <JobVideos job={job} />}

      {r && lines.length > 0 && (
        <div className="s-card" data-testid="job-analysis">
          <h2 style={{ marginTop: 0 }}>분석</h2>
          <ul className="cr-analysis">{lines.map((line, i) => <li key={i}>{line}</li>)}</ul>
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
          {canOpenCase && <button className="s-btn primary small" data-testid="carla-open-case" disabled={busy} onClick={openCase}>{busy ? "여는 중…" : "케이스로 열기 (캡슐 동봉 → 개발팀에 전송)"}</button>}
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

/** A job's recording as a SimVideos entry. Older jobs keep only id/url/label/duration: the verdict then comes from the job's own result. */
function entryOf(v: JobVideo, job: CarlaJob, level: "local" | "sil"): VideoEntry {
  const r = job.result;
  const own = level === "sil" ? { verdict: r?.verdict ?? null, contact_s: r?.contact_s ?? null, min_gap_m: r?.min_gap_m ?? null, brake_request_s: r?.brake_request_s ?? null }
    : { verdict: (job.predicted?.verdict as "PASS" | "FAIL" | undefined) ?? null, contact_s: job.predicted?.contact_s ?? null, min_gap_m: job.predicted?.min_gap_m ?? null, brake_request_s: null };
  return {
    id: v.id ?? level, file: "", scenario: job.scenario, value: job.value, seed: job.seed, level, simulator_kind: level === "sil" ? "carla" : "python",
    simulator: v.simulator ?? "", simulator_label: v.simulator_label ?? "", stack_settings: {}, settings_label: v.settings_label ?? "", code_sha: job.code_sha,
    verdict: (v.verdict as "PASS" | "FAIL" | null | undefined) ?? own.verdict, contact_s: v.verdict ? v.contact_s ?? null : own.contact_s, contact_speed_mps: null,
    min_gap_m: v.verdict ? v.min_gap_m ?? null : own.min_gap_m, brake_request_s: v.brake_request_s ?? own.brake_request_s,
    t0: v.t0 ?? 0, fps: 20, duration_s: v.duration_s ?? 0, how: v.how ?? "", recorded_at: "", url: v.url ?? "", bytes: 0,
    source: level === "sil" ? "carla_runner" : "local_renderer", source_label: v.source_label ?? "", seeded: false, capsule_key: null, version: null, object_key: v.object_key ?? "",
  };
}

/** Local next to cloud for one job, on one timeline: the local Python world (drawn from its trajectory) and the real CARLA recording. */
function JobVideos({ job }: { job: CarlaJob }) {
  const [asked, setAsked] = useState(false);
  const [local, setLocal] = useState<JobVideo | null>(job.local_video ?? null);
  const [why, setWhy] = useState<string | null>(null);
  useEffect(() => { if (job.local_video) setLocal(job.local_video); }, [job.local_video]);
  useEffect(() => {
    // Jobs finished before the local video was drawn automatically get it drawn once, on the server, the first time anyone opens them.
    if (asked || local?.url || !job.xsim_key || job.state !== "done") return;
    setAsked(true);
    call<JobVideo>("/v1/carla/jobs/" + job.id + "/local-video", { method: "POST" }).then(setLocal).catch((e: Error) => setWhy(e.message));
  }, [asked, local, job]);
  const slots: VideoSlot[] = [
    { key: "local", title: "로컬 · Python 월드 (궤적으로 그린 영상)", entry: local?.url ? entryOf(local, job, "local") : null,
      missing: local?.error ? "로컬 영상을 만들지 못했어요: " + local.error : why ? "로컬 영상 없음: " + why : job.xsim_key ? "로컬 영상 그리는 중…" : "이 작업은 로컬 영상이 없어요 (zip 시나리오만 자동으로 그려요)" },
    { key: "sil", title: "클라우드 SIL · CARLA (실제 녹화)", entry: job.video?.url ? entryOf(job.video, job, "sil") : null, missing: "CARLA 영상 없음" },
  ];
  return (
    <div className="s-card" data-testid="job-video-card">
      <h2 style={{ marginTop: 0 }}>리플레이 · 로컬 vs 클라우드</h2>
      <SimVideos slots={slots} note={"왼쪽은 같은 코드를 로컬 Python 월드(차량 모델)로 돌린 결과를 서버가 틱마다 위에서 본 그림으로 그린 영상이고, 오른쪽은 CARLA 실행기가 실제 CARLA에서 자동 녹화한 영상이에요. 둘 다 S3에 저장돼요."
        + (job.wall_s != null ? " · CARLA 실행 " + job.wall_s + "초" : "")} />
    </div>
  );
}
