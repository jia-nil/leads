import { useEffect, useState } from "react";
import { api, post } from "../api";
import { Badge, Card } from "../ui";

const parseCsv = (t: string) => {
  const rows: string[][] = []; let row: string[] = [], cell = "", q = false;
  for (let i = 0; i < t.length; i++) { const c = t[i];
    if (q) { if (c === '"' && t[i + 1] === '"') { cell += '"'; i++; } else if (c === '"') q = false; else cell += c; }
    else if (c === '"') q = true; else if (c === ",") { row.push(cell); cell = ""; }
    else if (c === "\n" || c === "\r") { if (c === "\r" && t[i + 1] === "\n") i++; row.push(cell); rows.push(row); row = []; cell = ""; } else cell += c; }
  if (cell || row.length) { row.push(cell); rows.push(row); }
  const [h, ...r] = rows.filter(x => x.some(v => v.trim()));
  return h ? r.map(x => Object.fromEntries(h.map((k, i) => [k.trim(), x[i]?.trim() ?? ""]))) : [];
};

export default function Discover() {
  const [job, setJob] = useState<any>(null); const [max, setMax] = useState(10); const [msg, setMsg] = useState("");
  const [rows, setRows] = useState<Record<string, string>[]>([]); const [ref, setRef] = useState(""); const [res, setRes] = useState<any>(null);
  const refresh = () => api("/api/jobs").then(j => setJob(j[0] ?? null));
  useEffect(() => { refresh(); }, []);
  useEffect(() => { if (job?.status !== "running") return; const t = setInterval(refresh, 3000); return () => clearInterval(t); }, [job?.status]);
  const run = async () => { setMsg(""); try { await post("/api/crawl", { max_queries: max }); setMsg("Discovery started."); setTimeout(refresh, 1500); } catch (e) { setMsg((e as Error).message); } };
  const imp = async () => { try { setRes(await post("/api/enrichment/import", { consent_reference: ref, rows })); } catch (e) { setRes({ error: (e as Error).message }); } };
  return (<div className="space-y-6 max-w-3xl">
    <h1 className="font-serif text-3xl">Discover candidates</h1>
    <Card title="Run search discovery">
      <p className="text-sm text-mute mb-3">Queries are generated from your universities, countries, degrees and fields, then sent to the configured licensed search provider. Only titles, snippets and URLs come back; LinkedIn pages are never opened.</p>
      <div className="flex gap-2 items-center"><label htmlFor="mq" className="text-sm">Queries</label><input id="mq" type="number" min={1} max={200} className="w-24" value={max} onChange={e => setMax(+e.target.value)} />
        <button onClick={run} className="bg-ink text-paper rounded px-4 py-2 text-sm">Run discovery</button><span className="text-sm text-mute">{msg}</span></div>
      {job && <div className="mt-4 text-sm border-t border-line pt-3"><div className="flex gap-2 items-center mb-1">Latest job #{job.id} <Badge tone={job.status === "completed" ? "fern" : job.status === "running" ? "line" : "saffron"}>{job.status}</Badge></div>
        <div className="text-mute">{job.queries_done} queries ok, {job.queries_failed} failed · {job.hits_seen} hits · {job.new_profiles} new, {job.updated_profiles} updated, {job.duplicates} duplicate, {job.skipped} rejected</div></div>}
    </Card>
    <Card title="Import consented candidates (CSV)">
      <p className="text-sm text-mute mb-3">Use for candidates who submitted their details to you or whose data comes from a licensed source. Required column: <code>linkedin_url</code>. Optional: name, university, country, degree, field_of_study, graduation_year, current_job_title, location, education_status, self_declared_indian.</p>
      <input type="file" accept=".csv" aria-label="CSV file" onChange={async e => { const f = e.target.files?.[0]; if (f) setRows(parseCsv(await f.text())); setRes(null); }} />
      {rows.length > 0 && <div className="mt-3 flex flex-wrap gap-2 items-center text-sm"><span>{rows.length} rows ready.</span>
        <input aria-label="Consent reference" placeholder="Consent reference (form ID, agreement…)" className="w-72" value={ref} onChange={e => setRef(e.target.value)} />
        <button disabled={!ref.trim()} onClick={imp} className="bg-ink text-paper rounded px-4 py-2 disabled:opacity-40">Import</button></div>}
      {res && <p role="status" className="mt-3 text-sm">{res.error ?? `${res.created} created, ${res.updated} updated, ${res.unchanged} unchanged, ${res.rejected} rejected`}</p>}
    </Card></div>);
}
