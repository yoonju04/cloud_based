"use client";

import type { CaseVideos, Dispatch } from "../lib/handoff";
import { EVIDENCE_LABEL } from "../lib/handoff";
import { useSweeps } from "./Sweep";

export const TRIAGE: Record<string, { label: string; tone: string; hint: string }> = {
  product_defect: { label: "제품 결함 (개발팀 수정 필요)", tone: "danger", hint: "코드·제어 로직을 고쳐야 하는 문제예요" },
  sim_difference: { label: "시뮬레이터·환경 차이", tone: "warning", hint: "시뮬레이터나 환경 조건 때문에 생긴 차이로 보여요" },
  test_issue: { label: "테스트 문제 (시나리오·설정 오류)", tone: "neutral", hint: "시나리오나 설정이 잘못됐을 수 있어요" },
  undecided: { label: "판단 보류 (추가 확인 필요)", tone: "neutral", hint: "더 확인해야 판단할 수 있어요" },
};
export type Report = {
  title: string; expected: string; actual: string; frequency: string;
  repro: { scenario: string; version: string; seed: string; simulator: string; parameter: string };
  auto: { title: boolean; expected: boolean; actual: boolean; frequency: boolean; repro: Record<string, boolean> };
};
export type TriageState = { verdict: string | null; reason: string };
const REPRO_LABEL: [keyof Report["repro"], string][] = [["scenario", "시나리오"], ["version", "코드 버전"], ["seed", "seed"], ["simulator", "시뮬레이터"], ["parameter", "바꾼 값"]];

const Auto = () => <span className="s-pill neutral tr-auto" title="이 케이스에 저장된 실제 값으로 채웠어요. 고치면 사라져요">자동 입력</span>;

/** 실패 판정 + 결함 보고서: the test engineer's call on the failure and the report that goes to the dev team with the capsule. */
export function TriageEditor({ triage, report, editable, onTriage, onReport }: {
  triage: TriageState; report: Report | null; editable: boolean; onTriage: (t: TriageState) => void; onReport: (r: Report) => void;
}) {
  const text = (name: "title" | "expected" | "actual" | "frequency", value: string) => {
    if (report) onReport({ ...report, [name]: value, auto: { ...report.auto, [name]: false } });
  };
  const repro = (name: keyof Report["repro"], value: string) => {
    if (report) onReport({ ...report, repro: { ...report.repro, [name]: value }, auto: { ...report.auto, repro: { ...report.auto.repro, [name]: false } } });
  };
  return (
    <section className="s-card" data-testid="triage-editor">
      <h2>실패 판정 · 결함 보고서</h2>
      <div className="bd-field">
        <span className="bd-label">실패 판정</span>
        <div className="bd-choices tr-choices" role="radiogroup" aria-label="실패 판정">
          {Object.entries(TRIAGE).map(([k, v]) => (
            <label key={k} title={v.hint}><input type="radio" name="triage" checked={triage.verdict === k} disabled={!editable} onChange={() => onTriage({ ...triage, verdict: k })} /> {v.label}</label>
          ))}
        </div>
        {!triage.verdict && editable && <span className="faint">아직 판정하지 않았어요 (안 정하고 보내도 돼요)</span>}
      </div>
      <label className="bd-field">
        <span className="bd-label">판정 근거</span>
        <textarea className="s-input" rows={2} maxLength={1000} value={triage.reason} disabled={!editable} data-testid="triage-reason" placeholder="왜 그렇게 판단했는지 짧게 적어 주세요"
          onChange={(e) => onTriage({ ...triage, reason: e.target.value })} />
      </label>
      {report ? (
        <>
          <label className="bd-field">
            <span className="bd-label">제목 {report.auto.title && <Auto />}</span>
            <input className="s-input" maxLength={120} value={report.title} disabled={!editable} data-testid="report-title" onChange={(e) => text("title", e.target.value)} />
          </label>
          <div className="bd-field">
            <span className="bd-label">재현 조건</span>
            <div className="tr-repro">
              {REPRO_LABEL.map(([k, label]) => (
                <label key={k}><span className="faint">{label} {report.auto.repro[k] && <Auto />}</span>
                  <input className="s-input" maxLength={200} value={report.repro[k]} disabled={!editable} onChange={(e) => repro(k, e.target.value)} aria-label={"재현 조건 " + label} /></label>
              ))}
            </div>
          </div>
          <label className="bd-field">
            <span className="bd-label">기대 결과 {report.auto.expected && <Auto />}</span>
            <textarea className="s-input" rows={2} maxLength={600} value={report.expected} disabled={!editable} data-testid="report-expected" onChange={(e) => text("expected", e.target.value)} />
          </label>
          <label className="bd-field">
            <span className="bd-label">실제 결과 {report.auto.actual && <Auto />}</span>
            <textarea className="s-input" rows={3} maxLength={800} value={report.actual} disabled={!editable} data-testid="report-actual" onChange={(e) => text("actual", e.target.value)} />
          </label>
          <label className="bd-field">
            <span className="bd-label">재현 빈도</span>
            <input className="s-input" maxLength={300} value={report.frequency} disabled={!editable} data-testid="report-frequency" placeholder="예: 3번 중 3번 같은 결과" onChange={(e) => text("frequency", e.target.value)} />
          </label>
        </>
      ) : <p className="faint">보고서 기본값을 불러오는 중…</p>}
    </section>
  );
}

