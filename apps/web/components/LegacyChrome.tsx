"use client";

import type { ReactNode } from "react";
import { usePathname } from "next/navigation";
import { AccountContext } from "../lib/account";
import { Shell } from "./Shell";

// The v1 capsule screens (윤주's first version), which talk to backend/ (port 8000) through /api.
// Their content is unchanged; they sit in the SIMPHERA shell and each team sees its own actions.
export function LegacyChrome({ children }: { children: ReactNode }) {
  const path = usePathname();
  const page = path.startsWith("/latency") ? "Latency" : path.startsWith("/capsules") ? "Capsule" : "Inbox";
  return (
    <Shell crumbs={<>Projects / NewEra-ADS / Capsule v1 / <b>{page}</b></>}>
      {(account) => (
        <AccountContext.Provider value={account}>
          <div className="s-v1">{children}</div>
        </AccountContext.Provider>
      )}
    </Shell>
  );
}
