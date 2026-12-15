"use client";

import { useEffect, useState } from "react";
import { SCENARIO_TITLE, call } from "../lib/handoff";
import { JobTable, RunnerBadge, useCarlaStatus, type CarlaJob } from "./CarlaRunner";

type Scene = { run_id: string; scenario: string; seed: number; simulator: string };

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
      // A .zip carries its own scenario (package.json + controller.py); it goes up as base64.
      const zip = file.name.toLowerCase().endsWith(".zip");
      let content: string;
      if (zip) {
        const bytes = new Uint8Array(await file.arrayBuffer());
        let bin = "";
        for (let i = 0; i < bytes.length; i += 0x8000) bin += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
        content = btoa(bin);
      } else {
        content = await file.text();
      }
      const job = await call<CarlaJob>("/v1/handovers", { method: "POST", body: JSON.stringify({ by, run_id: scene, filename: file.name, content, encoding: zip ? "base64" : "text" }) });
      setSent((s) => [job.id, ...s]);
      reload();
    } catch (e) {
      setError(e instanceof Error ? e.message : "올리지 못했어요");
    } finally {
      setBusy(false);
    }
  }

  const mine = (status?.jobs ?? []).filter((j) => j.origin === "handover" && (sent.includes(j.id) || j.by === by)).slice(0, 3);
  return (
    <div className="s-card cr" data-testid="handover">
      <div className="cr-head">
        <div>
          <h2 style={{ margin: 0 }}>1. 코드 인계 — 클라우드 SIL(CARLA)로 보내기</h2>
          <div className="faint">고친 .py 파일이나 주피터 노트북(.ipynb)을 올리면 패키지 파일에 맞춰 넣고, 실제 CARLA에서 바로 돌려요. 시나리오가 들어 있는 zip(package.json + controller.py + .xosc)은 그 시나리오로 돌려요. 결과(영상·AI 분석)는 ‘결과 보기’에서 따로 열리고, 테스트팀 화면에도 자동으로 떠요.</div>
        </div>
        <RunnerBadge status={status} />
      </div>
      <div className="cr-form">
        <label>장면
          <select value={scene} onChange={(e) => setScene(e.target.value)} data-testid="handover-scene">
            {scenes.map((s) => <option key={s.run_id} value={s.run_id}>{(SCENARIO_TITLE[s.scenario] ?? s.scenario) + " · seed " + s.seed}</option>)}
          </select>
        </label>
        <label className="s-btn primary" style={{ display: "inline-block", opacity: busy || !scene ? 0.6 : 1 }}>
          {busy ? "올리는 중…" : "코드 파일 올리기 (.py / .ipynb / .zip)"}
          <input type="file" accept=".py,.ipynb,.zip,text/x-python,application/x-ipynb+json,application/zip" hidden disabled={busy || !scene} data-testid="handover-upload"
            onChange={(e) => { upload(e.target.files?.[0]); e.target.value = ""; }} />
        </label>
      </div>
      {error && <div className="up-err" data-testid="handover-error"><b>올리지 못했어요.</b> {error}</div>}
      {mine.length > 0 && <JobTable jobs={mine} onChange={reload} />}
    </div>
  );
}
