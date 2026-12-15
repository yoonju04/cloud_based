"use client";

import type { ReactNode } from "react";
import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { HOME, lastSeen, markSeen, signOut, useAccount, type Account, type Role } from "../lib/account";
import { call, caseName, formatTime, type HandoffEvent } from "../lib/handoff";

// Which handoff steps each team has to hear about.
// The dev team hears about a case when the test team sends its capsule (전송), not while the test team is still bundling it.
const FOR: Record<Role, HandoffEvent["step"][]> = { dev: ["CapsuleSent", "RerunDone"], test: ["VersionSent", "RerunDone"] };

function describe(event: HandoffEvent): { title: string; detail: string } {
  const name = caseName(event);
  if (event.step === "AnalysisReady") return { title: "고칠 케이스가 왔어요 (AI 분석 끝)", detail: name + " · " + event.reason };
  if (event.step === "CapsuleSent") return { title: "테스트팀이 캡슐을 보냈어요 (AI 분석 포함)", detail: name + " · " + event.reason };
  // The test team sees only that a new version came, not what was changed (reason is "by: v2 · why").
  if (event.step === "VersionSent") return { title: "새 버전이 왔어요 — 재실행해 주세요", detail: name + " · " + event.reason.split(" · ")[0] };
  if (event.step === "RerunDone") return event.reason.includes(" PASS")
    ? { title: "재실행 PASS — 통과했어요", detail: name + " · " + event.reason }
    : { title: "재실행 FAIL — 다시 고쳐야 해요", detail: name + " · " + event.reason };
  if (event.step === "PersistHypotheses") return { title: "새 인계 카드가 왔어요", detail: `${name} · 조사 에이전트가 진단을 마쳤어요` };
  if (event.step === "SilSimulatorResult") return { title: "재실행 결과가 올라왔어요", detail: `${name} · ${event.reason}` };
  const [who, answer] = event.reason.split(": ");
  return answer === "approved"
    ? { title: "SIL 재실행 요청이 왔어요", detail: `${name} · ${who}님이 승인했어요` }
    : { title: "재실행하지 않기로 했어요", detail: `${name} · ${who}님이 거절했어요` };
}

// `role` limits the page to one team. Without it both teams open it (the case page), each with its own actions.
type Props = { role?: Role; crumbs: ReactNode; children: (account: Account) => ReactNode; wide?: boolean };

export function Shell({ role, crumbs, children, wide }: Props) {
  const router = useRouter();
  const path = usePathname();
  const account = useAccount();

  useEffect(() => {
    if (account === null) router.replace("/");
    else if (account && role && account.role !== role) router.replace(HOME[account.role]);
  }, [account, role, router]);

  const [closed, setClosed] = useNavClosed();

  if (!account || (role && account.role !== role)) return <div className="sim" />;

  const on = (...prefixes: string[]) => (prefixes.some((p) => path.startsWith(p)) ? " on" : "");
  const item = (ico: string, label: string) => <><span className="s-ico" aria-hidden>{ico}</span><span className="lbl">{label}</span></>;
  return (
    <div className={`sim${closed ? " nav-closed" : ""}`}>
      <aside className="s-nav">
        <div className="s-brand"><b>dSPACE</b><span className="lbl"> SIMPHERA</span></div>
        <div className="s-project" title="NewEra-ADS">{item("▤", "NewEra-ADS")}</div>
        <div className="s-group">Prepare</div>
        <span className="s-item off" title="Vehicles">{item("◳", "Vehicles")}</span>
        <span className="s-item off" title="Scenarios">{item("◎", "Scenarios")}</span>
        <span className="s-item off" title="SUTs">{item("⚙", "SUTs")}</span>
        <div className="s-group">Simulate</div>
        <span className="s-item off" title="Simulations">{item("▷", "Simulations")}</span>
        <Link className={`s-item${on("/adapters")}`} href="/adapters" title="시뮬레이터 어댑터">{item("⇵", "시뮬레이터 어댑터")}</Link>
        <div className="s-group">Validate</div>
        <span className="s-item off" title="Suites">{item("▭", "Suites")}</span>
        {account.role === "test"
          ? <Link className={`s-item${on("/runs", "/cases", "/jobs")}`} href="/runs" title="테스트팀 작업함">{item("☰", "테스트팀 작업함")}</Link>
          : <Link className={`s-item${on("/inbox", "/cases", "/jobs")}`} href="/inbox" title="개발팀 작업함">{item("⇄", "개발팀 작업함")}<span className="new">New</span></Link>}
        <div className="s-group">Capsule v1</div>
        <Link className={`s-item${on("/legacy", "/capsules")}`} href="/legacy" title="Inbox">{item("✉", "Inbox")}</Link>
        <Link className={`s-item${on("/latency")}`} href="/latency" title="Latency">{item("◔", "Latency")}</Link>
      </aside>
      <div className="s-main">
        <header className="s-top">
          <button className="s-btn ghost s-navtoggle" aria-label={closed ? "메뉴 펼치기" : "메뉴 접기"} aria-expanded={!closed} onClick={() => setClosed(!closed)}>
            <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true"><path d="M4 6h16M4 12h16M4 18h16" /></svg>
          </button>
          <div className="s-crumbs">{crumbs}</div>
          <span className="s-spacer" />
          <Bell account={account} />
          <span className="s-who">{account.name}<span className="s-team">{account.team}</span></span>
          <button className="s-btn ghost small" onClick={() => { signOut(); router.replace("/"); }}>로그아웃</button>
        </header>
        <div className={"s-body" + (wide ? " wide" : "")}>{children(account)}</div>
      </div>
    </div>
  );
}

