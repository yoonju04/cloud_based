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
  stage?: Stage;
  version?: string | null;
  round?: number | null;
  sources?: Record<string, string>;
  kpi?: { local: Kpi; sil: Kpi };
  headline?: string | null;
  dispatch?: { state: "draft" | "sent"; severity: string | null; sent_by: string | null; sent_at: string | null } | null;
};

/** Where a case is in the dev <-> test loop, and whose turn it is (pipeline/handoff/codeflow.py). */
export type Stage = { index: number; state: string; turn: "dev" | "test" | null; label: string; tone: Tone };

export type Kpi = {
  verdict: Verdict; collision: boolean; contact_s: number | null; contact_speed_mps: number | null;
  min_gap_m: number | null; brake_request_s: number | null; phantom_brake: boolean; simulator: string;
};

export type Suggestion = { path: string; name: string; from: string; to: string; why: string; verified: string; passes: boolean; patch: string; result: { local: Kpi; sil: Kpi } };

export type Analysis = {
  version: string; at: string; author: string; evidence_from: string; headline: string; timeline: string[];
  divergence: { t: number; signal: string; local: number; sil: number } | null;
  conditions: { key: string; label: string; local: string; sil: string }[];
  cause: { kind: string; text: string }; proofs: string[];
  suspect: { path: string; symbol: string; lines: number[]; definition_line: number } | null;
  suggestion: Suggestion | null;
  alternatives: { path: string; name: string; to: string; passes: boolean; sil: Kpi }[];
  kpi: { local: Kpi; sil: Kpi }; narrative?: string;
  // Added later; older analyses have only the sentences above.
  experiments?: { test: string; result: string; means: string; key: boolean }[]; decisive?: string[]; onset?: { local: number | null; sil: number | null };
};

export type CodeVersion = { version: string; commit: string; label: string; patch: string; changed: { path: string; lines: number[] }[]; by: string; why: string; at: string; based_on?: string; origin?: string };

/** A recorded simulator video (pipeline/handoff/videos.py). It ran exactly the code with this code_sha. */
export type VideoEntry = {
  id: string; file: string; scenario: string; value: number | null; seed: number; level: "local" | "sil"; simulator_kind: "carla" | "esmini" | "python";
  simulator: string; simulator_label: string; stack_settings: Record<string, string>; settings_label: string; code_sha: string;
  verdict: Verdict; contact_s: number | null; contact_speed_mps: number | null; min_gap_m: number | null; brake_request_s: number | null;
  t0: number; fps: number; duration_s: number; how: string; recorded_at: string;
  url: string; bytes: number; source: "carla_runner" | "esmini_renderer" | "local_renderer"; source_label: string; seeded: boolean;
  capsule_key: string | null; version: string | null; object_key: string;
};
export type VersionVideos = { code_sha: string; sil_carla: VideoEntry | null; sil_esmini: VideoEntry | null; local_esmini: VideoEntry | null; local_python?: VideoEntry | null };
export type CaseVideos = {
  versions: Record<string, VersionVideos>; note: string;
  renderer: { available: boolean; reason: string; rendering: string[]; error: string | null };
};
export type CarlaCheck = { verdict: Verdict; contact_s: number | null; contact_speed_mps?: number | null; min_gap_m: number | null; simulator_label: string; id: string; seeded?: boolean };

export type UploadResult = {
  id: string; filename: string; kind: "py" | "ipynb"; at: string; version: string; by?: string; cells: number[];
  mapping: { from: string; cell: number | null; path: string; mode: "whole" | "merged"; how: string; symbols: string[]; added: string[] }[];
  changed: { path: string; lines: number[]; symbols: string[]; constants: { name: string; from: string; to: string; line: number }[]; diff: string }[];
  files: Record<string, string>; code_sha: string; passes: boolean; effect: string;
  kpi: { upload: { local: Kpi; sil: Kpi }; current: { local?: Kpi; sil?: Kpi } };
  analysis: {
    author: string; headline: string; summary: string[]; explain: string[];
    gate: { function: string; line: number; code: string; uses: string[]; lines: number[] } | null;
    suggestion: (Suggestion & { line: number; files: Record<string, string> }) | null;
    alternatives: { name: string; to: string; passes: boolean; sil: Kpi }[];
  };
  videos: { sil: VideoEntry | null; local: VideoEntry | null };
};
export type Rerun = { id: string; version: string; source: "server" | "carla_pc"; simulator: string; kpi: { local?: Kpi; sil: Kpi }; verdict: Verdict; by: string; at: string };

export type Flow = {
  package: {
    version: string; commit: string; label: string; stack: string; diff_summary: string;
    files: { path: string; sha: string; lines: number }[];
    scenario: string; title: string; parameter: string; parameter_value: number; seed: number;
    simulators: { local: string; sil: string }; realism: Record<string, Record<string, unknown>>;
  };
  current: string; state: string; round: number;
  versions: CodeVersion[]; reruns: Rerun[]; analyses: Analysis[]; uploads?: UploadResult[];
  carla: { file: string; bundle: string; command: string };
};

export type ReplayTick = { t: number; ego_speed: number; request: number; visible: string[]; sensor_frame: boolean; cars: Record<string, { gap: number; lateral: number; speed: number }> };
export type ReplayRun = { id: string; version: string; label: string; simulator: string; source?: string; kpi: Kpi; ticks: ReplayTick[] };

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

/** Which simulator adapter produced a run (pipeline/handoff/simadapters). recorded=false: read off the run's simulator label (older capsules). */
export type AdapterStamp = { simulator_id: string; adapter: string; adapter_version: string; simulator_label: string; canonical_schema: string; recorded?: boolean };

