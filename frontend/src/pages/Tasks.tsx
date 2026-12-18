import { useEffect, useState } from "react";
import { api, fmtDate, post, qs } from "../api";
import { Badge, Card } from "../ui";

type Task = { id: number; profile_id: number; profile_name: string | null; assigned_email: string | null; text: string; due_date: string; done: boolean; overdue: boolean };

export default function Tasks({ canWrite, isAdmin }: { canWrite: boolean; isAdmin: boolean }) {
  const [tasks, setTasks] = useState<Task[]>([]); const [status, setStatus] = useState("open"); const [scope, setScope] = useState("mine"); const [err, setErr] = useState("");
  const [find, setFind] = useState(""); const [matches, setMatches] = useState<any[]>([]); const [profile, setProfile] = useState<any>(null);
  const [text, setText] = useState(""); const [due, setDue] = useState(new Date().toISOString().slice(0, 10));
  const load = () => api(`/api/tasks?${qs({ status, scope })}`).then(setTasks).catch(e => setErr(e.message));
  useEffect(() => { load(); }, [status, scope]);
  useEffect(() => { if (find.trim().length < 2) { setMatches([]); return; } const t = setTimeout(() => api(`/api/profiles?${qs({ q: find, size: 5 })}`).then(r => setMatches(r.items)).catch(() => {}), 300); return () => clearTimeout(t); }, [find]);
  const run = async (fn: () => Promise<unknown>) => { setErr(""); try { await fn(); await load(); } catch (e) { setErr((e as Error).message); } };
  const create = () => run(async () => { await post("/api/tasks", { profile_id: profile.id, text, due_date: due }); setText(""); setProfile(null); setFind(""); });
  return (<div><h1 className="font-serif text-3xl mb-4">Tasks</h1>
    {err && <p role="alert" className="text-sm text-red-600 mb-3">{err}</p>}
    <div className="grid lg:grid-cols-3 gap-4">
      {canWrite && <Card title="New follow-up">
        <label className="block text-sm mb-1" htmlFor="task-find">Candidate</label>
        {profile ? <p className="text-sm mb-2">{profile.name ?? "Unknown"} <button className="underline ml-2" onClick={() => setProfile(null)}>Change</button></p> : <>
          <input id="task-find" placeholder="Search by name" className="w-full mb-1" value={find} onChange={e => setFind(e.target.value)} />
          <ul className="mb-2">{matches.map(m => <li key={m.id}><button className="underline text-sm" onClick={() => { setProfile(m); setMatches([]); }}>{m.name ?? "Unknown"}{m.university ? ` · ${m.university}` : ""}</button></li>)}</ul></>}
        <label className="block text-sm mb-1" htmlFor="task-text">What needs doing</label>
        <input id="task-text" maxLength={500} className="w-full mb-2" value={text} onChange={e => setText(e.target.value)} />
        <label className="block text-sm mb-1" htmlFor="task-due">Due</label>
        <input id="task-due" type="date" className="w-full mb-3" value={due} onChange={e => setDue(e.target.value)} />
        <button disabled={!profile || !text.trim()} onClick={create} className="bg-ink text-paper rounded px-3 py-2 text-sm disabled:opacity-50">Add task</button>
      </Card>}
      <Card className={canWrite ? "lg:col-span-2" : "lg:col-span-3"} title="Follow-ups">
        <div className="flex gap-3 mb-3 text-sm">
          <select aria-label="Status" value={status} onChange={e => setStatus(e.target.value)}><option value="open">Open</option><option value="done">Done</option><option value="all">All</option></select>
          {isAdmin && <select aria-label="Whose tasks" value={scope} onChange={e => setScope(e.target.value)}><option value="mine">Mine</option><option value="all">Everyone</option></select>}
        </div>
        <table className="w-full text-sm"><tbody>{tasks.map(t => <tr key={t.id} className="border-t border-line">
          <td className="py-2 w-8"><input type="checkbox" aria-label={`Mark "${t.text}" ${t.done ? "open" : "done"}`} checked={t.done} disabled={!canWrite} onChange={() => run(() => api(`/api/tasks/${t.id}/${t.done ? "reopen" : "complete"}`, { method: "POST" }))} /></td>
          <td className={t.done ? "line-through text-mute" : ""}>{t.text}<span className="block text-xs text-mute">{t.profile_name ?? "Unknown"}{scope === "all" && t.assigned_email ? ` · ${t.assigned_email}` : ""}</span></td>
          <td className="whitespace-nowrap">{fmtDate(t.due_date)} {t.overdue && <Badge tone="saffron">Overdue</Badge>}</td>
          <td className="text-right">{canWrite && <button className="underline" onClick={() => confirm("Delete this task?") && run(() => api(`/api/tasks/${t.id}`, { method: "DELETE" }))}>Delete</button>}</td></tr>)}</tbody></table>
        {!tasks.length && <p className="text-sm text-mute py-6 text-center">No tasks here.</p>}
      </Card></div></div>);
}
