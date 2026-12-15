"use client";

import type { Flow } from "../lib/handoff";
import { EsminiRunner } from "./EsminiRunner";

/** 로컬 실행 패키지 (esmini): the case at a code version as a zip that runs on the developer's PC (pipeline/handoff/localpkg.py). */
export function LocalPackage({ capsuleKey, flow, version, withUpload, by }: { capsuleKey: string; flow: Flow; version: string; withUpload?: boolean; by?: string }) {
  const base = "/v1/capsules/" + capsuleKey + "/local-package?version=" + encodeURIComponent(version);
  const analysis = flow.analyses.filter((a) => a.version === version && a.suggestion).at(-1);
  const s = analysis?.suggestion;
  const upload = withUpload ? flow.uploads?.at(-1) : undefined;
  return (
    <>
    {by && <EsminiRunner capsuleKey={capsuleKey} flow={flow} version={version} by={by} />}
    <div className="s-callout lp" data-testid="local-package">
      <div style={{ fontWeight: 600 }}>로컬 실행 패키지 다운로드 (esmini)</div>
      <p className="muted" style={{ margin: "4px 0 8px" }}>
        이 케이스의 장면(.xosc·.xodr), 이 버전의 코드, 실행 스크립트, 설명서를 zip 하나로 받아요. 압축을 풀고 윈도우는 <span className="mono">run_windows.ps1</span>,
        맥·리눅스는 <span className="mono">run.sh</span>를 실행하면 esmini v3.12.1을 자동으로 받아 서버와 같은 장면·seed로 돌리고 PASS/FAIL, 최소 간격, 최소 TTC를 보여줘요.
      </p>
      <div className="lp-btns">
        <a className="s-btn" href={base} download data-testid="pkg-as-is">⬇ {version} 코드 그대로</a>
        {s && <a className="s-btn primary" href={base + "&variant=suggestion"} download data-testid="pkg-suggestion">⬇ {version} + AI 제안 ({s.name} {s.from} → {s.to})</a>}
        {upload && <a className="s-btn" href={"/v1/capsules/" + capsuleKey + "/local-package?variant=" + encodeURIComponent("upload:" + upload.id)} download data-testid="pkg-upload">⬇ 올린 파일 {upload.filename} 반영</a>}
      </div>
      <p className="faint" style={{ margin: "6px 0 0" }}>준비물: Python 3.9 이상, 인터넷(처음 한 번 esmini 다운로드). 따로 설치할 파이썬 패키지는 없어요.</p>
    </div>
    </>
  );
}
