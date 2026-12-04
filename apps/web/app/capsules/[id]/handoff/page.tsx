"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { useParams } from "next/navigation";
import { api } from "../../../../lib/api";
import type { CapsuleView } from "../../../../lib/types";

export default function HandoffPage() {
  const params = useParams<{ id: string }>();
  const id = params.id;
  const [view, setView] = useState<CapsuleView | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [ack, setAck] = useState(false);

  const reload = useCallback(async () => {
    setView(await api<CapsuleView>(`/api/v1/capsules/${id}`));
  }, [id]);

  useEffect(() => {
    reload().catch((err: Error) => setError(err.message));
  }, [reload]);

  async function act(path: string, body?: unknown) {
    setError(null);
    try {
      await api(path, { method: "POST", body: JSON.stringify(body ?? {}) });
      await reload();
    } catch (err) {
      setError(err instanceof Error ? err.message : "요청 실패");
    }
  }

  if (!view) return <p className="muted">{error || "불러오는 중…"}</p>;
  const card = view.handoff?.document;
  const planning = view.hypotheses.find((item) => item.dedupe_key === "cause:planning");

  return (
    <div className="grid">
      <div className="split">
        <div>
          <h1>인계 카드</h1>
          <p className="muted">확인된 사실, 불확실성, 남은 일을 판단팀에 넘긴다. 원인 확정은 개발자 확인이 있어야 한다.</p>
        </div>
        <div className="row">
          <Link className="btn" href={`/capsules/${id}`}>작업공간</Link>
          <Link className="btn" href={`/capsules/${id}/a2a`}>A2A</Link>
        </div>
      </div>
      {error && <p className="error">{error}</p>}
      {!view.handoff && (
        <button className="btn primary" data-testid="build-handoff" onClick={() => act(`/api/v1/capsules/${id}/handoff`)}>
          카드 만들기
        </button>
      )}
      {card && (
        <section className="card">
          <div className="split">
            <h2>{card.to_team}</h2>
            <span className="chip null">{view.handoff?.acceptance_status} · {card.implementation}</span>
          </div>
          <h3>확인된 사실</h3>
          <ul className="clean">{card.confirmed_facts.map((item) => <li key={item}>{item}</li>)}</ul>
          <h3>불확실성</h3>
          <ul className="clean">{card.uncertainties.map((item) => <li key={item}>{item}</li>)}</ul>
          <h3>남은 일</h3>
          <ul className="clean">{card.remaining_work.map((item) => <li key={item}>{item}</li>)}</ul>
          <p><strong>root_cause </strong>{view.root_cause ? view.root_cause : "null · 미확정"}</p>
          {view.handoff?.acceptance_status === "pending" && (
            <button className="btn" data-testid="accept-handoff" onClick={() => act(`/api/v1/handoffs/${view.handoff?.id}/accept`, { actor: "planning.engineer" })}>
              판단팀이 수락
            </button>
          )}
          <div className="small">
            알림은 보내지 않는다.
            {view.handoff?.notification.receipts.map((item) => (
              <span key={item.channel}> {item.channel}: {item.todo}</span>
            ))}
          </div>
        </section>
      )}
      <section className="card">
        <h2>개발자 확정</h2>
        <p className="small">지지 상태인 가설만, 확인 체크가 있을 때만 root_cause가 채워진다. 에이전트는 이 버튼을 누르지 않는다.</p>
        <label>
          <input type="checkbox" checked={ack} onChange={(event) => setAck(event.target.checked)} /> 이 가설을 근본 원인으로 확정한다
        </label>
        <button
          className="btn danger"
          data-testid="confirm-root"
          disabled={!planning}
          onClick={() => planning && act(`/api/v1/capsules/${id}/root-cause/confirm`, {
            hypothesis_id: planning.id,
            acknowledge: ack,
            actor: "dev.planner",
          })}
        >
          root_cause 기록
        </button>
      </section>
    </div>
  );
}
