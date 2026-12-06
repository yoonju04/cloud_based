import type { ReactNode } from "react";
import Link from "next/link";
import "./globals.css";

export const metadata = {
  title: "Capsule · SIL 실패 조사",
  description: "SIL 실패 캡슐 조사와 인계",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="ko">
      <body>
        <header className="topbar">
          <Link className="brand" href="/"><span className="logo" />Capsule</Link>
          <span className="crumb-sep">/</span>
          <span className="mono muted">aeb</span>
          <nav>
            <Link href="/">Inbox</Link>
            <Link href="/latency">Latency</Link>
          </nav>
          <span className="who mono">dev.planner</span>
        </header>
        <main className="page">{children}</main>
      </body>
    </html>
  );
}
