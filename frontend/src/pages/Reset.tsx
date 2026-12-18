import { useState } from "react";
import { post } from "../api";

export default function Reset() {
  const token = new URLSearchParams(location.hash.split("?")[1] ?? "").get("token") ?? "";
  const [pw, setPw] = useState(""); const [again, setAgain] = useState(""); const [err, setErr] = useState(""); const [done, setDone] = useState(false);
  const submit = async () => { setErr(""); if (pw !== again) return setErr("The two passwords do not match"); try { await post("/api/auth/reset-password", { token, password: pw }); setDone(true); } catch (e) { setErr((e as Error).message); } };
  return (<div className="min-h-screen grid place-items-center p-4"><div className="bg-surface border border-line rounded-lg p-6 w-full max-w-sm">
    <h1 className="font-serif text-2xl mb-3">Choose a new password</h1>
    {done ? (<><p role="status" className="text-sm mb-3">Your password was changed and other devices were signed out.</p><a className="underline text-sm" href="#/" onClick={() => setTimeout(() => location.reload(), 0)}>Go to sign in</a></>) : (<>
      <label className="block text-sm mb-2">New password (10+ characters)<input type="password" autoComplete="new-password" className="w-full mt-1" value={pw} onChange={e => setPw(e.target.value)} /></label>
      <label className="block text-sm mb-3">Confirm new password<input type="password" autoComplete="new-password" className="w-full mt-1" value={again} onChange={e => setAgain(e.target.value)} onKeyDown={e => e.key === "Enter" && submit()} /></label>
      {err && <p role="alert" className="text-sm text-red-600 mb-2">{err}</p>}<button onClick={submit} className="bg-ink text-paper rounded px-4 py-2 text-sm w-full">Set new password</button></>)}</div></div>);
}
