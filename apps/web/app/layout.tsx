import type { ReactNode } from "react";
import Link from "next/link";
import "./globals.css";

export const metadata = {
  title: "SIL 실패 재현·인계",
  description: "Investigation Capsule 로컬 데모",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="ko">
      <body>
        <header className="topbar">
          <Link className="brand" href="/">SIL 실패 재현·인계</Link>
          <span className="badge">로컬 데모</span>
          <nav>
            <Link href="/">캡슐</Link>
          </nav>
        </header>
        <main className="page">{children}</main>
      </body>
    </html>
  );
}
