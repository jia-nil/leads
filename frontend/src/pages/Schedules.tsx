import { useEffect, useState } from "react";
import { api, fmtDate, post } from "../api";
import { Badge, Card } from "../ui";

const blank = { name: "", countries: "", universities: "", degrees: "", fields: "", years: "", frequency: "weekly", max_queries: "20", max_new_profiles: "", notify: true };
const list = (s: string) => s.split(",").map(x => x.trim()).filter(Boolean);

export default function Schedules({ canWrite }: { canWrite: boolean }) {
  const [rows, setRows] = useState<any[]>([]); const [f, setF] = useState<any>(blank); const [err, setErr] = useState(""); const [msg, setMsg] = useState("");
  const [open, setOpen] = useState<number | null>(null); const [runs, setRuns] = useState<any[]>([]);
  const load = () => api("/api/schedules").then(setRows);
  useEffect(() => { load(); const t = setInterval(load, 15000); return () => clearInterval(t); }, []);
  const act = async (fn: () => Promise<any>) => { setMsg(""); try { const r = await fn(); if (r?.reason) setMsg(r.reason); load(); } catch (e) { setMsg((e as Error).message); } };
  const create = async () => { setErr(""); try {
    await post("/api/schedules", { name: f.name, countries: list(f.countries), universities: list(f.universities), degrees: list(f.degrees), fields: list(f.fields), years: list(f.years).map(Number).filter(Boolean),
      frequency: f.frequency, max_queries: +f.max_queries, max_new_profiles: f.max_new_profiles ? +f.max_new_profiles : null, notify: f.notify }); setF(blank); load(); } catch (e) { setErr((e as Error).message); } };
  const field = (k: string, label: string, cls = "") => <label className={`block text-sm ${cls}`}>{label}<input className="w-full mt-1" value={f[k]} onChange={e => setF({ ...f, [k]: e.target.value })} /></label>;
  const scope = (c: any) => [...c.countries, ...c.universities, ...c.degrees, ...c.fields, ...c.years].join(" · ");
  return (<div className="space-y-4 mt-10"><h2 className="font-serif text-2xl">Recurring discovery</h2>
    <p className="text-sm text-mute max-w-3xl">Each run works through untried search queries in the scope first, then repeats older ones once their results are stale. Duplicates are never stored twice. A run stops after the new-profile limit, which is checked between queries.</p>
    {canWrite && <Card title="New schedule">
      <div className="grid sm:grid-cols-3 gap-3">{field("name", "Name")}{field("countries", "Countries (comma separated)")}{field("universities", "Universities")}{field("degrees", "Degrees (blank = defaults)")}{field("fields", "Fields of study")}{field("years", "Graduation years")}
        <label className="block text-sm">Frequency<select className="w-full mt-1" value={f.frequency} onChange={e => setF({ ...f, frequency: e.target.value })}><option>daily</option><option>weekly</option><option>monthly</option></select></label>
        {field("max_queries", "Max queries per run")}{field("max_new_profiles", "Max new profiles per run (optional)")}</div>
      <label className="flex gap-2 items-center text-sm mt-3"><input type="checkbox" checked={f.notify} onChange={e => setF({ ...f, notify: e.target.checked })} />Notify me when a run finds new profiles</label>
      {err && <p role="alert" className="text-sm text-red-600 mt-2">{err}</p>}<button className="bg-ink text-paper rounded px-4 py-2 text-sm mt-3" onClick={create}>Create schedule</button></Card>}
    {msg && <p role="status" className="text-sm">{msg}</p>}
    <div className="bg-surface border border-line rounded-lg divide-y divide-line">{rows.map(s => (<div key={s.id} className="p-3 text-sm">
      <div className="flex flex-wrap items-center gap-3"><div className="flex-1 min-w-48"><div className="font-medium">{s.name} <Badge tone={s.status === "active" ? "fern" : "line"}>{s.running ? "running" : s.status}</Badge></div><div className="text-xs text-mute">{scope(s.config)}</div></div>
        <div className="text-xs text-mute">{s.frequency} · {s.config.max_queries} queries{s.config.max_new_profiles ? ` · max ${s.config.max_new_profiles} new` : ""}<br />Next {s.status === "active" ? fmtDate(s.next_run_at) : "paused"} · last {fmtDate(s.last_run_at)}{s.last_job && ` (${s.last_job.status}, ${s.last_job.new_profiles} new)`}</div>
        <div className="space-x-3 whitespace-nowrap"><button className="underline" onClick={async () => { if (open === s.id) return setOpen(null); setOpen(s.id); setRuns(await api(`/api/schedules/${s.id}/runs`)); }}>History</button>
          {canWrite && <><button className="underline" onClick={() => act(() => post(`/api/schedules/${s.id}/run`, {}))}>Run now</button>
            <button className="underline" onClick={() => act(() => post(`/api/schedules/${s.id}/${s.status === "active" ? "pause" : "resume"}`, {}))}>{s.status === "active" ? "Pause" : "Resume"}</button>
            <button className="underline" onClick={() => confirm(`Delete "${s.name}"? Its run history is kept.`) && act(() => api(`/api/schedules/${s.id}`, { method: "DELETE" }))}>Delete</button></>}</div></div>
      {open === s.id && <div className="mt-2 text-xs space-y-1 bg-paper rounded p-2">{runs.map(r => <div key={r.id}>#{r.id} · {fmtDate(r.started_at)} · {r.trigger} · <b>{r.status}</b> · {r.queries_done} ok / {r.queries_failed} failed · {r.new_profiles} new, {r.duplicates} duplicate</div>)}{!runs.length && <div className="text-mute">No runs yet.</div>}</div>}</div>))}
      {!rows.length && <p className="p-8 text-center text-mute text-sm">No schedules yet.</p>}</div></div>);
}