/** The evidence a report points to: the videos and logs chosen for the capsule, and any boundary search attached to it. */
export function EvidenceLinks({ capsuleKey, evidence, vids }: { capsuleKey: string; evidence: Dispatch["evidence"]; vids: CaseVideos | null }) {
  const { sweeps } = useSweeps(capsuleKey, false);
  const v1 = vids?.versions?.v1;
  const urls: Partial<Record<keyof Dispatch["evidence"], string | undefined>> = {
    cloud_video: v1?.sil_carla?.url ?? v1?.sil_esmini?.url, local_video: v1?.local_python?.url ?? v1?.local_esmini?.url,
  };
  const on = (Object.keys(EVIDENCE_LABEL) as (keyof Dispatch["evidence"])[]).filter((k) => evidence?.[k]);
  return (
    <ul className="tr-evidence" data-testid="report-evidence">
      {on.map((k) => <li key={k}>{urls[k] ? <a href={urls[k]} target="_blank" rel="noreferrer">{EVIDENCE_LABEL[k]}</a> : EVIDENCE_LABEL[k]}</li>)}
      {(sweeps ?? []).map((s) => (
        <li key={s.id}>경계 탐색: {s.label} {s.start}~{s.end} ({s.total}점)
          {s.boundary.length > 0 ? " · 경계 구간 " + s.boundary.map((b) => b.from + "~" + b.to).join(", ") : s.done ? " · 판정이 바뀐 구간 없음" : " · 진행 중"}</li>
      ))}
      {on.length === 0 && (sweeps ?? []).length === 0 && <li className="faint">고른 증거 없음</li>}
    </ul>
  );
}

/** Read-only, for the dev team: the verdict and the report at the top of the received capsule. */
export function TriageSummary({ capsuleKey, d, vids }: { capsuleKey: string; d: Dispatch; vids: CaseVideos | null }) {
  const t = d.triage?.verdict ? TRIAGE[d.triage.verdict] : null;
  const r = d.report;
  if (!t && !r) return null;
  return (
    <div className="tr-summary" data-testid="triage-summary">
      <div className="chg-head">
        <b>테스트팀의 실패 판정</b>
        {t ? <span className={"s-pill " + t.tone} data-testid="triage-verdict">{t.label}</span> : <span className="faint">판정 안 함</span>}
      </div>
      {d.triage?.reason && <p className="rc-notes" style={{ margin: "6px 0" }}>{d.triage.reason}</p>}
      {r && (
        <div className="tr-report">
          <div style={{ margin: "10px 0 4px", fontWeight: 600, textTransform: "none", fontSize: 14 }}>{r.title || "결함 보고서"}</div>
          <table className="s-table boxed tr-table">
            <tbody>
              <tr><th>재현 조건</th><td>{REPRO_LABEL.filter(([k]) => r.repro[k]).map(([k, label]) => <div key={k}><span className="faint">{label}</span> {r.repro[k]} {r.auto.repro[k] && <Auto />}</div>)}</td></tr>
              <tr><th>기대 결과</th><td style={{ whiteSpace: "pre-wrap" }}>{r.expected || <span className="faint">-</span>} {r.expected && r.auto.expected && <Auto />}</td></tr>
              <tr><th>실제 결과</th><td style={{ whiteSpace: "pre-wrap" }}>{r.actual || <span className="faint">-</span>} {r.actual && r.auto.actual && <Auto />}</td></tr>
              <tr><th>재현 빈도</th><td>{r.frequency || <span className="faint">-</span>}</td></tr>
              <tr><th>증거</th><td><EvidenceLinks capsuleKey={capsuleKey} evidence={d.evidence} vids={vids} /></td></tr>
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
