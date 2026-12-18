import { useEffect, useState } from "react";
import { api, download } from "../api";

const LABEL: Record<string, string> = { match: "Matching candidates", rescore: "Rescoring profiles", export: "Preparing export" };
const when = (s: string) => new Date(/[zZ]$|[+-]\d\d:?\d\d$/.test(s) ? s : s + "Z").getTime();

export default function JobsTray() {
  const [jobs, setJobs] = useState<any[]>([]); const [hidden, setHidden] = useState<number[]>([]);
  const load = () => api("/api/background-jobs").then(setJobs).catch(() => {});
  useEffect(() => { load(); window.addEventListener("jobs:changed", load); return () => window.removeEventListener("jobs:changed", load); }, []);
  const active = jobs.some(j => j.status === "queued" || j.status === "running");
  useEffect(() => { const t = setInterval(load, active ? 2000 : 30000); return () => clearInterval(t); }, [active]);
  const shown = jobs.filter(j => !hidden.includes(j.id) && (j.status === "queued" || j.status === "running" || Date.now() - when(j.finished_at ?? j.created_at) < 15 * 60_000)).slice(0, 4);
  if (!shown.length) return null;
  return (<div role="region" aria-label="Background tasks" className="mb-3 space-y-2 text-xs text-ink">{shown.map(j => { const pct = j.total ? Math.min(100, Math.round(100 * j.done / j.total)) : 0; return (
    <div key={j.id} className="border border-line rounded p-2 bg-paper"><div className="flex justify-between gap-2"><span className="font-medium">{LABEL[j.kind] ?? j.kind}</span>
      <button aria-label="Dismiss" className="text-mute min-w-6 min-h-6 -m-1" onClick={() => setHidden([...hidden, j.id])}>×</button></div>
      {(j.status === "queued" || j.status === "running") && <><div role="progressbar" aria-label={LABEL[j.kind]} aria-valuemin={0} aria-valuemax={100} aria-valuenow={pct} className="h-1.5 bg-line rounded mt-1.5"><div className="h-1.5 bg-saffron rounded" style={{ width: `${j.status === "queued" ? 4 : Math.max(pct, 4)}%` }} /></div>
        <div className="text-mute mt-1">{j.status === "queued" ? "Waiting to start" : `${pct}%`}</div></>}
      {j.status === "done" && <div className="mt-1">Done{j.has_file && <> · <button className="underline" onClick={() => download(`/api/background-jobs/${j.id}/download`, j.result?.filename ?? "export").catch(e => alert(e.message))}>Download</button></>}{!j.has_file && j.kind === "export" && <span className="text-mute"> · file expired</span>}</div>}
      {j.status === "failed" && <div role="alert" className="mt-1 text-red-600">{j.error}</div>}</div>); })}</div>);
}
