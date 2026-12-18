import { useEffect, useState } from "react";
import { api, post, waitForJob } from "../api";
import { Card } from "../ui";
import Admin from "./Admin";
import Security from "./Security";
import { fmtDate } from "../api";

const W: [string, string][] = [["indian_background", "Explicit evidence of Indian background"], ["studying_abroad", "Currently studying abroad"], ["university", "University identified"],
  ["relevant_degree", "Relevant degree"], ["graduation", "Graduation information"], ["work_experience", "Relevant work experience"], ["completeness", "Profile completeness"]];
const list = (s: string) => s.split(",").map(x => x.trim()).filter(Boolean);

export default function Settings({ isAdmin }: { isAdmin: boolean }) {
  const [cfg, setCfg] = useState<any>(null); const [prev, setPrev] = useState<any>(null); const [msg, setMsg] = useState(""); const [exp, setExp] = useState<any[]>([]); const [pref, setPref] = useState<any>(null); const [mailMsg, setMailMsg] = useState("");
  useEffect(() => { api("/api/me/preferences").then(setPref); api("/api/exports/history").then(setExp); api("/api/scoring/config").then(r => setCfg({ ...r.config, _deg: r.config.relevant_degrees.join(", "), _fld: r.config.relevant_fields.join(", ") })); }, []);
  if (!cfg) return <p className="text-mute">Loading…</p>;
  const total = Object.values(cfg.weights as Record<string, number>).reduce((a, b) => a + (+b || 0), 0);
  const body = () => { const { _deg, _fld, ...c } = cfg; return { config: { ...c, relevant_degrees: list(_deg), relevant_fields: list(_fld) } }; };
  const setW = (k: string, v: string) => setCfg({ ...cfg, weights: { ...cfg.weights, [k]: +v } });
  const setB = (k: string, v: string) => setCfg({ ...cfg, bands: { ...cfg.bands, [k]: +v } });
  const act = async (fn: () => Promise<void>) => { setMsg(""); try { await fn(); } catch (e) { setMsg((e as Error).message); } };
  return (<div className="max-w-5xl space-y-6"><h1 className="font-serif text-3xl">Settings</h1>
    <Security />
    {pref && <Card title="My preferences">
      <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={pref.email_notifications} onChange={async e => { const before = pref; setPref({ ...pref, email_notifications: e.target.checked }); try { setPref(await post("/api/me/preferences", { email_notifications: e.target.checked }, "PUT")); } catch (err) { setPref(before); alert((err as Error).message); } }} />Email me when discovery runs find new profiles or need attention</label>
      {pref.email_configured ? <div className="mt-3 flex items-center gap-3 text-sm"><button className="border border-line rounded px-3 py-1.5" onClick={async () => { setMailMsg(""); try { const r = await post("/api/me/test-email", {}); setMailMsg(`Sent to ${r.sent_to}.`); } catch (e) { setMailMsg((e as Error).message); } }}>Send a test email</button><span role="status" className="text-mute">{mailMsg}</span></div>
        : <p className="text-sm text-mute mt-2">Email delivery is not configured on this server, so notifications appear in the app only.</p>}</Card>}
    <Card title="Qualification scoring">
      <p className="text-sm text-mute mb-4">Weights must total 100. Saving rescores every profile; use preview to see the effect first.</p>
      <div className="grid sm:grid-cols-2 gap-x-6 gap-y-2">{W.map(([k, l]) => <label key={k} className="flex justify-between items-center gap-2 text-sm">{l}<input type="number" min={0} className="w-20" value={cfg.weights[k]} onChange={e => setW(k, e.target.value)} /></label>)}</div>
      <p className={`text-sm mt-2 ${total === 100 ? "text-mute" : "text-red-600"}`}>Total: {total}</p>
      <div className="grid sm:grid-cols-2 gap-3 mt-4 text-sm">
        <label className="block">Relevant degrees (comma separated, blank = any)<input className="w-full mt-1" value={cfg._deg} onChange={e => setCfg({ ...cfg, _deg: e.target.value })} /></label>
        <label className="block">Relevant fields (blank = any)<input className="w-full mt-1" value={cfg._fld} onChange={e => setCfg({ ...cfg, _fld: e.target.value })} /></label></div>
      <div className="flex gap-4 mt-4 text-sm">{(["high", "medium", "low"] as const).map(k => <label key={k} className="capitalize">{k} from<input type="number" className="w-20 ml-2" value={cfg.bands[k]} onChange={e => setB(k, e.target.value)} /></label>)}</div>
      <div className="flex flex-wrap gap-3 mt-5 items-center">
        <button className="border border-line rounded px-4 py-2 text-sm" onClick={() => act(async () => setPrev(await post("/api/scoring/preview", body())))}>Preview</button>
        <button className="bg-ink text-paper rounded px-4 py-2 text-sm" onClick={() => act(async () => { const r = await post("/api/scoring/config", body(), "PUT"); setPrev(null);
      if (r.job) { window.dispatchEvent(new CustomEvent("jobs:changed")); setMsg("Saved. Rescoring profiles in the background; scores update as it finishes."); await waitForJob(r.job.id); setMsg("Saved and rescored."); } else setMsg(`Saved. ${r.rescored} profiles rescored.`); })}>Save and rescore</button>
        <button className="underline text-sm" onClick={() => act(async () => { await post("/api/scoring/config", { config: {} }, "PUT"); location.reload(); })}>Reset to defaults</button></div>
      {msg && <p role="status" className="text-sm mt-3">{msg}</p>}
      {prev && <p className="text-sm mt-3">Preview of {prev.total} profiles: {Object.entries(prev.counts).map(([k, v]) => `${k}: ${v}`).join(" · ")}</p>}
    </Card>
    <Card title="Export history"><table className="w-full text-sm"><thead className="text-left text-mute"><tr>{["When", "Export", "Format", "Rows", "By"].map(h => <th scope="col" key={h} className="pb-1 font-medium">{h}</th>)}</tr></thead>
      <tbody>{exp.map(e => <tr key={e.id} className="border-t border-line"><td className="py-1">{fmtDate(e.at)}</td><td>{e.kind.replace("_", " ")}</td><td>{e.fmt}</td><td>{e.rows}</td><td>{e.by}</td></tr>)}</tbody></table>
      {!exp.length && <p className="text-sm text-mute">No exports yet.</p>}</Card>{isAdmin && <Admin />}</div>);
}
