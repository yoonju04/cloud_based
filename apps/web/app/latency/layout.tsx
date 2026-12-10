import type { ReactNode } from "react";
import { LegacyChrome } from "../../components/LegacyChrome";

export default function Layout({ children }: { children: ReactNode }) {
  return <LegacyChrome>{children}</LegacyChrome>;
}
