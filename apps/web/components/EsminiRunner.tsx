"use client";

import { useCallback, useEffect, useState } from "react";
import { call, formatTime, type Flow } from "../lib/handoff";

/** 내 PC esmini 재현: the case page queues an esmini job; runner/esmini_runner.py on the developer's PC runs it (handoff.esmini_jobs). */
type Result = { verdict: "PASS" | "FAIL"; contact_s: number | null; contact_speed_mps: number | null; min_gap_m: number | null; min_ttc_s: number | null; brake_request_s: number | null; simulator?: string };
type EsminiJob = {
  id: string; version: string; variant: string; label: string | null; by: string; scenario: string; value: number | null; seed: number; code_sha: string;
  state: "queued" | "running" | "done" | "failed"; state_label: string; progress: number; message: string; created_at: string; total_s: number | null;
  results: { local: Result; sil: Result } | null; recorded: Result | null; analysis: string[]; log: { at: string; who: string; text: string }[];
  machine: Record<string, string | boolean>;
};
type EsminiStatus = {
  token_configured: boolean; online: boolean; jobs: EsminiJob[];
  runner: { id: string; name: string; info: Record<string, string | boolean>; age_s: number; online: boolean } | null;
};

const TONE: Record<EsminiJob["state"], string> = { queued: "neutral", running: "accent", done: "success", failed: "danger" };

function said(r: Result | null | undefined) {
  if (!r?.verdict) return "-";
  return r.verdict === "FAIL" ? "FAIL · " + r.contact_s + "초 충돌" : "PASS · 최소 간격 " + r.min_gap_m + " m";
}

export function EsminiRunner({ capsuleKey, flow, version, by }: { capsuleKey: string; flow: Flow; version: string; by: string }) {
  const [status, setStatus] = useState<EsminiStatus | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const load = useCallback(() => {
    call<EsminiStatus>("/v1/esmini/status?capsule_key=" + capsuleKey).then(setStatus).catch(() => undefined);
  }, [capsuleKey]);
  useEffect(() => {
    load();
    const timer = window.setInterval(load, 2000);
    return () => window.clearInterval(timer);
  }, [load]);

  const s = flow.analyses.filter((a) => a.version === version && a.suggestion).at(-1)?.suggestion;
  const r = status?.runner;
  const active = (status?.jobs ?? []).some((j) => j.state === "queued" || j.state === "running");

  async function start(variant: string) {
    setBusy(true);
    setError(null);
    try {
      await call("/v1/capsules/" + capsuleKey + "/esmini-jobs", { method: "POST", body: JSON.stringify({ by, version, variant }) });
      load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "시작하지 못했어요");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="s-callout er" data-testid="esmini-runner">
      <div className="cr-head">
        <div style={{ fontWeight: 600 }}>내 PC에서 esmini로 재현</div>
        {!status ? <span className="s-pill neutral">확인 중…</span>
          : status.online && r ? <span className="s-pill success" data-testid="esmini-online">● 연결됨 · {r.name}{r.info?.esmini ? " · esmini " + r.info.esmini : ""}</span>
          : <span className="s-pill danger" data-testid="esmini-offline">● 오프라인{r ? " · 마지막 신호 " + Math.round(r.age_s) + "초 전" : ""}</span>}
      </div>
      <div className="lp-btns" style={{ marginTop: 8 }}>
        <button className="s-btn primary" data-testid="esmini-as-is" disabled={busy || active} onClick={() => start("as_is")}>▶ {version} 코드 그대로</button>
        {s && <button className="s-btn" data-testid="esmini-suggestion" disabled={busy || active} onClick={() => start("suggestion")}>▶ {version} + AI 제안 ({s.name} {s.from} → {s.to})</button>}
      </div>
      {status && !status.online && <p className="faint" style={{ margin: "6px 0 0" }}>내 PC에서 runner\start_esmini_runner.ps1 을 켜면 연결돼요.</p>}
      {error && <p className="s-error" style={{ margin: "6px 0 0" }}>{error}</p>}
      {(status?.jobs ?? []).slice(0, 3).map((j, i) => <Job key={j.id} job={j} open={i === 0} />)}
    </div>
  );
}

function Job({ job, open }: { job: EsminiJob; open: boolean }) {
  const res = job.results;
  const rows: [string, Result | null | undefined, string][] = [
    ["내 PC · 로컬 조건(이상적)", res?.local, "esmini"],
    ["내 PC · SIL 조건(현실적)", res?.sil, "esmini"],
    ["클라우드 SIL 기록", job.recorded, job.recorded?.simulator?.split(" ")[0] ?? ""],
  ];
  return (
    <details className={"cr-job " + job.state} open={open} data-testid={"esmini-job-" + job.state}>
      <summary>
        <span className={"s-pill " + TONE[job.state]}>{job.state_label}{job.state === "running" ? " " + Math.round(job.progress * 100) + "%" : ""}</span>
        <b>{job.label ?? job.version}</b>
        {res && <span className={"s-pill " + (res.sil.verdict === "PASS" ? "success" : "danger")}>SIL 조건 {said(res.sil)}</span>}
        <span className="faint">{job.by} · {formatTime(job.created_at)}{job.total_s != null ? " · 요청→결과 " + job.total_s + "초" : ""}</span>
      </summary>
      <div className="cr-body">
        {(job.state === "running" || job.state === "queued") && <div className="cr-progress"><div style={{ width: Math.max(2, job.progress * 100) + "%" }} /></div>}
        <p className={job.state === "failed" ? "s-error" : "muted"} style={{ margin: "6px 0" }}>{job.message}</p>
        {res && (
          <>
            <table className="s-table er-table">
              <thead><tr><th>실행</th><th>시뮬레이터</th><th>판정</th><th>충돌 시각</th><th>최소 간격</th><th>최소 TTC</th><th>제동 요청</th></tr></thead>
              <tbody>
                {rows.map(([name, r, sim]) => (
                  <tr key={name}>
                    <td>{name}</td>
                    <td className="mono faint">{sim}</td>
                    <td><b className={r?.verdict === "PASS" ? "er-ok" : "er-bad"}>{r?.verdict ?? "-"}</b></td>
                    <td>{r?.contact_s != null ? r.contact_s + "초" : "없음"}</td>
                    <td>{r?.min_gap_m != null ? r.min_gap_m + " m" : "-"}</td>
                    <td>{r?.min_ttc_s != null ? r.min_ttc_s + "초" : "-"}</td>
                    <td>{r?.brake_request_s != null ? r.brake_request_s + "초" : "-"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <ul className="cr-analysis" style={{ marginTop: 8 }}>{job.analysis.map((line, i) => <li key={i}>{line}</li>)}</ul>
          </>
        )}
        <details className="cr-log">
          <summary>실행 로그 ({job.log.length}줄)</summary>
          <pre className="s-pre">{job.log.map((l) => formatTime(l.at) + "  [" + (l.who === "runner" ? "내 PC" : "서버") + "] " + l.text).join("\n")}</pre>
        </details>
      </div>
    </details>
  );
}
