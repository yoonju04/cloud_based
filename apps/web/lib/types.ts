export type GraphNode = {
  id: string;
  label: string;
  role: string;
  anomaly_score: number;
  summary: string;
};

export type GraphEdge = {
  source: string;
  target: string;
  kind: string;
  latency_s: number;
};

export type Signal = {
  t: number;
  topic: string;
  value: number | string;
};

export type Hypothesis = {
  id: string;
  dedupe_key: string;
  target_module: string;
  statement: string;
  prediction: string | null;
  state: string;
  state_label: string;
  rationale: string;
  source: string;
};

export type Experiment = {
  id: string;
  dedupe_key: string;
  name: string;
  mode: string;
  execution_status: string;
  verdict: string | null;
  approval_status: string;
  parent_experiment_id: string | null;
  phase: string;
  hypothesis_id: string | null;
  changeset?: Record<string, unknown>;
  result: { summary?: string; implementation?: string; note?: string; variability?: string };
};

export type A2A = {
  id: string;
  requester: string;
  topic: string;
  t_start: number;
  t_end: number;
  reason: string;
  decision: string;
  decision_reason: string;
  status: string;
  presigned_url: string | null;
  expires_in: number | null;
  resulting_revision: number | null;
};

export type HandoffDoc = {
  to_team: string;
  confirmed_facts: string[];
  uncertainties: string[];
  remaining_work: string[];
  root_cause: string | null;
  implementation: string;
};

export type CapsuleView = {
  capsule: {
    id: string;
    status: string;
    owner: string;
    current_revision: number;
    flow_state: string;
    root_cause: string | null;
    requirement_id: string;
    scenario_id: string;
    failure_time_s: number;
    observed_behavior: string;
    initial_module: string | null;
    created_at?: string;
  };
  root_cause: string | null;
  document: {
    revision: number;
    root_cause: null | string;
    window: { t_start: number; t_end: number };
    selection_tags: string[];
    failure_context: {
      requirement_id: string;
      scenario_id: string;
      failure_time_s: number;
      observed_behavior: string;
      expected_behavior: string;
      min_ttc_s: number;
      ttc_limit_s: number;
    };
    initial_hypothesis: { statement: string; target_module: string | null; status_label: string };
    graph: { nodes: GraphNode[]; edges: GraphEdge[] };
    signals: Signal[];
    manifest: {
      seed: number;
      ego_speed_kmh: number;
      cut_in_distance_m: number;
      lead_decel_mps2: number;
    };
  };
  hypotheses: Hypothesis[];
  experiments: Experiment[];
  a2a: A2A[];
  handoff: null | {
    id: string;
    acceptance_status: string;
    document: HandoffDoc;
    notification: { receipts: { channel: string; delivered: boolean; todo: string }[] };
  };
  audit: { asl_state: string }[];
};

export type CapsuleSummary = CapsuleView["capsule"];
