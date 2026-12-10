// The pipeline/handoff API, reached through the /v1 rewrite in next.config.js.

export type Verdict = "PASS" | "FAIL" | null;
export type Layer = "perception" | "planning" | "control" | "environment" | "none" | "shared";

export type CapsuleSummary = {
  capsule_key: string;
  status: string; // queued | running | diagnosed | failed
  scenario: string;
  title: string;
  parameter: string;
  parameter_value: number;
  seed: number;
  backend: string;
  primary_layer: Record<string, Layer>;
  verdicts: { local: Verdict; sil: Verdict };
  simulators: { local: string | null; sil: string | null };
  sil_simulator: string | null;
  created_at: string | null;
};

export type RunResult = {
  verdict: Verdict;
  simulator: string;
  contact_s: number | null;
  contact_speed_mps: number | null;
  min_gap_m: number;
  brake_request_s: number | null;
};

export type Hypothesis = { layer: Layer; claim: string; evidence_ids: string[]; confidence: number };
export type DiagnosisView = { primary_layer: Layer; summary: string; hypotheses: Hypothesis[]; meta: Record<string, unknown> };
export type Experiment = { claim: string; status: string; evidence: Record<string, unknown> | null; decided_by: string | null };

export type CapsuleView = {
  capsule_key: string;
  status: string;
  title: string;
  scenario: string;
  parameter: string;
  parameter_value: number;
  seed: number;
  backend: string;
  result: { local: RunResult; sil: RunResult };
  investigation: {
    summary: string;
    suspicions: { experiment: string; claim: string; confidence: number }[];
  } | null;
  diagnoses: Partial<Record<"rules" | "agent" | "experiments", DiagnosisView>>;
  experiments: Record<string, Experiment>;
};

export type HandoffEvent = {
  id: number;
  capsule_key: string;
  step: "PersistHypotheses" | "Approval" | "SilSimulatorResult";
  reason: string;
  scenario: string;
  parameter_value: number;
  seed: number;
  created_at: string | null;
};

export type AuditEntry = { id: number; actor: string; tool_name: string; reason: string; decision: string; created_at: string | null };

export type SimpheraRun = { run_id: string; scenario: string; simulator: string; verdict: Verdict; seed: number };

export async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, { ...init, headers: { "Content-Type": "application/json", ...(init?.headers || {}) } });
  const text = await response.text();
  let data: any = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = { detail: text };
  }
  if (!response.ok) {
    const detail = data?.detail;
    throw new Error(typeof detail === "string" ? detail : `${response.status} ${response.statusText}`);
  }
  return data as T;
}

export const LAYER: Record<string, string> = {
  perception: "인지",
  planning: "판단",
  control: "제어",
  environment: "시뮬레이터 환경",
  none: "찾지 못함",
  shared: "로컬도 실패",
};

export const EXPERIMENT_STATUS: Record<string, { label: string; tone: Tone }> = {
  supported: { label: "맞음", tone: "success" },
  rejected: { label: "아님", tone: "neutral" },
  inconclusive: { label: "판단 못 함", tone: "warning" },
  waiting_for_approval: { label: "승인 대기", tone: "accent" },
  waiting_for_result: { label: "결과 대기", tone: "warning" },
  declined: { label: "안 함", tone: "neutral" },
};

export type Tone = "accent" | "success" | "warning" | "danger" | "neutral";

/** Where the case is, in the words each team uses. */
export function stage(c: { status: string; sil_simulator?: string | null; experiments?: Record<string, Experiment> }): { label: string; tone: Tone } {
  if (c.status === "queued" || c.status === "running") return { label: "에이전트 조사 중", tone: "accent" };
  if (c.status === "failed") return { label: "조사 실패", tone: "danger" };
  const sim = c.sil_simulator ?? c.experiments?.sil_simulator_local?.status ?? null;
  if (sim === "waiting_for_approval") return { label: "개발팀 승인 대기", tone: "accent" };
  if (sim === "waiting_for_result") return { label: "테스트팀 재실행 중", tone: "warning" };
  if (sim === "declined") return { label: "재실행 안 함", tone: "neutral" };
  return { label: "결론 남", tone: "success" };
}

export function caseName(c: { title?: string; scenario: string; parameter_value: number; seed: number }) {
  return `${c.scenario} · ${trimNumber(c.parameter_value)} · seed ${c.seed}`;
}

export function trimNumber(value: number) {
  return Number.isInteger(value) ? String(value) : value.toFixed(2).replace(/0+$/, "");
}

export function formatTime(value?: string | null) {
  if (!value) return "-";
  const date = new Date(value.endsWith("Z") || value.includes("+") ? value : `${value}Z`);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString("ko-KR", { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false });
}
