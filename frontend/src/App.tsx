import { ReactNode, useEffect, useRef, useState } from "react";
import { api, token } from "./api";
import Analytics from "./pages/Analytics"; import Discover from "./pages/Discover"; import History from "./pages/History"; import Lists from "./pages/Lists";
import Tasks from "./pages/Tasks"; import Jobs from "./pages/Jobs"; import Matching from "./pages/Matching"; import JobsTray from "./pages/JobsTray"; import Overview from "./pages/Overview"; import Reset from "./pages/Reset"; import Security from "./pages/Security"; import Profiles from "./pages/Profiles"; import Saved from "./pages/Saved"; import Settings from "./pages/Settings";

const NAV: [string, string][] = [["overview", "Overview"], ["discover", "Discover Candidates"], ["profiles", "All Profiles"], ["shortlists", "Shortlists"], ["tasks", "Tasks"], ["jobs", "Jobs"],
  ["matching", "Candidate Matching"], ["saved", "Saved Searches"], ["history", "Crawl History"], ["analytics", "Analytics"], ["settings", "Settings"]];

function Login() {
  const [step, setStep] = useState<"password" | "mfa" | "forgot">("password"); const [email, setEmail] = useState(""); const [password, setPassword] = useState(""); const [code, setCode] = useState("");
  const [mfaToken, setMfaToken] = useState(""); const [err, setErr] = useState(""); const [info, setInfo] = useState("");
  const call = async (url: string, body: object) => { const r = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }); const j = await r.json().catch(() => ({})); if (!r.ok) throw new Error(typeof j.detail === "string" ? j.detail : "Request failed"); return j; };
  const done = (j: any) => { localStorage.setItem("token", j.token); location.reload(); };
  const go = async () => { setErr(""); try { const j = await call("/api/auth/login", { email, password }); if (j.mfa_required) { setMfaToken(j.mfa_token); setStep("mfa"); } else done(j); } catch (e) { setErr((e as Error).message); } };
  const verify = async () => { setErr(""); try { done(await call("/api/auth/login/mfa", { mfa_token: mfaToken, code })); } catch (e) { setErr((e as Error).message); if (/expired/.test((e as Error).message)) setStep("password"); } };
  const forgot = async () => { setErr(""); try { setInfo((await call("/api/auth/forgot-password", { email })).message); } catch (e) { setErr((e as Error).message); } };
  return (<div className="min-h-screen grid place-items-center p-4"><div className="bg-surface border border-line rounded-lg p-6 w-full max-w-sm">
    <h1 className="font-serif text-2xl mb-1">Global Student Finder</h1>
    {step === "password" && <><p className="text-sm text-mute mb-4">Sign in to continue</p>
      <input aria-label="Email" placeholder="Email" autoComplete="username" className="w-full mb-2" value={email} onChange={e => setEmail(e.target.value)} />
      <input aria-label="Password" type="password" autoComplete="current-password" placeholder="Password" className="w-full mb-3" value={password} onChange={e => setPassword(e.target.value)} onKeyDown={e => e.key === "Enter" && go()} />
      {err && <p role="alert" className="text-sm text-red-600 mb-2">{err}</p>}<button onClick={go} className="bg-ink text-paper rounded px-4 py-2 text-sm w-full">Sign in</button>
      <button className="underline text-sm mt-3" onClick={() => { setErr(""); setStep("forgot"); }}>Forgot password?</button></>}
    {step === "mfa" && <><p className="text-sm text-mute mb-4">Enter the 6-digit code from your authenticator app, or a recovery code.</p>
      <input aria-label="Authentication code or recovery code" autoComplete="one-time-code" className="w-full mb-3" value={code} onChange={e => setCode(e.target.value)} onKeyDown={e => e.key === "Enter" && verify()} />
      {err && <p role="alert" className="text-sm text-red-600 mb-2">{err}</p>}<button onClick={verify} className="bg-ink text-paper rounded px-4 py-2 text-sm w-full">Verify</button>
      <button className="underline text-sm mt-3" onClick={() => { setErr(""); setCode(""); setStep("password"); }}>Back</button></>}
    {step === "forgot" && <><p className="text-sm text-mute mb-4">Enter your email and we will send a link to choose a new password.</p>
      <input aria-label="Email" placeholder="Email" autoComplete="email" className="w-full mb-3" value={email} onChange={e => setEmail(e.target.value)} onKeyDown={e => e.key === "Enter" && forgot()} />
      {err && <p role="alert" className="text-sm text-red-600 mb-2">{err}</p>}{info && <p role="status" className="text-sm mb-2">{info}</p>}
      <button onClick={forgot} className="bg-ink text-paper rounded px-4 py-2 text-sm w-full">Send reset link</button>
      <button className="underline text-sm mt-3" onClick={() => { setErr(""); setInfo(""); setStep("password"); }}>Back to sign in</button></>}
  </div></div>);
}

