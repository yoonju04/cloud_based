"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { api } from "../lib/api";
import type { CapsuleSummary } from "../lib/types";

const FLOW = [
  { title: "SIL 로그 관리", sub: "관련 신호만 골라 묶기" },
  { title: "Investigation Capsule", sub: "로그 · 그래프 · 재현 조건" },
  { title: "재현 ⇄ 원인 분석", sub: "같은 조건으로 다시, 모듈별 조사" },
  { title: "인계", sub: "사실 · 불확실성 · 남은 일" },
];

export default function HomePage() {
  const router = useRouter();
  const [capsules, setCapsules] = useState<CapsuleSummary[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api<{ capsules: CapsuleSummary[] }>("/api/v1/capsules")
      .then((data) => setCapsules(data.capsules))
      .catch((err: Error) => setError(err.message));
  }, []);

  async function receive() {
    setBusy(true);
    setError(null);
    try {
      const created = await api<{ capsule: CapsuleSummary }>("/api/v1/demo/carla-run", {
        method: "POST",
        body: JSON.stringify({ tenant_id: "demo", project_id: "aeb" }),
      });
      router.push(`/capsules/${created.capsule.id}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "캡슐을 받지 못했다");
      setBusy(false);
    }
  }

  return (
    <div className="grid home">
      <section>
        <h1>실패를 넘겨받는 순간 조사가 시작된다</h1>
        <p className="lead muted">
          SIL에서 난 실패를 로그째 넘기지 않고, 관련 증거만 담은 캡슐로 받아 재현과 원인 분석부터 이어 간다.
        </p>
        <ol className="flow">
          {FLOW.map((item) => (
            <li key={item.title}><strong>{item.title}</strong><span className="small">{item.sub}</span></li>
          ))}
        </ol>
        <div className="row">
          <button className="btn primary" data-testid="create-capsule" onClick={receive} disabled={busy}>
            {busy ? "받는 중…" : "SIL 실패 받기 (CARLA 샘플 런)"}
          </button>
          <span className="small">샘플: Town10 · MPC 조향 drift · t=41.05s LQR 인계</span>
        </div>
        {error && <p className="error">{error}</p>}
      </section>

      <section className="list">
        <h2>받은 캡슐</h2>
        {capsules.length === 0 && <p className="muted">아직 없다. 위 버튼으로 첫 실패를 받는다.</p>}
        {capsules.map((capsule) => (
          <Link key={capsule.id} href={`/capsules/${capsule.id}`} className="card capsule-link">
            <div className="split">
              <strong>{capsule.scenario_id}</strong>
              <span className="row">
                <span className="chip null">rev {capsule.current_revision}</span>
                <span className={`chip ${capsule.status === "investigating" ? "testing" : "supported"}`}>
                  {capsule.status === "investigating" ? "조사 중" : capsule.status === "accepted" ? "수락됨" : "인계됨"}
                </span>
              </span>
            </div>
            <div className="small">{capsule.requirement_id} · t={capsule.failure_time_s.toFixed(2)}s · 우선 조사 {capsule.initial_module ?? "-"}</div>
          </Link>
        ))}
      </section>
    </div>
  );
}
