import type { Signal } from "../lib/types";

export function SignalChart({ signals }: { signals: Signal[] }) {
  const planned = series(signals, "planning.target_decel_mps2");
  const required = series(signals, "sim.required_decel_mps2");
  const points = planned.length ? planned : required;
  if (!points.length) return <p className="muted">감속 신호가 없다.</p>;
  const width = 640;
  const height = 180;
  const pad = 28;
  const t0 = points[0].t;
  const t1 = points[points.length - 1].t || t0 + 1;
  const maxY = 8;
  const x = (t: number) => pad + ((t - t0) / (t1 - t0)) * (width - pad * 2);
  const y = (value: number) => height - pad - (value / maxY) * (height - pad * 2);
  return (
    <svg viewBox={`0 0 ${width} ${height}`} role="img" aria-label="목표 감속과 필요 감속">
      <line x1={pad} y1={height - pad} x2={width - pad} y2={height - pad} stroke="#e2d9c8" />
      <polyline fill="none" stroke="#1f6f6a" strokeWidth="2" points={required.map((p) => `${x(p.t)},${y(p.value)}`).join(" ")} />
      <polyline fill="none" stroke="#b5461f" strokeWidth="2" points={planned.map((p) => `${x(p.t)},${y(p.value)}`).join(" ")} />
      <text x={pad} y={16} fontSize="12" fill="#1f6f6a">필요 감속</text>
      <text x={pad + 70} y={16} fontSize="12" fill="#b5461f">판단 목표</text>
    </svg>
  );
}

function series(signals: Signal[], topic: string) {
  return signals
    .filter((sample) => sample.topic === topic && typeof sample.value === "number")
    .map((sample) => ({ t: sample.t, value: Number(sample.value) }))
    .sort((a, b) => a.t - b.t);
}
