import { useCallback, useEffect, useRef, useState } from "react";
import { api, download, downloadPost, post, qs } from "../api";
import { Badge, catTone } from "../ui";
import Drawer from "./Drawer";

const PIPE = ["discovered", "under_review", "shortlisted", "interested", "interviewing", "placed", "rejected", "archived"];
type F = Record<string, string>;

export default function Profiles({ preset, canExport }: { preset: F | null; canExport: boolean }) {
  const [f, setF] = useState<F>(preset ?? {}); const [page, setPage] = useState(1);
  const [data, setData] = useState<{ total: number; items: any[] }>({ total: 0, items: [] });
  const [opts, setOpts] = useState<any>({ countries: [], universities: [], degrees: [], fields: [], years: [] });
  const [saved, setSaved] = useState<any[]>([]); const [hist, setHist] = useState<any[]>([]); const [lists, setLists] = useState<any[]>([]);
  const [vendorOn, setVendorOn] = useState(false); const [picked, setPicked] = useState<number[]>([]); const [open, setOpen] = useState<number | null>(null); const track = useRef(false);
  const load = useCallback(() => {
    const t = track.current; track.current = false;
    api(`/api/profiles?${qs({ ...f, page, track: t ? "true" : "" })}`).then(d => { setData(d); setPicked([]); }).catch(e => alert(e.message));
    api("/api/enrichment/vendor/status").then(v => setVendorOn(v.configured)).catch(() => {}); api("/api/filters").then(setOpts); api("/api/saved-searches").then(setSaved); api("/api/search-history").then(setHist); api("/api/lists").then(setLists);
  }, [f, page]);
  useEffect(() => { load(); }, [load]);
  const change = (patch: F) => { track.current = true; setPage(1); setF(x => ({ ...x, ...patch })); };
  const apply = (filters: F) => { setPage(1); setF(filters); };
  const filterOnly = () => Object.fromEntries(Object.entries(f).filter(([k, v]) => v && !["sort", "order"].includes(k)));
  const sel = (key: string, label: string, list: (string | number)[]) => (
    <select aria-label={label} value={f[key] ?? ""} onChange={e => change({ [key]: e.target.value })}><option value="">{label}</option>{list.map(x => <option key={x}>{x}</option>)}</select>);
  const inp = (key: string, label: string, type = "number") => <input aria-label={label} title={label} placeholder={label} type={type} className="w-32" value={f[key] ?? ""} onChange={e => change({ [key]: e.target.value })} />;
  const bulk = async (action: string, value: string, ids: number[] | null) => {
    try { const r = await post("/api/profiles/bulk", ids ? { ids, action, value } : { filters: filterOnly(), action, value });
      alert(`${r.changed} of ${r.matched} updated${r.skipped ? `, ${r.skipped} skipped (opted out)` : ""}`); load(); } catch (e) { alert((e as Error).message); } };
  const addToList = async (lid: string) => { try { const r = await post(`/api/lists/${lid}/members`, { profile_ids: picked }); alert(`${r.added} added, ${r.already} already there, ${r.opted_out} skipped (opted out)`); load(); } catch (e) { alert((e as Error).message); } };
  const enrichSelected = async () => {
    const lawful_basis = prompt(`Lawful basis for processing these ${picked.length} candidates' data (for example: applied through our website, consent form 7)`); if (!lawful_basis) return;
    try { const r = await post("/api/enrichment/vendor", { profile_ids: picked, lawful_basis });
      if (r.job) { window.dispatchEvent(new CustomEvent("jobs:changed")); alert("Enrichment is running in the background. Progress is in the Background tasks panel."); }
      else { alert("Enrichment finished: " + Object.entries(r.summary).map(([k, v]) => `${v} ${k.replace(/_/g, " ")}`).join(", ")); load(); } } catch (e) { alert((e as Error).message); } };
  const saveSearch = async () => { const name = prompt("Name this search"); if (!name) return;
    try { await post("/api/saved-searches", { name, filters: filterOnly(), sort: f.sort || "score", order: f.order || "desc" }); load(); } catch (e) { alert((e as Error).message); } };

  return (<div><div className="flex flex-wrap justify-between items-end gap-2 mb-4"><h1 className="font-serif text-3xl">All profiles</h1>
    {canExport && <div className="flex gap-3 text-sm">{[["CSV", "csv", "leads.csv", ""], ["Excel", "xlsx", "leads.xlsx", ""], ["High relevance only", "csv", "high-relevance.csv", "&high_only=true"]].map(([l, fmt, n, x]) =>
      <button key={l} className="underline" onClick={() => download(`/api/export?fmt=${fmt}${x}&${qs(f)}`, n).catch(e => alert(e.message))}>{l}</button>)}</div>}</div>
    <div className="flex flex-wrap gap-2 mb-2">
      <input aria-label="Search name or headline" placeholder="Search name or headline" value={f.q ?? ""} onChange={e => { setPage(1); setF({ ...f, q: e.target.value }); }} />
      {sel("country", "Country", opts.countries)}{sel("university", "University", opts.universities)}{sel("degree", "Degree", opts.degrees)}{sel("field", "Field of study", opts.fields)}{sel("year", "Graduation year", opts.years)}
      {sel("category", "Relevance", ["High relevance", "Medium relevance", "Low relevance", "Needs verification"])}{sel("verification", "Verification", ["discovered", "needs_verification", "verified", "rejected", "archived"])}</div>
    <div className="flex flex-wrap gap-2 mb-2">
      {sel("nationality", "Indian background", ["explicit", "unknown"])}{sel("pipeline_status", "Pipeline", PIPE)}{sel("has_work_experience", "Work experience", ["true", "false"])}
      {inp("min_score", "Min score")}{inp("max_score", "Max score")}{inp("min_completeness", "Min completeness %")}{inp("discovered_from", "Discovered from", "date")}{inp("discovered_to", "Discovered to", "date")}
      <select aria-label="Sort" value={`${f.sort ?? "score"}:${f.order ?? "desc"}`} onChange={e => { const [sort, order] = e.target.value.split(":"); change({ sort, order }); }}>
        {[["score:desc", "Relevance, high first"], ["score:asc", "Relevance, low first"], ["name:asc", "Name A-Z"], ["discovered:desc", "Newest discovered"], ["graduation_year:asc", "Graduation year"], ["completeness:desc", "Most complete"]].map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></div>
    <div className="flex flex-wrap gap-2 mb-3 items-center text-sm">
      <select aria-label="Saved searches" value="" onChange={e => { const x = saved.find(s => String(s.id) === e.target.value); if (x) apply({ ...x.filters, sort: x.sort, order: x.order }); }}><option value="">Saved searches ({saved.length})</option>{saved.map(x => <option key={x.id} value={x.id}>{x.name}</option>)}</select>
      <select aria-label="Recent searches" value="" onChange={e => { const x = hist.find(h => String(h.id) === e.target.value); if (x) apply(x.filters); }}><option value="">Recent searches</option>{hist.map(h => <option key={h.id} value={h.id}>{Object.entries(h.filters).map(([k, v]) => `${k}: ${v}`).join(", ")} ({h.total})</option>)}</select>
      <button className="underline" onClick={saveSearch}>Save this search</button><button className="underline" onClick={() => apply({})}>Clear filters</button></div>

    {picked.length > 0 && <div className="flex flex-wrap gap-3 items-center bg-ink text-paper rounded px-3 py-2 mb-2 text-sm"><span>{picked.length} selected</span>
      <select aria-label="Move to stage" className="text-black" value="" onChange={e => e.target.value && bulk("pipeline_status", e.target.value, picked)}><option value="">Move to…</option>{PIPE.slice(1).map(x => <option key={x}>{x}</option>)}</select>
      <select aria-label="Add to list" className="text-black" value="" onChange={e => e.target.value && addToList(e.target.value)}><option value="">Add to list…</option>{lists.map(l => <option key={l.id} value={l.id}>{l.name}</option>)}</select>
      {canExport && <button className="underline" onClick={() => downloadPost("/api/export/selected", { ids: picked, fmt: "csv" }, "selected.csv").catch(e => alert(e.message))}>Export selected</button>}
      {canExport && vendorOn && <button className="underline" onClick={enrichSelected}>Enrich selected</button>}
      <button className="underline" onClick={() => bulk("verification_status", "needs_verification", picked)}>Flag for verification</button>
      <button className="underline" onClick={() => { const v = prompt(`Set stage for all ${data.total} matching profiles`, "under_review"); if (v && confirm(`Move all ${data.total} matches to ${v}?`)) bulk("pipeline_status", v, null); }}>Act on all {data.total} matches</button>
      <button className="underline ml-auto" onClick={() => setPicked([])}>Clear</button></div>}

    <div className="overflow-x-auto bg-surface border border-line rounded-lg"><table className="w-full text-sm">
      <thead className="text-left text-mute border-b border-line"><tr><th scope="col" className="p-2 w-8"><input type="checkbox" aria-label="Select all on this page" checked={picked.length > 0 && picked.length === data.items.length} onChange={e => setPicked(e.target.checked ? data.items.map(p => p.id) : [])} /></th>
        {["Name", "University", "Country", "Degree", "LinkedIn", "Score", "Stage", "Status"].map(h => <th scope="col" key={h} className="p-2 font-medium">{h}</th>)}</tr></thead>
      <tbody>{data.items.map(p => (<tr key={p.id} className="border-b border-line last:border-0 hover:bg-paper cursor-pointer" onClick={() => setOpen(p.id)}>
        <td className="p-2" onClick={e => e.stopPropagation()}><input type="checkbox" aria-label={`Select ${p.name ?? "profile"}`} checked={picked.includes(p.id)} onChange={e => setPicked(e.target.checked ? [...picked, p.id] : picked.filter(i => i !== p.id))} /></td>
        <td className="p-2 font-medium"><button className="text-left font-medium hover:underline" onClick={e => { e.stopPropagation(); setOpen(p.id); }}>{p.name ?? "Unknown"}</button> {p.opted_out && <Badge tone="saffron">opted out</Badge>}</td><td className="p-2">{p.university ?? "–"}</td><td className="p-2">{p.country ?? "–"}</td><td className="p-2">{p.degree ?? "–"}</td>
        <td className="p-2"><a className="underline" href={p.url} target="_blank" rel="noreferrer" onClick={e => e.stopPropagation()}>Open profile</a></td>
        <td className="p-2"><Badge tone={catTone(p.category)}>{p.score}<span className="sr-only"> ({p.category})</span></Badge></td><td className="p-2">{p.pipeline_status}</td><td className="p-2">{p.verification_status}</td></tr>))}
        {!data.items.length && <tr><td colSpan={9} className="p-8 text-center text-mute">No profiles match. Clear a filter or run discovery.</td></tr>}</tbody></table></div>
    <div className="flex items-center gap-3 mt-3 text-sm"><button disabled={page < 2} onClick={() => setPage(page - 1)} className="underline disabled:opacity-40">Previous</button>
      <span>Page {page} of {Math.max(1, Math.ceil(data.total / 25))}</span><button disabled={page * 25 >= data.total} onClick={() => setPage(page + 1)} className="underline disabled:opacity-40">Next</button><span className="text-mute">{data.total} profiles</span></div>
    {open != null && <Drawer id={open} onClose={() => setOpen(null)} onChange={load} />}</div>);
}
