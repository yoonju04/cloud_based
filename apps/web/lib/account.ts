"use client";

import { createContext, useContext, useEffect, useState } from "react";

// Demo sign-in. There is no password and no server session: the account only picks the
// screen and the name written on an approval. Real sign-in (company SSO) decides the team.
export type Role = "test" | "dev";
export type Account = { id: string; name: string; role: Role; team: string };

export const ACCOUNTS: Account[] = [
  { id: "yoonju", name: "정윤주", role: "test", team: "테스트팀" },
  { id: "subin", name: "전수빈", role: "dev", team: "개발팀" },
];

export const HOME: Record<Role, string> = { test: "/runs", dev: "/inbox" };

const KEY = "handoff.account";

export function signIn(account: Account) {
  window.localStorage.setItem(KEY, account.id);
}

export function signOut() {
  window.localStorage.removeItem(KEY);
}

/** undefined while reading storage, null when nobody is signed in. */
export function useAccount(): Account | null | undefined {
  const [account, setAccount] = useState<Account | null | undefined>(undefined);
  useEffect(() => {
    const id = window.localStorage.getItem(KEY);
    setAccount(ACCOUNTS.find((a) => a.id === id) ?? null);
  }, []);
  return account;
}

export function lastSeen(account: Account): number {
  return Number(window.localStorage.getItem(`handoff.seen.${account.id}`) || 0);
}

export function markSeen(account: Account, id: number) {
  window.localStorage.setItem(`handoff.seen.${account.id}`, String(id));
}

/** The signed-in account, for screens rendered inside the Shell that are not given it directly (the v1 capsule screens). */
export const AccountContext = createContext<Account | null>(null);

export function useSignedIn(): Account | null {
  return useContext(AccountContext);
}

export const TEAM: Record<Role, string> = { test: "테스트팀", dev: "개발팀" };