export default function App() {
  const [hash, setHash] = useState(location.hash.replace("#/", "") || "overview"); const [route, arg] = hash.split("/"); const [preset, setPreset] = useState<Record<string, string> | null>(null);
  const [bell, setBell] = useState<{ unread: number; items: any[] }>({ unread: 0, items: [] }); const [showBell, setShowBell] = useState(false);
  const [dark, setDark] = useState(localStorage.getItem("theme") === "dark"); const [me, setMe] = useState<any>(null);
  useEffect(() => { const h = () => setHash(location.hash.replace("#/", "") || "overview"); addEventListener("hashchange", h); return () => removeEventListener("hashchange", h); }, []);
  const pageName = NAV.find(([k]) => k === route)?.[1] ?? "Overview"; const firstRender = useRef(true);
  useEffect(() => { document.title = `${hash.startsWith("reset") ? "Choose a new password" : token() ? pageName : "Sign in"} · Global Student Finder`; }, [pageName, hash]);
  useEffect(() => { if (firstRender.current) { firstRender.current = false; return; } document.getElementById("main-content")?.focus(); }, [route]);   // screen readers announce the new page
  useEffect(() => { document.documentElement.classList.toggle("dark", dark); localStorage.setItem("theme", dark ? "dark" : "light"); }, [dark]);
  useEffect(() => { if (token()) api("/api/auth/me").then(setMe).catch(() => setMe({ error: true })); }, []);
  const loadBell = () => api("/api/notifications").then(setBell).catch(() => {});
  useEffect(() => { if (!token()) return; loadBell(); const t = setInterval(loadBell, 60000); return () => clearInterval(t); }, []);
  if (hash.startsWith("reset")) return <Reset />;
  if (!token()) return <Login />;
  if (!me) return <div className="min-h-screen grid place-items-center text-mute">Loading…</div>;
  if (me.error) return <div className="min-h-screen grid place-items-center p-4"><p role="alert" className="text-sm">Could not reach the server. <button className="underline" onClick={() => location.reload()}>Try again</button></p></div>;
  if (me.mfa_setup_required) return <div className="min-h-screen grid place-items-center p-4"><div className="w-full max-w-xl space-y-3"><h1 className="font-serif text-2xl">Set up two-factor authentication</h1><p className="text-sm text-mute">Admins must use two-factor authentication. Set it up to continue.</p><Security onEnabled={() => location.reload()} /></div></div>;
  const canWrite = me?.role === "recruiter" || me?.role === "admin";
  const go = (r: string) => { location.hash = `#/${r}`; };
  const page: Record<string, ReactNode> = {
    overview: <Overview />, discover: <Discover />, profiles: <Profiles key={JSON.stringify(preset)} preset={preset} canExport={canWrite} />, shortlists: <Lists />, tasks: <Tasks canWrite={canWrite} isAdmin={me?.role === "admin"} />,
    jobs: <Jobs canWrite={canWrite} />, matching: <Matching vid={arg ? +arg : null} canWrite={canWrite} />, saved: <Saved canWrite={canWrite} open={f => { setPreset(f); go("profiles"); }} />, history: <History />, analytics: <Analytics />, settings: <Settings isAdmin={me?.role === "admin"} /> };
  return (<div className="min-h-screen md:flex">
    <a href="#main-content" className="skip-link" onClick={e => { e.preventDefault(); document.getElementById("main-content")?.focus(); }}>Skip to main content</a>
    <nav aria-label="Main" className="md:w-60 md:min-h-screen bg-surface border-b md:border-b-0 md:border-r border-line p-3 md:p-4 md:flex md:flex-col">
      <div className="font-serif text-xl px-2 mb-3 hidden md:block">Global Student Finder</div>
      <ul className="flex md:block gap-1 overflow-x-auto">{NAV.map(([k, l]) => <li key={k}><a href={`#/${k}`} onClick={() => k === "profiles" && setPreset(null)} aria-current={route === k ? "page" : undefined}
        className={`block whitespace-nowrap rounded px-3 py-2 text-sm ${route === k ? "bg-ink text-paper" : "hover:bg-paper"}`}>{l}</a></li>)}</ul>
      <div className="md:mt-auto pt-3 text-xs text-mute flex md:block items-center gap-3 justify-between">
        <JobsTray />
        <div className="relative"><button className="underline mb-2" aria-expanded={showBell} onClick={() => setShowBell(!showBell)}>Notifications{bell.unread > 0 && <span className="ml-1 bg-saffron text-black rounded-full px-1.5">{bell.unread}</span>}</button>
          {showBell && <div role="region" aria-label="Notifications" className="absolute bottom-8 left-0 w-72 max-h-80 overflow-y-auto bg-surface text-ink border border-line rounded-lg shadow-xl p-2 z-30">
            <div className="flex justify-between px-1 pb-1"><span className="font-medium">Recent</span><button className="underline" onClick={async () => { await api("/api/notifications/read-all", { method: "POST" }); loadBell(); }}>Mark all read</button></div>
            {bell.items.map(n => <a key={n.id} href={n.link ?? "#/overview"} onClick={async () => { await api(`/api/notifications/${n.id}/read`, { method: "POST" }); setShowBell(false); loadBell(); }} className={`block rounded px-2 py-1.5 hover:bg-paper ${n.read ? "text-mute" : ""}`}><div className="text-sm">{n.title}</div>{n.body && <div className="text-xs text-mute">{n.body}</div>}</a>)}
            {!bell.items.length && <p className="p-2 text-mute">Nothing yet.</p>}</div>}
        <div className="truncate">{me?.email} · {me?.role}</div></div>
        <div className="flex gap-3 md:mt-2"><button className="underline" onClick={() => setDark(!dark)}>{dark ? "Light mode" : "Dark mode"}</button>
          <button className="underline" onClick={() => { localStorage.removeItem("token"); location.reload(); }}>Sign out</button></div></div></nav>
    <main id="main-content" tabIndex={-1} className="flex-1 p-4 md:p-8 min-w-0 outline-none">{page[route] ?? page.overview}</main></div>);
}
