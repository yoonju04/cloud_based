"use client";

import { useEffect, useMemo, useRef, useState } from "react";

/** A light in-browser editor: line numbers, highlighted lines, plain textarea editing. */
export function CodePane({ path, source, highlight = [], changed = [], editable, onChange, height = 420, jump }: {
  path: string; source: string; highlight?: number[]; changed?: number[]; editable: boolean; onChange?: (source: string) => void; height?: number;
  /** Scroll to this line and flash it; n changes on every request, so asking for the same line again works. */
  jump?: { line: number; n: number };
}) {
  const lines = useMemo(() => source.split("\n"), [source]);
  const box = useRef<HTMLDivElement>(null);
  const first = highlight.length ? Math.min(...highlight) : changed.length ? Math.min(...changed) : 1;
  const hl = new Set(highlight), ch = new Set(changed);
  const LH = 19;

  // Bring the first highlighted line into view once per file.
  useEffect(() => { if (box.current) box.current.scrollTop = Math.max(0, (first - 6) * LH); }, [path, first]);

  const [flash, setFlash] = useState<number | null>(null);
  useEffect(() => {
    if (!jump || !box.current) return;
    box.current.scrollTop = Math.max(0, (jump.line - 6) * LH);
    setFlash(jump.line);
    const t = window.setTimeout(() => setFlash(null), 1600);
    return () => window.clearTimeout(t);
  }, [jump?.n, path]); // eslint-disable-line react-hooks/exhaustive-deps
  const cls = (i: number) => (hl.has(i + 1) ? "hl " : "") + (ch.has(i + 1) ? "ch " : "") + (flash === i + 1 ? "flash" : "");

  return (
    <div className="cp" style={{ height }} ref={box}>
      <div className="cp-gutter" aria-hidden>
        {lines.map((_, i) => <div key={i} className={cls(i)}>{i + 1}</div>)}
      </div>
      <div className="cp-code">
        <pre aria-hidden>
          {lines.map((line, i) => <div key={i} className={cls(i)}>{line || " "}</div>)}
        </pre>
        {editable && (
          <textarea spellCheck={false} wrap="off" value={source} aria-label={path + " 편집"} data-testid="code-editor"
            style={{ height: lines.length * LH + 16 }} onChange={(e) => onChange?.(e.target.value)} />
        )}
      </div>
    </div>
  );
}

/** Same change the backend makes for a suggestion (codeflow.with_constant). */
export function withConstant(source: string, name: string, value: string) {
  return source.replace(new RegExp("^(" + name + "\\s*=\\s*)[^#\\s]+", "m"), "$1" + value);
}
