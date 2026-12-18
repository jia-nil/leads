import { useEffect, useState } from "react";
import { api, fmtDate } from "../api";
import Schedules from "./Schedules";

export default function Saved({ open, canWrite }: { open: (f: Record<string, string>) => void; canWrite: boolean }) {
  const [rows, setRows] = useState<any[]>([]);
  const load = () => api("/api/saved-searches").then(setRows);
  useEffect(() => { load(); }, []);
  return (<div><h1 className="font-serif text-3xl mb-4">Saved searches</h1>
    <div className="bg-surface border border-line rounded-lg divide-y divide-line">
      {rows.map(s => (<div key={s.id} className="p-3 flex flex-wrap items-center gap-3 text-sm"><div className="flex-1 min-w-48"><div className="font-medium">{s.name}</div>
        <div className="text-mute text-xs">{Object.entries(s.filters).map(([k, v]) => `${k}: ${v}`).join(" · ") || "No filters"}</div></div>
        <div className="text-mute text-xs">{s.last_count ?? "–"} matches · last run {fmtDate(s.last_run_at)}</div>
        <button className="underline" onClick={async () => { await api(`/api/saved-searches/${s.id}/run?size=1`); open({ ...s.filters, sort: s.sort, order: s.order }); }}>Open</button>
        <button className="underline" onClick={async () => { if (confirm(`Delete "${s.name}"?`)) { await api(`/api/saved-searches/${s.id}`, { method: "DELETE" }); load(); } }}>Delete</button></div>))}
      {!rows.length && <p className="p-8 text-center text-mute text-sm">No saved searches yet. Set filters in All Profiles and choose “Save this search”.</p>}</div>
    <Schedules canWrite={canWrite} /></div>);
}
