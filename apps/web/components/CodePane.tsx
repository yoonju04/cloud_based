"use client";

import { useEffect, useMemo, useRef } from "react";

/** A light in-browser editor: line numbers, highlighted lines, plain textarea editing. */
export function CodePane({ path, source, highlight = [], changed = [], editable, onChange, height = 420 }: {
  path: string; source: string; highlight?: number[]; changed?: number[]; editable: boolean; onChange?: (source: string) => void; height?: number;
}) {
  const lines = useMemo(() => source.split("\n"), [source]);
  const box = useRef<HTMLDivElement>(null);
  const first = highlight.length ? Math.min(...highlight) : changed.length ? Math.min(...changed) : 1;
  const hl = new Set(highlight), ch = new Set(changed);
  const LH = 19;

  // Bring the first highlighted line into view once per file.
  useEffect(() => { if (box.current) box.current.scrollTop = Math.max(0, (first - 6) * LH); }, [path, first]);

  return (
    <div className="cp" style={{ height }} ref={box}>
      <div className="cp-gutter" aria-hidden>
        {lines.map((_, i) => <div key={i} className={(hl.has(i + 1) ? "hl " : "") + (ch.has(i + 1) ? "ch" : "")}>{i + 1}</div>)}
      </div>
      <div className="cp-code">
        <pre aria-hidden>
          {lines.map((line, i) => <div key={i} className={(hl.has(i + 1) ? "hl " : "") + (ch.has(i + 1) ? "ch" : "")}>{line || " "}</div>)}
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
