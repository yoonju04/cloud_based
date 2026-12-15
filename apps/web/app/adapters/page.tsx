"use client";

import { useEffect, useState } from "react";
import { Shell } from "../../components/Shell";
import { call, type AdapterRegistry, type SimulatorCard } from "../../lib/handoff";

/** The Simulator Adapter Layer (pipeline/handoff/simadapters): read-only, from GET /v1/simulators. */
export default function AdaptersPage() {
  return (
    <Shell crumbs={<>Projects / NewEra-ADS / <b>시뮬레이터 어댑터</b></>}>
      {() => <Adapters />}
    </Shell>
  );
}

function Adapters() {
  const [reg, setReg] = useState<AdapterRegistry | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    const load = () => call<AdapterRegistry>("/v1/simulators").then((d) => { if (alive) { setReg(d); setError(null); } }).catch((e: Error) => alive && setError(e.message));
    load();
    const timer = window.setInterval(load, 5000);
    return () => { alive = false; window.clearInterval(timer); };
  }, []);

  if (error && !reg) return <p className="s-error">{error}</p>;
  if (!reg) return <p className="muted">불러오는 중…</p>;
  const [, layer, capsule, platform] = reg.layers;

  return (
    <>
      <h1>시뮬레이터 어댑터</h1>
      <p className="muted" style={{ margin: "4px 0 18px", maxWidth: 860 }}>
        분석 로직은 시뮬레이터를 직접 부르지 않고 어댑터 4개를 거쳐요. 지금 실제로 연결돼 돌아가는 건 <b>CARLA</b>와 <b>esmini</b>예요.
        <b> VEOS</b>와 <b>SIMPHERA</b>는 ASAM XIL·REST 인터페이스에 맞춰 매핑만 해 둔 통합 후보이고, 연결되지 않아서 결과를 만들지 않아요.
      </p>

      <div className="s-card ad-diagram" data-testid="adapter-diagram">
        <div className="ad-sims">
          {reg.simulators.map((s) => <SimBox key={s.id} sim={s} />)}
        </div>
        {reg.internal.map((s) => (
          <div key={s.id} className="ad-internal faint">내부 기준 월드: <b>{s.name}</b> · {s.role} · {s.live?.label}</div>
        ))}
        <div className="ad-arrow" aria-hidden>▼</div>
        <div className="ad-layer">
          <div className="ad-layer-title">{layer.title}</div>
          <div className="ad-chips">
            {(layer.items ?? []).map((i) => (
              <div key={i.id} className="ad-chip"><b>{i.name}</b><span>{i.does}</span></div>
            ))}
          </div>
        </div>
        <div className="ad-arrow" aria-hidden>▼</div>
        <div className="ad-block capsule"><b>{capsule.title}</b><span>{capsule.note}</span></div>
        <div className="ad-arrow" aria-hidden>▼</div>
        <div className="ad-block platform"><b>{platform.title}</b><span>{platform.note}</span></div>
      </div>

      <h2 style={{ margin: "22px 0 10px" }}>시뮬레이터별 어댑터 매핑</h2>
      {reg.simulators.map((s) => <SimDetail key={s.id} sim={s} />)}

      <div className="s-card flush">
        <div className="head">
          <div>
            <h2>표준 신호 (Canonical Investigation Capsule v{reg.canonical.schema_version})</h2>
            <div className="faint">어떤 시뮬레이터에서 왔든 캡슐에는 같은 이름·같은 SI 단위로 저장돼요. 분석은 이 신호만 읽어요.</div>
          </div>
        </div>
        <table className="s-table">
          <thead><tr><th>표준 이름</th><th>단위</th><th>캡슐 열</th><th>뜻</th></tr></thead>
          <tbody>
            {reg.canonical.signals.map((g) => (
              <tr key={g.name}><td className="mono">{g.name}</td><td className="mono">{g.unit || "-"}</td><td className="mono faint">{g.column}</td><td>{g.description}</td></tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="faint">설계 문서: <span className="mono">{reg.doc}</span> · 5초마다 상태 새로고침</p>
    </>
  );
}

function SimBox({ sim }: { sim: SimulatorCard }) {
  const tone = sim.connected ? (sim.live?.ok ? "success" : "warning") : "neutral";
  return (
    <div className={"ad-sim" + (sim.connected ? " on" : " off")} data-testid={"sim-" + sim.id}>
      <div className="ad-sim-name">{sim.name}</div>
      <div className="ad-sim-tag">{sim.connected ? "현재 PoC" : "통합 후보"}</div>
      <span className={"s-pill " + tone}>{sim.connected ? (sim.live?.ok ? "연결됨" : "연결됨 · 지금 꺼짐") : "미연결"}</span>
      <div className="faint ad-live">{sim.live?.label ?? "-"}</div>
    </div>
  );
}

function SimDetail({ sim }: { sim: SimulatorCard }) {
  return (
    <section className="s-card" data-testid={"detail-" + sim.id}>
      <div className="ad-detail-head">
        <div>
          <h2 style={{ margin: 0 }}>{sim.name} <span className={"s-pill " + (sim.connected ? "success" : "neutral")}>{sim.status_label}</span></h2>
          <div className="faint">{sim.role}</div>
        </div>
        <div className="faint" style={{ textAlign: "right" }}>어댑터 v{sim.adapter_version}<br />{sim.interface}</div>
      </div>
      <table className="s-table boxed" style={{ marginTop: 10 }}>
        <thead><tr><th style={{ width: 110 }}>어댑터</th><th>{sim.connected ? "하는 일" : "참조 인터페이스"}</th><th>{sim.connected ? "감싸는 기존 코드" : "상태"}</th></tr></thead>
        <tbody>
          {sim.mapping.map((m) => (
            <tr key={m.adapter}>
              <td><b>{m.adapter}</b></td>
              <td className={"ad-wrap" + (sim.connected ? "" : " mono")}>{sim.connected ? m.does : m.reference}</td>
              <td className={"ad-wrap " + (sim.connected ? "mono faint" : "faint")}>{sim.connected ? m.code : m.status}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {!sim.connected && <p className="faint" style={{ margin: "12px 0 4px" }}>아래는 연결했을 때의 계획이에요. 지금은 아무것도 실행되지 않아요.</p>}
      <dl className="s-dl wide" style={{ marginTop: sim.connected ? 12 : 4 }}>
        <dt>시나리오 형식</dt><dd>{sim.capabilities.scenario_formats.join(" · ")}</dd>
        <dt>{sim.connected ? "실행 방식" : "실행 방식 (계획)"}</dt><dd>{sim.capabilities.execution.map((e) => (e === "sync" ? "동기 실행" : "작업 큐")).join(" · ")}{sim.capabilities.can_stop ? " · 중단 가능" : " · 중단 없음"}</dd>
        <dt>신호</dt><dd>{sim.capabilities.telemetry}</dd>
        <dt>영상</dt><dd>{sim.capabilities.video}</dd>
        {sim.capabilities.sensors && <><dt>센서</dt><dd>{sim.capabilities.sensors}</dd></>}
        <dt>참고</dt>
        <dd>{sim.references.map((r, i) => <span key={r.url}>{i > 0 && " · "}<a href={r.url} target="_blank" rel="noreferrer">{r.title}</a></span>)}</dd>
      </dl>
      {sim.notes.length > 0 && <ul className="ad-notes">{sim.notes.map((n) => <li key={n}>{n}</li>)}</ul>}
    </section>
  );
}
