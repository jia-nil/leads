import { useEffect, useState } from "react";
import { api, download, post } from "../api";
import { Badge, Card, catTone } from "../ui";

export default function Lists() {
  const [lists, setLists] = useState<any[]>([]); const [vacs, setVacs] = useState<any[]>([]); const [sel, setSel] = useState<any>(null); const [name, setName] = useState("");
  const load = () => api("/api/lists").then(setLists);
  useEffect(() => { load(); api("/api/vacancies").then(setVacs); }, []);
  const open = (id: number) => api(`/api/lists/${id}`).then(setSel);
  const run = async (fn: () => Promise<unknown>) => { try { await fn(); await load(); if (sel) await open(sel.id); } catch (e) { alert((e as Error).message); } };
  return (<div><h1 className="font-serif text-3xl mb-4">Shortlists</h1>
    <div className="grid lg:grid-cols-3 gap-4">
      <Card title="Candidate lists">
        <div className="flex gap-2 mb-3"><input aria-label="New list name" placeholder="New list name" className="flex-1" value={name} onChange={e => setName(e.target.value)} />
          <button className="bg-ink text-paper rounded px-3 text-sm" onClick={() => run(async () => { await post("/api/lists", { name }); setName(""); })}>Create</button></div>
        {lists.map(l => <button key={l.id} onClick={() => open(l.id)} className={`w-full text-left flex justify-between p-2 rounded border-t border-line ${sel?.id === l.id ? "bg-paper" : ""}`}><span>{l.name}{l.job_id && <span className="block text-xs text-mute">{vacs.find(v => v.id === l.job_id)?.title ?? "Job"}</span>}</span><span className="text-mute">{l.count}</span></button>)}
        {!lists.length && <p className="text-sm text-mute">No lists yet. Create one, then add candidates from All Profiles.</p>}
      </Card>
      <Card className="lg:col-span-2" title={sel ? sel.name : "Select a list"}>
        {sel && <><div className="flex justify-end gap-3 mb-2 text-sm">{["csv", "xlsx"].map(f => <button key={f} className="underline" onClick={() => download(`/api/lists/${sel.id}/export?fmt=${f}`, `list-${sel.id}.${f}`).catch(e => alert(e.message))}>Export {f === "csv" ? "CSV" : "Excel"}</button>)}<button className="underline text-sm" onClick={() => confirm("Delete this list? Candidates are not deleted.") && run(async () => { await api(`/api/lists/${sel.id}`, { method: "DELETE" }); setSel(null); })}>Delete list</button></div>
          <table className="w-full text-sm"><tbody>{sel.items.map((p: any) => <tr key={p.id} className="border-t border-line"><td className="py-2 font-medium">{p.name ?? "Unknown"}</td><td>{p.university ?? "–"}</td><td>{p.country ?? "–"}</td>
            <td><Badge tone={catTone(p.category)}>{p.score}<span className="sr-only"> ({p.category})</span></Badge></td><td>{p.pipeline_status}</td><td className="text-right"><button className="underline" onClick={() => run(() => api(`/api/lists/${sel.id}/members/${p.id}`, { method: "DELETE" }))}>Remove</button></td></tr>)}</tbody></table>
          {!sel.items.length && <p className="text-sm text-mute py-6 text-center">This list is empty.</p>}</>}
      </Card></div></div>);
}
