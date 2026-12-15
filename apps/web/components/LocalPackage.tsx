"use client";

import type { Flow } from "../lib/handoff";
import { EsminiRunner, runChoices } from "./EsminiRunner";

/** 로컬 실행 패키지 (esmini): the case at a code version as a zip that runs on the developer's PC (pipeline/handoff/localpkg.py).
 *  It is the same run as the runner's, by hand, so for a developer it folds under the runner. */
export function LocalPackage({ capsuleKey, flow, version, withUpload, by }: { capsuleKey: string; flow: Flow; version: string; withUpload?: boolean; by?: string }) {
  const base = "/v1/capsules/" + capsuleKey + "/local-package?version=" + encodeURIComponent(version);
  const { asIs, suggestion } = runChoices(flow, version);
  const upload = withUpload ? flow.uploads?.at(-1) : undefined;
  const pack = (
    <>
      <div className="lp-btns" style={{ marginTop: 8 }}>
        <a className={asIs.className} href={base} download data-testid="pkg-as-is">⤓ {asIs.label}</a>
        {suggestion && <a className={suggestion.className} href={base + "&variant=suggestion"} download data-testid="pkg-suggestion">⤓ {suggestion.label}</a>}
        {upload && <a className="s-btn" href={"/v1/capsules/" + capsuleKey + "/local-package?variant=" + encodeURIComponent("upload:" + upload.id)} download data-testid="pkg-upload">⤓ 올린 파일 · {upload.filename}</a>}
      </div>
      <p className="faint" style={{ margin: "6px 0 0" }}>
        압축을 풀고 <span className="mono">run_windows.ps1</span> (맥·리눅스 <span className="mono">run.sh</span>) 실행 · Python 3.9 이상
      </p>
    </>
  );
  if (by) {
    return (
      <EsminiRunner capsuleKey={capsuleKey} flow={flow} version={version} by={by}>
        <details className="lp-more" data-testid="local-package">
          <summary>실행기 없이 zip으로 받아 직접 돌리기</summary>
          {pack}
        </details>
      </EsminiRunner>
    );
  }
  return (
    <div className="s-callout accent er" data-testid="local-package">
      <div style={{ fontWeight: 600 }}>esmini 실행 패키지 (.zip)</div>
      {pack}
    </div>
  );
}
