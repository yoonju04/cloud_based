"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { api } from "../../lib/api";
import type { CapsuleSummary } from "../../lib/types";
import { Turn } from "../../components/CapsuleDesk";

const STATUS: Record<string, { label: string; cls: string }> = {
  investigating: { label: "조사 중", cls: "testing" },
  handed_off: { label: "인계됨", cls: "wait" },
  accepted: { label: "수락됨", cls: "supported" },
};

export default function InboxPage() {
  const router = useRouter();
  const [capsules, setCapsules] = useState<CapsuleSummary[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api<{ capsules: CapsuleSummary[] }>("/api/v1/capsules")
      .then((data) => setCapsules(data.capsules))
      .catch((err: Error) => setError(err.message));
  }, []);

  async function receive(path: string, extra: Record<string, string> = {}) {
    setBusy(true);
    setError(null);
    try {
      const created = await api<{ capsule: CapsuleSummary }>(path, {
        method: "POST",
        body: JSON.stringify({ tenant_id: "demo", project_id: "aeb", ...extra }),
      });
      router.push(`/capsules/${created.capsule.id}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "캡슐을 받지 못했다");
      setBusy(false);
    }
  }

  const open = (id: string) => router.push(`/capsules/${id}`);

  return (
    <div className="inbox">
      <div className="toolbar">
        <h1>Inbox</h1>
        <span className="count">{capsules ? `${capsules.length} capsules` : "…"}</span>
        <span className="spacer" />
        <span className="small">SIL에서 넘어온 실패 캡슐</span>
        <Turn team="test">
        <button className="btn" onClick={() => receive("/api/v1/demo/carla-run")} disabled={busy}>CARLA 샘플 런</button>
        <button className="btn" onClick={() => receive("/api/v1/demo/cloud-sil", { workload: "cloud_overload" })} disabled={busy}
          title="클라우드 노드가 차량 ECU보다 훨씬 느렸던 실행의 실패">클라우드 과부하 실패</button>
        <button className="btn primary" data-testid="create-capsule" onClick={() => receive("/api/v1/demo/cloud-sil")} disabled={busy}
          title="같은 커밋을 클라우드 부하 아래에서 돌린 SIL 실행의 실패를 캡슐로 받는다">
          {busy ? "클라우드 SIL 실행 중…" : "클라우드 SIL 실패 가져오기"}
        </button>
        </Turn>
      </div>
      {error && <p className="error">{error}</p>}
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>상태</th>
              <th>시나리오</th>
              <th>요구사항</th>
              <th>실패 t</th>
              <th>우선 모듈</th>
              <th>rev</th>
              <th>보낸 쪽</th>
              <th>받은 시각</th>
            </tr>
          </thead>
          <tbody>
            {capsules?.length === 0 && (
              <tr><td colSpan={8} className="empty">받은 캡슐이 없다. SIL 실패 가져오기로 첫 캡슐을 받는다.</td></tr>
            )}
            {capsules?.map((capsule) => {
              const status = STATUS[capsule.status] ?? { label: capsule.status, cls: "plain" };
              return (
                <tr key={capsule.id} className="link" onClick={() => open(capsule.id)} tabIndex={0}
                  onKeyDown={(event) => { if (event.key === "Enter") open(capsule.id); }}>
                  <td><span className={`chip ${status.cls}`}>{status.label}</span></td>
                  <td className="mono">{capsule.scenario_id}</td>
                  <td>{capsule.requirement_id}</td>
                  <td className="num">{capsule.failure_time_s.toFixed(2)}s</td>
                  <td>{capsule.initial_module ?? "-"}</td>
                  <td className="num">{capsule.current_revision}</td>
                  <td className="mono muted">{capsule.owner}</td>
                  <td className="num muted">{formatTime(capsule.created_at)}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function formatTime(value?: string) {
  if (!value) return "-";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString("ko-KR", { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false });
}
