import type { ReactNode } from "react";
import "./globals.css";
import "./simphera.css";

export const metadata = {
  title: "SIMPHERA · Failure handoff",
  description: "SIL 실패 캡슐 인계",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="ko">
      <body>{children}</body>
    </html>
  );
}
