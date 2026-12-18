import { useEffect, useState } from "react";
import { api, download, post, waitForJob } from "../api";
import { Badge } from "../ui";
import Drawer from "./Drawer";

export default function Matching({ vid, canWrite }: { vid: number | null; canWrite: boolean }) {
  const [vacs, setVacs] = useState<any[]>([]); const [id, setId] = useState<number | null>(vid); const [data, setData] = useState<any>(null);
  const [min, setMin] = useState(""); const [review, setReview] = useState(""); const [lists, setLists] = useState<any[]>([]);
  const [picked, setPicked] = useState<number[]>([]); const [open, setOpen] = useState<number | null>(null); const [msg, setMsg] = useState(""); const [busy, setBusy] = useState(false);
  useEffect(() => { api("/api/vacancies").then(v => { setVacs(v); if (!id && v.length) setId(v[0].id); }); api("/api/lists").then(setLists); }, []);
  useEffect(() => { if (vid) setId(vid); }, [vid]);
  const q = () => new URLSearchParams({ size: "100", ...(min ? { min_score: min } : {}), ...(review ? { review } : {}) }).toString();
  const load = () => { if (id) api(`/api/vacancies/${id}/matches?${q()}`).then(d => { setData(d); setPicked(prev => prev.filter(x => d.items.some((i: any) => i.profile.id === x))); }).catch(e => setMsg(e.message)); };   // keep the selection across refreshes
  useEffect(load, [id, min, review]);
  const run = async () => { setBusy(true); setMsg(""); try { const r = await post(`/api/vacancies/${id}/match`, {});
      if (r.job) { window.dispatchEvent(new CustomEvent("jobs:changed")); await waitForJob(r.job.id, j => setMsg(`Matching ${j.total} candidates in the background… ${j.total ? Math.round(100 * j.done / j.total) : 0}%`)); setMsg("Matching finished."); }
      else setMsg(`${r.evaluated} candidates evaluated.`);
      load(); } catch (e) { setMsg((e as Error).message); } setBusy(false); };
  const rev = async (pid: number, status: string) => { const note = status === "pending" ? undefined : prompt("Note for the record (optional)") ?? undefined;
    try { await post(`/api/vacancies/${id}/matches/${pid}/review`, { status, note }); load(); } catch (e) { alert((e as Error).message); } };
  const addTo = async (lid: string) => { try { const r = await post(`/api/lists/${lid}/members`, { profile_ids: picked }); setMsg(`${r.added} added, ${r.already} already in the list, ${r.opted_out} skipped (opted out).`); } catch (e) { setMsg((e as Error).message); } };
  const newList = async () => { try { const l = await post("/api/lists", { name: `${data.vacancy.title} shortlist`, job_id: id }); const all = await api("/api/lists"); setLists(all); await addTo(String(l.id)); } catch (e) { setMsg((e as Error).message); } };
  const v = data?.vacancy;
  return (<div><h1 className="font-serif text-3xl mb-1">Candidate matching</h1>
    <p className="text-sm text-mute mb-4 max-w-3xl">Scores compare what is on record with the vacancy. They support your review; nothing here changes a candidate's stage or contacts anyone. “Not on record” means unknown, not unqualified.</p>
    <div className="flex flex-wrap gap-2 items-center mb-3 text-sm">
      <select aria-label="Vacancy" value={id ?? ""} onChange={e => setId(+e.target.value)}>{vacs.map(x => <option key={x.id} value={x.id}>{x.title} · {x.employer}</option>)}</select>
      {canWrite && <button disabled={!id || busy} onClick={run} className="bg-ink text-paper rounded px-4 py-2 disabled:opacity-40">{busy ? "Matching…" : "Run matching"}</button>}
      <input aria-label="Minimum match score" placeholder="Min score" type="number" className="w-28" value={min} onChange={e => setMin(e.target.value)} />
      <select aria-label="Review status" value={review} onChange={e => setReview(e.target.value)}><option value="">All reviews</option><option value="pending">Pending</option><option value="approved">Approved</option><option value="dismissed">Dismissed</option></select>
      {canWrite && id && <span className="ml-auto flex gap-3">{["csv", "xlsx"].map(f => <button key={f} className="underline" onClick={() => download(`/api/vacancies/${id}/matches/export?fmt=${f}&${q()}`, `matches-job-${id}.${f}`).catch(e => alert(e.message))}>Export {f === "csv" ? "CSV" : "Excel"}</button>)}</span>}</div>
    {!vacs.length && <p className="bg-surface border border-line rounded-lg p-8 text-center text-mute text-sm">Create a vacancy in Jobs first.</p>}
    {msg && <p role="status" className="text-sm mb-2">{msg}</p>}
    {data?.stale && <p role="alert" className="text-sm bg-saffron text-black rounded px-3 py-2 mb-2">The vacancy changed since matching last ran. Run matching again to refresh these scores.</p>}
    {v && <p className="text-xs text-mute mb-2">{data.total} candidates · {v.approved} approved</p>}
    {canWrite && picked.length > 0 && <div className="flex flex-wrap gap-3 items-center bg-ink text-paper rounded px-3 py-2 mb-2 text-sm"><span>{picked.length} selected</span>
      <select aria-label="Add to list" className="text-black" value="" onChange={e => e.target.value && addTo(e.target.value)}><option value="">Add to list…</option>{lists.map(l => <option key={l.id} value={l.id}>{l.name}{l.job_id === id ? " (this job)" : ""}</option>)}</select>
      <button className="underline" onClick={newList}>Create job shortlist from selection</button></div>}
    {data && <div className="overflow-x-auto bg-surface border border-line rounded-lg"><table className="w-full text-sm">
      <thead className="text-left text-mute border-b border-line"><tr><th scope="col" className="p-2 w-8"></th>{["#", "Candidate", "Match", "Matches", "Gaps and unknowns", "Review"].map(h => <th scope="col" key={h} className="p-2 font-medium">{h}</th>)}</tr></thead>
      <tbody>{data.items.map((m: any, i: number) => (<tr key={m.profile.id} className="border-b border-line last:border-0 align-top">
        <td className="p-2"><input type="checkbox" aria-label={`Select ${m.profile.name}`} checked={picked.includes(m.profile.id)} onChange={e => setPicked(e.target.checked ? [...picked, m.profile.id] : picked.filter(x => x !== m.profile.id))} /></td>
        <td className="p-2 text-mute">{i + 1}</td><td className="p-2"><button className="underline font-medium text-left" onClick={() => setOpen(m.profile.id)}>{m.profile.name ?? "Unknown"}</button>
          <div className="text-xs text-mute">{[m.profile.degree, m.profile.university, m.profile.country].filter(Boolean).join(" · ")}</div></td>
        <td className="p-2"><Badge tone={m.match_score >= 75 ? "fern" : m.match_score >= 50 ? "saffron" : "line"}>{m.match_score}<span className="sr-only"> ({m.match_score >= 75 ? "strong" : m.match_score >= 50 ? "moderate" : "weak"} match)</span></Badge></td>
        <td className="p-2 text-xs max-w-64">{m.matching.map((x: string) => <div key={x}>{x}</div>)}{!m.matching.length && <span className="text-mute">Nothing matched</span>}</td>
        <td className="p-2 text-xs max-w-64 text-mute">{m.missing.map((x: string) => <div key={x}>{x}</div>)}</td>
        <td className="p-2 whitespace-nowrap text-xs">{m.review_status !== "pending" && <div className="mb-1"><Badge tone={m.review_status === "approved" ? "fern" : "line"}>{m.review_status}</Badge>{m.review_note && <div className="text-mute whitespace-normal max-w-40">{m.review_note}</div>}</div>}
          {canWrite && <div className="space-x-2"><button className="underline" onClick={() => rev(m.profile.id, "approved")}>Approve</button><button className="underline" onClick={() => rev(m.profile.id, "dismissed")}>Dismiss</button>{m.review_status !== "pending" && <button className="underline" onClick={() => rev(m.profile.id, "pending")}>Reset</button>}</div>}</td></tr>))}
        {!data.items.length && <tr><td colSpan={7} className="p-8 text-center text-mute">{data.total === 0 && !min && !review ? "No matches yet. Choose Run matching." : "No candidates match these filters."}</td></tr>}</tbody></table></div>}
    {open != null && <Drawer id={open} onClose={() => setOpen(null)} onChange={load} />}</div>);
}