export type SimulatorCard = {
  id: string; name: string; adapter_version: string; status: "poc_connected" | "internal" | "integration_candidate"; status_label: string; connected: boolean;
  role: string; interface: string;
  capabilities: { scenario_formats: string[]; execution: ("sync" | "queue")[]; can_stop: boolean; telemetry: string; video: string; conditions: string[]; sensors: string };
  mapping: { adapter: string; does?: string; code?: string; reference?: string; status?: string }[];
  references: { title: string; url: string }[]; notes: string[]; adapters: Record<string, string>; signal_map: Record<string, string>;
  live: { ok: boolean; label: string; [k: string]: unknown } | null;
};

export type AdapterRegistry = {
  layers: { id: string; title: string; note: string; items?: { id: string; name: string; does: string }[] }[];
  simulators: SimulatorCard[]; internal: SimulatorCard[];
  canonical: { schema_version: string; signals: { name: string; unit: string; column: string; description: string }[]; metrics: Record<string, string> };
  doc: string;
};

export type CapsuleView = {
  capsule_key: string;
  status: string;
  title: string;
  scenario: string;
  parameter: string;
  parameter_value: number;
  seed: number;
  backend: string;
  adapters?: { local: AdapterStamp | null; sil: AdapterStamp | null };
  result: { local: RunResult; sil: RunResult };
  investigation: {
    summary: string;
    suspicions: { experiment: string; claim: string; confidence: number }[];
  } | null;
  diagnoses: Partial<Record<"rules" | "agent" | "experiments", DiagnosisView>>;
  experiments: Record<string, Experiment>;
  flow: Flow | null;
  stage: Stage;
  sources: Record<string, string>;
  dispatch?: Dispatch | null;
  llm?: { provider: string; real: boolean };
};

/** The capsule as the test team bundles it (pipeline/handoff/workflow.py: start_draft / update_dispatch / send_dispatch / run_capsule). */
export type CapsuleRun = {
  id: string; target: "carla" | "local"; version: string; by: string; at: string; state?: string; job_id?: string;
  simulator?: string; verdict?: Verdict; contact_s?: number | null; min_gap_m?: number | null; fail_reason?: string | null; error?: string;
  video?: { id: string; url: string; simulator_label: string; duration_s: number; source_label: string; how: string }; video_error?: string;
};
export type Dispatch = {
  state: "draft" | "sent"; notes: string; severity: "high" | "medium" | "low"; exclude_files: string[];
  evidence: Record<"cloud_video" | "local_video" | "telemetry" | "run_log" | "local_package", boolean>;
  run?: { target: "carla" | "local" | "both"; repeats: number | null };  // older rows only; not used any more
  triage?: { verdict: string | null; reason: string }; report?: import("../components/Triage").Report;
  created_by: string; created_at: string; sent_by?: string | null; sent_at?: string | null;
  history: { at: string; by: string; what: string }[]; runs: CapsuleRun[];
};
export const SEVERITY: Record<string, { label: string; tone: Tone }> = {
  high: { label: "높음", tone: "danger" }, medium: { label: "보통", tone: "warning" }, low: { label: "낮음", tone: "neutral" },
};
export const EVIDENCE_LABEL: Record<keyof Dispatch["evidence"], string> = {
  cloud_video: "클라우드 SIL(CARLA) 영상", local_video: "로컬 실행 영상", telemetry: "주행 기록(텔레메트리)", run_log: "실행 로그", local_package: "로컬 재현 패키지",
};

export type HandoffEvent = {
  id: number;
  capsule_key: string;
  step: "PersistHypotheses" | "Approval" | "SilSimulatorResult" | "AnalysisReady" | "VersionSent" | "RerunDone" | "CapsuleSent";
  reason: string;
  scenario: string;
  parameter_value: number;
  seed: number;
  created_at: string | null;
};

export type AuditEntry = { id: number; task_id?: string; actor: string; tool_name: string; reason: string; decision: string; created_at: string | null; arguments?: Record<string, unknown>; result?: unknown };

export type SimpheraRun = {
  run_id: string; file: string; scenario: string; simulator: string; verdict: Verdict; seed: number;
  contact_s: number | null; contact_speed_mps: number | null; min_gap_m: number | null; brake_request_s: number | null; case_key: string | null;
};

export const TEAM: Record<"dev" | "test", string> = { dev: "개발팀", test: "테스트팀" };
export const SCENARIO_TITLE: Record<string, string> = { cut_in: "끼어든 차가 급제동", hidden_stopped_car: "앞차에 가려진 정지 차량" };

/** "내 차례" or "○○팀 차례" for a stage owner. */
export function turnLabel(turn: "dev" | "test" | null | undefined, role: "dev" | "test") {
  if (!turn) return null;
  return turn === role ? "내 차례" : `${TEAM[turn]} 차례`;
}

export function shortSim(name?: string | null) {
  if (!name) return "-";
  if (name.startsWith("python")) return "Python 월드";
  if (name.toLowerCase().startsWith("carla")) return "CARLA 0.9.16";
  if (name.toLowerCase().startsWith("esmini")) return "esmini";
  return name.split(" ")[0];
}

export function kpiText(k?: Kpi | null) {
  if (!k) return "-";
  return k.collision ? `충돌 ${k.contact_s}초 · 상대속도 ${k.contact_speed_mps} m/s` : `최소 간격 ${k.min_gap_m} m${k.phantom_brake ? " · 이유 없는 조기 제동" : ""}`;
}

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
export function stage(c: { status: string; sil_simulator?: string | null; experiments?: Record<string, Experiment>; stage?: Stage }): { label: string; tone: Tone } {
  if (c.stage) return { label: c.stage.label, tone: c.stage.tone };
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
