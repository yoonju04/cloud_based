"use client";

import { useEffect, useRef, useState } from "react";
import { call } from "../lib/handoff";
import type { Role } from "../lib/account";

export type AgentAction = { id: string; label: string; target?: { path: string; line: number } };
type Msg = { role: "user" | "assistant"; content: string; actions?: AgentAction[] };
type Reply = { reply: string; actions: AgentAction[]; model: string };

const STARTERS: Record<Role, string[]> = {
  dev: ["어디를 고쳐야 해?", "왜 SIL에서만 부딪혔어?", "결과 수치 알려줘", "다른 후보도 있어?"],
  test: ["무슨 케이스야?", "로컬이랑 SIL 조건 차이는?", "다음에 뭐 해?", "결과 수치 알려줘"],
};

/**
 * The case agent, docked on the right edge like the assistant panel in the AWS console: a thin rail
 * while closed, a full-height chat that pushes the page aside while open.
 */
export function AgentChat({ caseKey, role, open, onOpen, onClose, onAction, turnKey }: {
  caseKey: string; role: Role; open: boolean; onOpen: () => void; onClose: () => void; onAction: (action: AgentAction) => void; turnKey: string;
}) {
  const store = "agent.chat." + caseKey + "." + role;
  const [msgs, setMsgs] = useState<Msg[]>([]);
  const [model, setModel] = useState("");
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [unread, setUnread] = useState(false);
  const end = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLTextAreaElement>(null);

  // The conversation lasts for the browser session, per case and team.
  useEffect(() => {
    const saved = window.sessionStorage.getItem(store);
    setMsgs(saved ? (JSON.parse(saved) as Msg[]) : []);
  }, [store]);
  useEffect(() => { if (msgs.length) window.sessionStorage.setItem(store, JSON.stringify(msgs)); }, [store, msgs]);

  /** `hidden` is a question sent to the agent but not shown in the thread (a stage change). */
  async function send(history: Msg[], hidden?: string) {
    setBusy(true); setError(null);
    try {
      const out = await call<Reply>("/v1/capsules/" + caseKey + "/chat", {
        method: "POST",
        body: JSON.stringify({ role, messages: [...history.map(({ role: r, content }) => ({ role: r, content })), ...(hidden ? [{ role: "user", content: hidden }] : [])].slice(-20) }),
      });
      // The greeting never calls the model, so it says nothing about whether one is connected.
      setModel(history.length || hidden ? out.model : "");
      setMsgs([...history, { role: "assistant", content: out.reply, actions: out.actions }]);
      if (!open) setUnread(true);
    } catch (e) {
      setError(e instanceof Error ? e.message : "답을 받지 못했어요");
    } finally { setBusy(false); }
  }

  // First open: the agent starts with what it knows about the case.
  useEffect(() => {
    if (open && msgs.length === 0 && !busy && !window.sessionStorage.getItem(store)) send([]);
  }, [open, msgs.length]);  // eslint-disable-line react-hooks/exhaustive-deps

  // When the case moves to a new stage, the agent says so in the thread.
  const lastTurn = useRef(turnKey);
  useEffect(() => {
    if (lastTurn.current === turnKey) return;
    lastTurn.current = turnKey;
    if (msgs.length) send(msgs, "상태가 바뀌었어. 지금 진행 상태 알려줘.");
  }, [turnKey]);  // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => { if (open) { setUnread(false); input.current?.focus(); } }, [open]);
  useEffect(() => { end.current?.scrollIntoView({ block: "end" }); }, [msgs, busy, open]);

  function submit(q: string) {
    const question = q.trim();
    if (!question || busy) return;
    setText("");
    const history: Msg[] = [...msgs, { role: "user", content: question }];
    setMsgs(history);
    send(history);
  }

  function reset() {
    window.sessionStorage.removeItem(store);
    setMsgs([]);
    send([]);
  }

  return (
    <>
      <button className={"agx-rail" + (open ? " hidden" : "")} onClick={onOpen} aria-label="AI 에이전트 열기" title="AI 에이전트">
        <span className="agx-rail-ico">✦</span>
        <span className="agx-rail-lbl">AI 에이전트</span>
        {unread && <span className="agx-rail-dot" />}
      </button>
      <aside className={"agx" + (open ? " open" : "")} aria-label="AI 에이전트" aria-hidden={!open}>
        <header className="agx-head">
          <span className="agx-ico">✦</span>
          <b>AI 에이전트</b>
          <span className="s-spacer" />
          <button className="s-btn ghost small" onClick={reset} title="새 대화">새 대화</button>
          <button className="s-btn ghost small" onClick={onClose} aria-label="닫기">✕</button>
        </header>

        <div className="agx-log" role="log" aria-live="polite">
          {msgs.map((m, i) => (
            <div key={i} className={"agx-msg " + m.role}>
              {m.role === "assistant" && <span className="agx-av" aria-hidden>✦</span>}
              <div className="agx-bubble-wrap">
                <div className="agx-bubble">{m.role === "assistant" ? inline(m.content) : m.content}</div>
                {m.role === "assistant" && m.actions && m.actions.length > 0 && i === msgs.length - 1 && (
                  <div className="agx-acts">
                    {m.actions.map((a, j) => (
                      <button key={a.id} className={"s-btn small" + (j === 0 && (a.id === "apply" || a.id === "rerun") ? " primary" : "")} onClick={() => onAction(a)}>{a.label}</button>
                    ))}
                  </div>
                )}
              </div>
            </div>
          ))}
          {busy && (
            <div className="agx-msg assistant">
              <span className="agx-av" aria-hidden>✦</span>
              <div className="agx-bubble agx-typing" aria-label="답하는 중"><i /><i /><i /></div>
            </div>
          )}
          {error && <div className="agx-err" title={error}>답을 받지 못했어요 <button className="s-btn ghost small" onClick={() => send(msgs)}>다시 시도</button></div>}
          {!busy && msgs.length <= 1 && (
            <div className="agx-starters">
              {STARTERS[role].map((q) => <button key={q} className="agx-chip" onClick={() => submit(q)}>{q}</button>)}
            </div>
          )}
          <div ref={end} />
        </div>

        <form className="agx-input" onSubmit={(e) => { e.preventDefault(); submit(text); }}>
          <textarea ref={input} rows={2} value={text} placeholder="이 케이스에 대해 물어보세요"
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); submit(text); } }} />
          <button className="s-btn primary small" type="submit" disabled={busy || !text.trim()} aria-label="보내기">↑</button>
        </form>
        <div className="agx-foot faint">{modelName(model)}</div>
      </aside>
    </>
  );
}

/** Models write **bold** and `code`; the bubble shows them as such, and nothing else of markdown. */
function inline(text: string) {
  return text.split(/(\*\*[^*\n]+\*\*|`[^`\n]+`)/g).map((part, i) =>
    part.startsWith("**") && part.endsWith("**") && part.length > 4 ? <b key={i}>{part.slice(2, -2)}</b>
      : part.startsWith("`") && part.endsWith("`") && part.length > 2 ? <code key={i}>{part.slice(1, -1)}</code>
        : part);
}

/** "global.anthropic.claude-opus-4-6-v1" reads as "Claude Opus 4.6 · Bedrock". */
function modelName(model: string) {
  if (!model) return " ";
  if (model === "mock") return "규칙 기반 응답 (모델 미연결)";
  const m = /claude-([a-z]+)-(\d+)-(\d+)/.exec(model);
  if (m) return "Claude " + m[1][0].toUpperCase() + m[1].slice(1) + " " + m[2] + "." + m[3] + (model.includes("anthropic.") ? " · Bedrock" : "");
  return model;
}
