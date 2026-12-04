"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { api } from "../lib/api";
import type { CapsuleSummary } from "../lib/types";

export default function HomePage() {
  const router = useRouter();
  const [capsules, setCapsules] = useState<CapsuleSummary[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function reload() {
    const data = await api<{ capsules: CapsuleSummary[] }>("/api/v1/capsules");
    setCapsules(data.capsules);
  }

  useEffect(() => {
    reload().catch((err: Error) => setError(err.message));
  }, []);

  async function createCapsule() {
    setBusy(true);
    setError(null);
    try {
      const created = await api<{ capsule: CapsuleSummary }>("/api/v1/demo/aeb-137", {
        method: "POST",
        body: JSON.stringify({ tenant_id: "demo", project_id: "aeb" }),
      });
      router.push(`/capsules/${created.capsule.id}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "캡슐을 만들지 못했다");
      setBusy(false);
    }
  }

  return (
    <div className="grid">
      <section>
        <h1>실패를 넘기는 자리에서 조사가 시작된다</h1>
        <p className="lead muted">
          SIL 로그 관리 에이전트가 관련 신호만 묶어 Investigation Capsule로 만들고,
          개발 쪽 재현 에이전트와 원인 분석 에이전트가 그 캡슐을 이어 받는다.
          이 화면의 사례는 AEB 끼어들기 #137, REQ-AEB-012, t=12.4초 충돌이다.
        </p>
        <div className="row">
          <button className="btn primary" data-testid="create-capsule" onClick={createCapsule} disabled={busy}>
            {busy ? "만드는 중…" : "AEB #137 캡슐 만들기"}
          </button>
        </div>
        {error && <p className="error">{error}</p>}
      </section>
      <section className="grid stats">
        <article className="card"><div className="k muted">P0</div><strong>증거 캡슐</strong><p className="small">역추적·그래프·S3 저장</p></article>
        <article className="card"><div className="k muted">P1</div><strong>재현·진단</strong><p className="small">결정적 에이전트, A2A revision</p></article>
        <article className="card"><div className="k muted">P2</div><strong>비교 실험</strong><p className="small">승인 토큰, 로컬 스텁</p></article>
        <article className="card"><div className="k muted">P3</div><strong>기업 연동</strong><p className="small">SIMPHERA·Jira는 501</p></article>
      </section>
      <section className="list">
        <h2>캡슐</h2>
        {capsules.length === 0 && <p className="muted">아직 없다. 위의 버튼이 합성 실패 로그로 첫 캡슐을 만든다.</p>}
        {capsules.map((capsule) => (
          <Link key={capsule.id} href={`/capsules/${capsule.id}`} className="card capsule-link">
            <div className="split">
              <strong>{capsule.requirement_id} · {capsule.scenario_id}</strong>
              <span className="chip null">rev {capsule.current_revision}</span>
            </div>
            <div className="small">{capsule.observed_behavior}</div>
            <div className="small">근본 원인 {capsule.root_cause ? capsule.root_cause : "미확정"} · {capsule.flow_state}</div>
          </Link>
        ))}
      </section>
    </div>
  );
}
