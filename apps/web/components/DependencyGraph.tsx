import type { GraphEdge, GraphNode } from "../lib/types";

const POS: Record<string, [number, number]> = {
  environment: [24, 24],
  sensor: [24, 132],
  ground_truth: [24, 240],
  perception: [230, 90],
  planning: [430, 90],
  control: [630, 90],
  vehicle: [830, 36],
  requirement: [830, 168],
};

export function DependencyGraph({ nodes, edges }: { nodes: GraphNode[]; edges: GraphEdge[] }) {
  const byId = new Map(nodes.map((node) => [node.id, node]));
  return (
    <svg viewBox="0 0 1040 340" role="img" aria-label="모듈 의존 그래프">
      {edges.map((edge, index) => {
        const from = center(edge.source);
        const to = center(edge.target);
        if (!from || !to) return null;
        return (
          <line
            key={`${edge.source}-${edge.target}-${index}`}
            x1={from[0]}
            y1={from[1]}
            x2={to[0]}
            y2={to[1]}
            stroke={edge.kind === "compares" ? "#1f6f6a" : "#c8bba6"}
            strokeDasharray={edge.kind === "compares" ? "4 4" : undefined}
          />
        );
      })}
      {nodes.map((node) => {
        const pos = POS[node.id];
        if (!pos) return null;
        const hot = node.anomaly_score >= 0.4;
        return (
          <g key={node.id}>
            <rect
              x={pos[0]}
              y={pos[1]}
              width="160"
              height="78"
              rx="12"
              fill={node.role === "failure" ? "#1c1915" : hot ? "#b5461f" : "#fffdf8"}
              stroke="#e2d9c8"
            />
            <text x={pos[0] + 12} y={pos[1] + 22} fontSize="14" fill={node.role === "failure" || hot ? "#fff7f2" : "#1c1915"}>
              {node.label}
            </text>
            <text x={pos[0] + 12} y={pos[1] + 42} fontSize="11" fill={node.role === "failure" || hot ? "#f4e2d6" : "#5e584f"}>
              {node.role === "reference" ? "정답 비교" : `이상 ${node.anomaly_score.toFixed(2)}`}
            </text>
            <text x={pos[0] + 12} y={pos[1] + 60} fontSize="10" fill={node.role === "failure" || hot ? "#f4e2d6" : "#5e584f"}>
              {trim(node.summary, 18)}
            </text>
          </g>
        );
      })}
      <title>{[...byId.keys()].join(", ")}</title>
    </svg>
  );
}

function center(id: string): [number, number] | null {
  const pos = POS[id];
  if (!pos) return null;
  return [pos[0] + 80, pos[1] + 39];
}

function trim(text: string, size: number) {
  return text.length > size ? `${text.slice(0, size)}…` : text;
}
