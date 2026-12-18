import { useEffect, useState } from "react";
import { api, fmtDate, post } from "../api";
import { Badge } from "../ui";

export default function History() {
  const [jobs, setJobs] = useState<any[]>([]); const [open, setOpen] = useState<number | null>(null); const [res, setRes] = useState<any[]>([]);
  const load = () => api("/api/jobs").then(setJobs);
  useEffect(() => { load(); }, []);
  const show = async (id: number) => { if (open === id) return setOpen(null); setOpen(id); setRes(await api(`/api/jobs/${id}/results`)); };
  const resume = async (id: number) => { try { await post(`/api/jobs/${id}/resume`, {}); setTimeout(load, 1500); } catch (e) { alert((e as Error).message); } };
  return (<div><h1 className="font-serif text-3xl mb-4">Crawl history</h1>
    <div className="overflow-x-auto bg-surface border border-line rounded-lg"><table className="w-full text-sm">
      <thead className="text-left text-mute border-b border-line"><tr>{["Job", "Provider", "Status", "Started", "Queries ok / failed", "Hits", "New", "Updated", "Duplicate", "Rejected", ""].map(h => <th scope="col" key={h} className="p-2 font-medium">{h}</th>)}</tr></thead>
      <tbody>{jobs.map(j => (<><tr key={j.id} className="border-b border-line cursor-pointer hover:bg-paper" onClick={() => show(j.id)}>
        <td className="p-2"><button aria-expanded={open === j.id} className="underline" onClick={e => { e.stopPropagation(); show(j.id); }}>#{j.id}</button></td><td className="p-2">{j.provider}</td><td className="p-2"><Badge tone={j.status === "completed" ? "fern" : j.status === "running" ? "line" : "saffron"}>{j.status}</Badge></td>
        <td className="p-2">{fmtDate(j.started_at)}</td><td className="p-2">{j.queries_done} / {j.queries_failed}</td><td className="p-2">{j.hits_seen}</td><td className="p-2">{j.new_profiles}</td>
        <td className="p-2">{j.updated_profiles}</td><td className="p-2">{j.duplicates}</td><td className="p-2">{j.skipped}</td>
        <td className="p-2" onClick={e => e.stopPropagation()}>{["partial", "failed", "interrupted"].includes(j.status) && <button className="underline" onClick={() => resume(j.id)}>Resume</button>}</td></tr>
        {open === j.id && <tr key={`d${j.id}`} className="bg-paper"><td colSpan={11} className="p-3 text-xs space-y-1">
          {res.map(r => <div key={r.id}>Query {r.query_id}: {r.status === "ok" ? `${r.discovered} found over ${r.pages} page(s), ${r.new_profiles} new, ${r.duplicates} duplicate, ${r.rejected} rejected` : `failed: ${r.error}`}</div>)}
          {!res.length && <div className="text-mute">No query results recorded.</div>}</td></tr>}</>))}
        {!jobs.length && <tr><td colSpan={11} className="p-8 text-center text-mute">No crawl jobs yet. Start one from Discover Candidates.</td></tr>}</tbody></table></div></div>);
}
