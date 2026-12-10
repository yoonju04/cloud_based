"use client";

import { useEffect } from "react";
import { useRouter } from "next/navigation";
import { ACCOUNTS, HOME, signIn, useAccount } from "../lib/account";

const WHAT = {
  test: "SIL에서 난 실패를 확인하고, 개발팀이 요청한 재실행을 돌려요",
  dev: "인계된 실패의 진단을 보고, 재실행을 승인하고, 원인을 정해요",
};

export default function SignIn() {
  const router = useRouter();
  const account = useAccount();

  useEffect(() => {
    if (account) router.replace(HOME[account.role]);
  }, [account, router]);

  return (
    <div className="sim s-login">
      <div className="s-login-box">
        <p className="faint" style={{ margin: 0 }}>dSPACE SIMPHERA · Failure handoff</p>
        <h1 style={{ marginTop: 6 }}>로그인</h1>
        <p className="muted" style={{ margin: "6px 0 0" }}>
          데모용 계정이에요. 실제로는 회사 계정(SSO)의 팀 정보로 화면이 정해져요.
        </p>
        <div className="s-roles">
          {ACCOUNTS.map((a) => (
            <button key={a.id} className="s-role" data-testid={`sign-in-${a.id}`} onClick={() => { signIn(a); router.push(HOME[a.role]); }}>
              <span className="s-team">{a.team}</span>
              <b>{a.name}</b>
              <span className="muted" style={{ fontSize: 13 }}>{WHAT[a.role]}</span>
            </button>
          ))}
        </div>
      </div>
    </div>
  );
}
