"use client";

import { useEffect, useRef, useState } from "react";
import type { VideoEntry } from "../lib/handoff";

/** One slot of the real-simulator row: a recorded video, or why there is none. */
export type VideoSlot = { key: string; title: string; entry: VideoEntry | null; missing?: string; tone?: "local" | "sil" };

/**
 * Recorded CARLA / esmini videos on the replay's timeline. With t/playing from the replay they follow
 * its slider and play button; alone they get their own controls. Simulation time t maps to video time
 * t - t0 (each recording starts at its first frame's simulation time).
 */
export function SimVideos({ slots, t, playing, note }: { slots: VideoSlot[]; t?: number; playing?: boolean; note?: string }) {
  const own = t === undefined;
  const [ownT, setOwnT] = useState(0);
  const [ownPlaying, setOwnPlaying] = useState(false);
  const end = Math.max(...slots.map((s) => (s.entry ? s.entry.t0 + s.entry.duration_s : 0)), 1);
  useEffect(() => {
    if (!own || !ownPlaying) return;
    const id = window.setInterval(() => setOwnT((x) => { const n = x + 0.05; if (n >= end) { setOwnPlaying(false); return end; } return n; }), 50);
    return () => window.clearInterval(id);
  }, [own, ownPlaying, end]);
  const time = own ? ownT : (t as number);
  const play = own ? ownPlaying : !!playing;
  if (!slots.some((s) => s.entry) && slots.every((s) => !s.missing)) return null;
  return (
    <div className="sv">
      <div className="sv-row" style={{ gridTemplateColumns: "repeat(" + Math.min(slots.length, 2) + ", minmax(0, 1fr))" }}>
        {slots.map((s) => <Slot key={s.key} slot={s} t={time} playing={play} />)}
      </div>
      {own && (
        <div className="rp-controls">
          <button className="s-btn small" onClick={() => { if (ownT >= end) setOwnT(0); setOwnPlaying(!ownPlaying); }}>{ownPlaying ? "일시정지" : "▶ 같이 재생"}</button>
          <input type="range" min={0} max={end} step={0.025} value={ownT} onChange={(e) => { setOwnPlaying(false); setOwnT(Number(e.target.value)); }} aria-label="영상 타임라인" />
          <span className="mono rp-time">{ownT.toFixed(2)}초</span>
        </div>
      )}
      {note && <p className="faint" style={{ margin: "6px 0 0" }}>{note}</p>}
    </div>
  );
}

function Slot({ slot, t, playing }: { slot: VideoSlot; t: number; playing: boolean }) {
  const ref = useRef<HTMLVideoElement>(null);
  const e = slot.entry;
  useEffect(() => {
    const v = ref.current;
    if (!v || !e) return;
    const target = Math.max(0, Math.min(e.duration_s - 0.01, t - e.t0));
    if (playing) {
      if (Math.abs(v.currentTime - target) > 0.25) v.currentTime = target;
      if (v.paused && t - e.t0 < e.duration_s) v.play().catch(() => undefined);
    } else {
      if (!v.paused) v.pause();
      if (Math.abs(v.currentTime - target) > 0.02) v.currentTime = target;
    }
  }, [t, playing, e]);
  if (!e) {
    return (
      <div className="sv-slot missing">
        <div className="sv-head"><b>{slot.title}</b></div>
        <div className="sv-missing">{slot.missing ?? "영상 없음"}</div>
      </div>
    );
  }
  const hit = e.contact_s != null && t >= e.contact_s;
  return (
    <div className={"sv-slot" + (hit ? " hit" : "")} data-testid={"video-" + e.id}>
      <div className="sv-head">
        <b>{slot.title}</b>
        <span className={"s-pill " + (e.verdict === "PASS" ? "success" : "danger")}>{e.verdict === "PASS" ? "PASS · 최소 " + e.min_gap_m + " m" : "FAIL · " + e.contact_s + "초 충돌"}</span>
        <span className={"s-pill " + (e.simulator_kind === "carla" ? "accent" : "neutral")}>실제 {e.simulator_kind === "carla" ? "CARLA" : "esmini"} 영상</span>
        <span className="s-pill neutral" title={e.object_key}>{e.source === "carla_runner" ? "CARLA 러너 자동 녹화" : "서버 esmini 자동 녹화"}{e.seeded ? " · 초기 데이터" : ""}</span>
      </div>
      <video ref={ref} src={e.url} muted playsInline preload="auto" className="sv-video" aria-label={slot.title + " 녹화 영상"} />
      <div className="sv-meta faint">
        <span className="mono">{e.simulator_label}</span> · <span>{e.level === "sil" ? "SIL 조건" : "이상(로컬) 조건"}</span> · <span className="mono">{e.settings_label}</span>
        {e.brake_request_s != null && <> · 제동 요청 {e.brake_request_s}초</>}
      </div>
      <div className="sv-how faint">{e.how}</div>
    </div>
  );
}
