import { useEffect, useState } from "react";
import { api, post } from "../api";
import { Badge, Card } from "../ui";

const TYPES = ["full_time", "part_time", "contract", "internship", "graduate_scheme"];
const blank = { title: "", employer: "", country: "", employment_type: "full_time", degrees: "", fields: "", skills: "", years: "", notes: "", description: "" };
const list = (s: string) => s.split(",").map(x => x.trim()).filter(Boolean);

export default function Jobs({ canWrite }: { canWrite: boolean }) {
  const [rows, setRows] = useState<any[]>([]); const [f, setF] = useState(blank); const [editing, setEditing] = useState<number | null>(null); const [err, setErr] = useState("");
  const load = () => api("/api/vacancies").then(setRows);
  useEffect(() => { load(); }, []);
  const set = (k: string, v: string) => setF({ ...f, [k]: v });
  const save = async () => { setErr("");
    const body = { title: f.title, employer: f.employer, country: f.country, employment_type: f.employment_type, required_degrees: list(f.degrees), required_fields: list(f.fields),
      required_skills: list(f.skills), min_experience_years: f.years ? +f.years : null, experience_notes: f.notes || null, description: f.description || null };
    try { await post(editing ? `/api/vacancies/${editing}` : "/api/vacancies", body, editing ? "PUT" : "POST"); setF(blank); setEditing(null); load(); } catch (e) { setErr((e as Error).message); } };
  const edit = (v: any) => { setEditing(v.id); setF({ title: v.title, employer: v.employer, country: v.country ?? "", employment_type: v.employment_type, degrees: v.required_degrees.join(", "),
    fields: v.required_fields.join(", "), skills: v.required_skills.join(", "), years: v.min_experience_years ?? "", notes: v.experience_notes ?? "", description: v.description ?? "" }); scrollTo({ top: 0 }); };
  const act = async (fn: () => Promise<unknown>) => { try { await fn(); load(); } catch (e) { alert((e as Error).message); } };
  const input = (k: keyof typeof blank, label: string, cls = "") => <label className={`block text-sm ${cls}`}>{label}<input className="w-full mt-1" value={f[k]} onChange={e => set(k, e.target.value)} /></label>;
  return (<div className="space-y-6"><h1 className="font-serif text-3xl">Jobs</h1>
    {canWrite && <Card title={editing ? `Edit vacancy #${editing}` : "New vacancy"}>
      <div className="grid sm:grid-cols-3 gap-3">{input("title", "Job title")}{input("employer", "Employer")}{input("country", "Country")}
        <label className="block text-sm">Employment type<select className="w-full mt-1" value={f.employment_type} onChange={e => set("employment_type", e.target.value)}>{TYPES.map(t => <option key={t}>{t}</option>)}</select></label>
        {input("degrees", "Required degrees (comma separated)")}{input("fields", "Required fields of study")}{input("skills", "Required skills", "sm:col-span-2")}{input("years", "Minimum years of experience")}
        <label className="block text-sm sm:col-span-3">Experience requirements and description<textarea className="w-full mt-1" rows={3} value={f.description} onChange={e => set("description", e.target.value)} /></label></div>
      <p className="text-xs text-mute mt-2">Add at least one of degree, field, skill, experience or country so candidates can be matched. Skills are matched against headlines, titles and work experience on record.</p>
      {err && <p role="alert" className="text-sm text-red-600 mt-2">{err}</p>}
      <div className="flex gap-3 mt-3"><button className="bg-ink text-paper rounded px-4 py-2 text-sm" onClick={save}>{editing ? "Save changes" : "Create vacancy"}</button>
        {editing && <button className="underline text-sm" onClick={() => { setEditing(null); setF(blank); }}>Cancel</button>}</div></Card>}
    <div className="overflow-x-auto bg-surface border border-line rounded-lg"><table className="w-full text-sm">
      <thead className="text-left text-mute border-b border-line"><tr>{["Title", "Employer", "Country", "Type", "Requirements", "Status", "Matches", ""].map(h => <th scope="col" key={h} className="p-2 font-medium">{h}</th>)}</tr></thead>
      <tbody>{rows.map(v => (<tr key={v.id} className="border-b border-line last:border-0 align-top"><td className="p-2 font-medium">{v.title}</td><td className="p-2">{v.employer}</td><td className="p-2">{v.country ?? "–"}</td><td className="p-2">{v.employment_type}</td>
        <td className="p-2 text-xs text-mute">{[...v.required_degrees, ...v.required_fields, ...v.required_skills, v.min_experience_years ? `${v.min_experience_years}+ yrs` : ""].filter(Boolean).join(" · ")}</td>
        <td className="p-2"><Badge tone={v.status === "open" ? "fern" : "line"}>{v.status}</Badge></td><td className="p-2">{v.matches} ({v.approved} approved)</td>
        <td className="p-2 whitespace-nowrap space-x-3"><a className="underline" href={`#/matching/${v.id}`}>Matches</a>
          {canWrite && <><button className="underline" onClick={() => edit(v)}>Edit</button>
            <button className="underline" onClick={() => act(() => api(`/api/vacancies/${v.id}/status?status=${v.status === "open" ? "closed" : "open"}`, { method: "PATCH" }))}>{v.status === "open" ? "Close" : "Reopen"}</button>
            <button className="underline" onClick={() => confirm(`Delete "${v.title}" and its match results? Candidate lists are kept.`) && act(() => api(`/api/vacancies/${v.id}`, { method: "DELETE" }))}>Delete</button></>}</td></tr>))}
        {!rows.length && <tr><td colSpan={8} className="p-8 text-center text-mute">No vacancies yet.</td></tr>}</tbody></table></div></div>);
}