/** The SIMPHERA menu folds to an icon rail; the choice is kept for the next page. */
function useNavClosed(): [boolean, (closed: boolean) => void] {
  const [closed, setState] = useState(false);
  useEffect(() => { setState(window.localStorage.getItem("sim.navClosed") === "1"); }, []);
  const set = (value: boolean) => { setState(value); window.localStorage.setItem("sim.navClosed", value ? "1" : "0"); };
  return [closed, set];
}

function Bell({ account }: { account: Account }) {
  const [events, setEvents] = useState<HandoffEvent[]>([]);
  const [seen, setSeen] = useState(0);
  const [open, setOpen] = useState(false);
  const [toast, setToast] = useState<HandoffEvent | null>(null);
  const newest = useRef<number | null>(null);

  useEffect(() => {
    setSeen(lastSeen(account));
    let alive = true;
    const load = () =>
      call<{ events: HandoffEvent[] }>("/v1/events")
        .then(({ events: all }) => {
          if (!alive) return;
          const mine = all.filter((e) => FOR[account.role].includes(e.step));
          const top = mine[0]?.id ?? 0;
          if (newest.current !== null && top > newest.current) setToast(mine[0]); // arrived while this page was open
          newest.current = Math.max(newest.current ?? 0, top);
          setEvents(mine);
        })
        .catch(() => undefined);
    load();
    const timer = window.setInterval(load, 3000);
    return () => { alive = false; window.clearInterval(timer); };
  }, [account]);

  useEffect(() => {
    if (!toast) return;
    const timer = window.setTimeout(() => setToast(null), 6000);
    return () => window.clearTimeout(timer);
  }, [toast]);

  const unread = events.filter((e) => e.id > seen).length;
  const toggle = () => {
    if (!open && events[0]) { markSeen(account, events[0].id); }
    setOpen(!open);
    if (open) setSeen(lastSeen(account));
  };

  return (
    <div className="s-bell">
      <button className="s-btn ghost" aria-label="알림" onClick={toggle}>
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true">
          <path d="M6 8a6 6 0 1 1 12 0c0 7 3 9 3 9H3s3-2 3-9" /><path d="M10.3 21a1.94 1.94 0 0 0 3.4 0" />
        </svg>
        {unread > 0 && <span className="badge">{unread}</span>}
      </button>
      {open && (
        <div className="s-panel">
          <div className="head">알림</div>
          {events.length === 0 && <div className="s-noti muted">새 알림이 없어요</div>}
          {events.slice(0, 8).map((event) => {
            const text = describe(event);
            return (
              <Link key={event.id} className={`s-noti ${event.id > seen ? "unread" : ""}`} href={`/cases/${event.capsule_key}`} onClick={() => setOpen(false)}>
                <div>{text.title}</div>
                <div className="faint">{text.detail} · {formatTime(event.created_at)}</div>
              </Link>
            );
          })}
        </div>
      )}
      {toast && (
        <Link className="s-toast" href={`/cases/${toast.capsule_key}`} onClick={() => setToast(null)}>
          <div style={{ fontWeight: 500 }}>{describe(toast).title}</div>
          <div style={{ opacity: 0.85 }}>{describe(toast).detail}</div>
        </Link>
      )}
    </div>
  );
}
