import QRCode from "qrcode";
import { useEffect, useState } from "react";
import { api, post } from "../api";
import { Card } from "../ui";

const save = (r: any) => { if (r?.token) localStorage.setItem("token", r.token); };

export default function Security({ onEnabled }: { onEnabled?: () => void }) {
  const [st, setSt] = useState<any>(null); const [setup, setSetup] = useState<any>(null); const [qr, setQr] = useState(""); const [code, setCode] = useState("");
  const [codes, setCodes] = useState<string[] | null>(null); const [msg, setMsg] = useState(""); const [err, setErr] = useState("");
  const [pw, setPw] = useState({ current: "", next: "" }); const [off, setOff] = useState({ password: "", code: "" });
  const load = () => api("/api/me/mfa").then(setSt);
  useEffect(() => { load(); }, []);
  useEffect(() => { if (setup) QRCode.toDataURL(setup.otpauth_uri, { width: 180, margin: 1 }).then(setQr); }, [setup]);
  const run = async (fn: () => Promise<void>) => { setErr(""); setMsg(""); try { await fn(); } catch (e) { setErr((e as Error).message); } };
  if (!st) return null;
  return (<Card title="Security"><div className="space-y-6 text-sm">
    <section aria-label="Two-factor authentication"><h3 className="font-medium mb-1">Two-factor authentication</h3>
      {codes ? (<div><p className="mb-2">Two-factor authentication is on. Save these recovery codes now: each works once if you lose your phone, and they are not shown again.</p>
        <ul aria-label="Recovery codes" className="grid grid-cols-2 gap-1 font-mono bg-paper border border-line rounded p-3 w-fit">{codes.map(c => <li key={c}>{c}</li>)}</ul>
        <button className="bg-ink text-paper rounded px-4 py-1.5 mt-3" onClick={() => { setCodes(null); load(); onEnabled?.(); }}>I have saved them</button></div>)
      : st.enabled ? (<div><p>On. {st.recovery_codes_left} recovery codes left.{st.required && " Required for admins."}</p>
        {!st.required && <div className="flex flex-wrap gap-2 items-end mt-2"><label>Password to confirm<input type="password" autoComplete="current-password" className="block mt-1" value={off.password} onChange={e => setOff({ ...off, password: e.target.value })} /></label>
          <label>Code<input className="block mt-1 w-32" value={off.code} onChange={e => setOff({ ...off, code: e.target.value })} /></label>
          <button className="border border-line rounded px-3 py-1.5" onClick={() => run(async () => { save(await post("/api/me/mfa/disable", { password: off.password, code: off.code })); setOff({ password: "", code: "" }); setMsg("Two-factor authentication is off."); load(); })}>Turn off two-factor</button></div>}</div>)
      : setup ? (<div className="space-y-2"><p>Scan this with an authenticator app (Google Authenticator, 1Password, Authy…), then enter the 6-digit code it shows.</p>
        {qr && <img src={qr} alt="QR code for your authenticator app" width={180} height={180} />}
        <p>Can't scan? Enter this key: <code aria-label="Setup key" className="font-mono bg-paper border border-line rounded px-1.5 py-0.5 break-all">{setup.secret}</code></p>
        <div className="flex gap-2 items-end"><label>6-digit code from your app<input inputMode="numeric" autoComplete="one-time-code" className="block mt-1 w-32" value={code} onChange={e => setCode(e.target.value)} /></label>
          <button className="bg-ink text-paper rounded px-4 py-1.5" onClick={() => run(async () => { const r = await post("/api/me/mfa/enable", { code }); save(r); setCodes(r.recovery_codes); setSetup(null); setCode(""); })}>Turn on</button></div></div>)
      : (<div><p className="text-mute mb-2">{st.required ? "Your organisation requires two-factor authentication for admins." : "Adds a code from your phone to every sign-in."}</p>
          <button className="bg-ink text-paper rounded px-4 py-1.5" onClick={() => run(async () => setSetup(await post("/api/me/mfa/setup", {})))}>Set up two-factor authentication</button></div>)}
    </section>
    {!onEnabled && <section aria-label="Change password"><h3 className="font-medium mb-1">Change password</h3>
      <div className="flex flex-wrap gap-2 items-end"><label>Current password<input type="password" autoComplete="current-password" className="block mt-1" value={pw.current} onChange={e => setPw({ ...pw, current: e.target.value })} /></label>
        <label>New password (10+ characters)<input type="password" autoComplete="new-password" className="block mt-1" value={pw.next} onChange={e => setPw({ ...pw, next: e.target.value })} /></label>
        <button className="border border-line rounded px-3 py-1.5" onClick={() => run(async () => { save(await post("/api/me/password", { current_password: pw.current, new_password: pw.next })); setPw({ current: "", next: "" }); setMsg("Password changed. Other devices were signed out."); })}>Change password</button></div></section>}
    {err && <p role="alert" className="text-red-600">{err}</p>}{msg && <p role="status">{msg}</p>}</div></Card>);
}
