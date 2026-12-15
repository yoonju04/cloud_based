"use client";

import { useEffect, useState } from "react";
import { SCENARIO_TITLE, call } from "../lib/handoff";
import { JobCard, RunnerBadge, useCarlaStatus, type CarlaJob } from "./CarlaRunner";

type Scene = { run_id: string; scenario: string; seed: number; simulator: string; xsim?: boolean; title?: string; kind_text?: string; repeats?: number };

/** 1. 코드 인계: the development team uploads its code; the server queues a real CARLA run (handoff.carla_jobs). */
export function HandoverCard({ by }: { by: string }) {
  const [scenes, setScenes] = useState<Scene[]>([]);
  const [scene, setScene] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [sent, setSent] = useState<string[]>([]);
  const { status, reload } = useCarlaStatus();

  useEffect(() => {
    call<{ scenes: Scene[] }>("/v1/handovers/scenes").then((d) => { setScenes(d.scenes); setScene((s) => s || d.scenes[0]?.run_id || ""); }).catch(() => undefined);
  }, []);

  async function upload(file?: File | null) {
    if (!file) return;
    setBusy(true);
    setError(null);
    try {
      const job = await call<CarlaJob>("/v1/handovers", { method: "POST", body: JSON.stringify({ by, run_id: scene, filename: file.name, content: await file.text() }) });
      setSent((s) => [job.id, ...s]);
      reload();
    } catch (e) {
      setError(e instanceof Error ? e.message : "올리지 못했어요");
    } finally {
      setBusy(false);
    }
  }

  const picked = scenes.find((s) => s.run_id === scene);
  const mine = (status?.jobs ?? []).filter((j) => j.origin === "handover" && (sent.includes(j.id) || j.by === by)).slice(0, 3);
  return (
    <div className="s-card cr" data-testid="handover">
      <div className="cr-head">
        <div>
          <h2 style={{ margin: 0 }}>1. 코드 인계 — 클라우드 SIL(CARLA)로 보내기</h2>
          <div className="faint">고친 .py 파일이나 주피터 노트북(.ipynb)을 올리면 패키지 파일에 맞춰 넣고, 실제 CARLA에서 바로 돌려요. 결과는 테스트팀 화면에 자동으로 떠요.</div>
        </div>
        <RunnerBadge status={status} />
      </div>
      <div className="cr-form">
        <label>장면
          <select value={scene} onChange={(e) => setScene(e.target.value)} data-testid="handover-scene">
            {scenes.map((s) => <option key={s.run_id} value={s.run_id}>{s.xsim ? "[새 실패 유형] " + (s.title ?? s.scenario) : (SCENARIO_TITLE[s.scenario] ?? s.scenario) + " · seed " + s.seed}</option>)}
          </select>
        </label>
        <label className="s-btn primary" style={{ display: "inline-block", opacity: busy || !scene ? 0.6 : 1 }}>
          {busy ? "올리는 중…" : "코드 파일 올리기 (.py / .ipynb)"}
          <input type="file" accept=".py,.ipynb,text/x-python,application/x-ipynb+json" hidden disabled={busy || !scene} data-testid="handover-upload"
            onChange={(e) => { upload(e.target.files?.[0]); e.target.value = ""; }} />
        </label>
      </div>
      {picked?.xsim && (
        <div className="s-callout" data-testid="handover-xsim" style={{ marginTop: 8 }}>
          <div style={{ fontWeight: 600 }}>{picked.title}</div>
          <p className="muted" style={{ margin: "4px 0" }}>실패 유형: {picked.kind_text}{picked.repeats && picked.repeats > 1 ? " · CARLA에서 같은 조건으로 " + picked.repeats + "번 반복 실행해 판정 불일치율을 재요" : ""}</p>
          <p className="faint" style={{ margin: "0 0 6px" }}>개발팀 패키지(v1 코드 + esmini 시나리오)는 esmini에서 PASS해요. 그 controller.py를 여기 올리면 실제 CARLA에서 돌려요.</p>
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
            <a className="s-btn small" href={"/v1/xsim/" + picked.scenario + "/package"} download data-testid="xsim-dev-package">⬇ 개발팀 패키지 (v1 + esmini 시나리오)</a>
            <a className="s-btn small" href={"/v1/xsim/" + picked.scenario + "/demo/v1"} download>⬇ v1 코드</a>
            <a className="s-btn small" href={"/v1/xsim/" + picked.scenario + "/demo/fix"} download>⬇ 데모용 수정 코드</a>
          </div>
        </div>
      )}
      {error && <div className="up-err" data-testid="handover-error"><b>올리지 못했어요.</b> {error}</div>}
      {mine.map((j, i) => <JobCard key={j.id} job={j} open={i === 0} onChange={reload} />)}
    </div>
  );
}
