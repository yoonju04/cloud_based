"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { useParams } from "next/navigation";
import { api } from "../../../../lib/api";
import type { CapsuleView } from "../../../../lib/types";

export default function A2APage() {
  const params = useParams<{ id: string }>();
  const id = params.id;
  const [view, setView] = useState<CapsuleView | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [topic, setTopic] = useState("raw.camera");
  const [tStart, setTStart] = useState(0);
  const [tEnd, setTEnd] = useState(1);
  const [reason, setReason] = useState("원본 영상");

  const reload = useCallback(async () => {
    setView(await api<CapsuleView>(`/api/v1/capsules/${id}`));
  }, [id]);

  useEffect(() => {
    reload().catch((err: Error) => setError(err.message));
  }, [reload]);

  async function send() {
    setError(null);
    try {
      await api(`/api/v1/capsules/${id}/a2a`, {
        method: "POST",
        body: JSON.stringify({ topic, t_start: Number(tStart), t_end: Number(tEnd), reason, tenant_id: "demo" }),
      });
      await reload();
    } catch (err) {
      setError(err instanceof Error ? err.message : "요청 실패");
    }
  }

  async function resolve(requestId: string, approved: boolean) {
    setError(null);
    try {
      await api(`/api/v1/a2a/${requestId}/resolve`, {
        method: "POST",
        body: JSON.stringify({ approved, actor: "sil.owner" }),
      });
      await reload();
    } catch (err) {
      setError(err instanceof Error ? err.message : "승인 실패");
    }
  }

  function preset(nextTopic: string, start: number, end: number, nextReason: string) {
    setTopic(nextTopic);
    setTStart(start);
    setTEnd(end);
    setReason(nextReason);
  }

  if (!view) return <p className="muted">{error || "불러오는 중…"}</p>;
  const failure = view.document.failure_context.failure_time_s;

  return (
    <div className="grid">
      <div className="split">
        <div>
          <h1>A2A 자료 요청</h1>
          <p className="muted">송신측 정책 브로커가 토픽과 시간 범위를 보고 15분 서명 URL, 사람 승인, 거절 중 하나를 고른다. 모델이 아니다.</p>
        </div>
        <div className="row">
          <Link className="btn" href={`/capsules/${id}`}>작업공간</Link>
          <Link className="btn" href={`/capsules/${id}/handoff`}>인계</Link>
        </div>
      </div>
      {error && <p className="error">{error}</p>}
      <section className="card">
        <div className="row">
          <button className="btn" data-testid="preset-lookback" onClick={() => preset("environment.sensor_delay_ms", Number((failure - 10).toFixed(1)), Number((failure + 2).toFixed(1)), "센서 지연이 더 앞에서 시작됐을 수 있음")}>앞 10초 지연</button>
          <button className="btn" data-testid="preset-camera" onClick={() => preset("raw.camera", 0, 1, "원본 영상")}>raw.camera 기밀</button>
          <button className="btn" data-testid="preset-map" onClick={() => preset("map.raw_hdmap", 0, 1, "기록에 없는 맵")}>맵 미기록</button>
        </div>
        <div className="form-grid" style={{ marginTop: 12 }}>
          <label>토픽<input value={topic} onChange={(event) => setTopic(event.target.value)} /></label>
          <label>시작(s)<input type="number" value={tStart} onChange={(event) => setTStart(Number(event.target.value))} /></label>
          <label>끝(s)<input type="number" value={tEnd} onChange={(event) => setTEnd(Number(event.target.value))} /></label>
        </div>
        <label>이유<input value={reason} onChange={(event) => setReason(event.target.value)} /></label>
        <button className="btn primary" data-testid="send-a2a" onClick={send}>요청</button>
      </section>
      <section className="card">
        {view.a2a.length === 0 && <p className="muted">아직 요청이 없다. 작업공간에서 재현을 누르면 앞 10초 요청이 자동으로 나간다.</p>}
        {view.a2a.map((item) => (
          <article key={item.id} style={{ padding: "10px 0", borderBottom: "1px solid var(--line)" }}>
            <div className="split">
              <strong className="mono">{item.topic}</strong>
              <span className="chip null">{item.decision} · {item.status}</span>
            </div>
            <div className="small">{item.reason || item.decision_reason} · {item.t_start}s–{item.t_end}s · {item.requester}</div>
            {item.presigned_url && (
              <div className="small">서명 URL {item.expires_in}s · <a href={item.presigned_url}>열기</a></div>
            )}
            {item.resulting_revision && <div className="small">revision {item.resulting_revision}에 연결</div>}
            {item.status === "pending" && (
              <div className="row" style={{ marginTop: 8 }}>
                <button className="btn" data-testid="a2a-approve" onClick={() => resolve(item.id, true)}>승인</button>
                <button className="btn danger" data-testid="a2a-deny" onClick={() => resolve(item.id, false)}>거절</button>
              </div>
            )}
          </article>
        ))}
      </section>
    </div>
  );
}
