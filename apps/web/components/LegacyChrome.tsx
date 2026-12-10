import type { ReactNode } from "react";
import Link from "next/link";

// The earlier capsule screens, which talk to backend/ (port 8000) through /api.
export function LegacyChrome({ children }: { children: ReactNode }) {
  return (
    <>
      <header className="topbar">
        <Link className="brand" href="/legacy"><span className="logo" />Capsule</Link>
        <span className="crumb-sep">/</span>
        <span className="mono muted">aeb</span>
        <nav>
          <Link href="/legacy">Inbox</Link>
          <Link href="/latency">Latency</Link>
        </nav>
        <span className="who mono">dev.planner</span>
      </header>
      <main className="page">{children}</main>
    </>
  );
}
