import { useEffect, useState } from "react";
import { api, fmtDate, post } from "../api";
import { Badge, Card, Stat } from "../ui";

const TABS = ["Overview", "Users", "Audit log", "Providers and retention", "Compliance"];
const run = async (fn: () => Promise<unknown>, done?: () => void) => { try { await fn(); done?.(); } catch (e) { alert((e as Error).message); } };

function Overview() {
  const [o, setO] = useState<any>(null); const [em, setEm] = useState<any>(null); const [bk, setBk] = useState<any>(null); useEffect(() => { api("/api/admin/overview").then(setO); api("/api/admin/email").then(setEm); api("/api/admin/backups").then(setBk); }, []); if (!o) return null;
  return (<div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
    <Stat label="Active users" value={o.users.admin + o.users.recruiter + o.users.viewer} hint={`${o.users.admin} admin · ${o.users.recruiter} recruiter · ${o.users.viewer} viewer`} />
    <Stat label="Schedules" value={o.schedules.active} hint={`${o.schedules.paused} paused`} /><Stat label="Jobs needing attention (7d)" value={o.jobs_needing_attention_7d} />
    <Stat label="Audit events (24h)" value={o.audit_events_24h} /><Stat label="Pending deletions" value={o.compliance.pending_deletions} /><Stat label="Opted out / suppressed" value={`${o.compliance.opted_out} / ${o.compliance.suppressed}`} />
    <Stat label="Expiring in 30 days" value={o.retention.expiring_30d} hint={`${o.retention.expired_awaiting_sweep} expired, awaiting sweep`} />
    {bk && <Stat label="Backups" value={<Badge tone={bk.state === "ok" ? "fern" : ["untested", "not_configured"].includes(bk.state) ? "line" : "saffron"}>{{ ok: "Healthy", untested: "Running", not_configured: "Not set up" }[bk.state as string] ?? "Needs attention"}</Badge>} hint={bk.message} />}
    {em && <Stat label="Email" value={em.configured ? "On" : "Off"} hint={em.configured ? `${em.sent_24h} sent in 24h · ${em.pending} waiting · ${em.failed} failed` : "set SMTP_HOST to enable"} />}
    <Stat label="Search API this month" value={o.api.map((a: any) => `${a.used}${a.limit ? `/${a.limit}` : ""}`).join(", ") || "0"} hint={o.api.map((a: any) => a.provider).join(", ")} /></div>);
}

function Users() {
  const [sec, setSec] = useState<any>(null); const loadSec = () => api("/api/admin/security").then(setSec); useEffect(() => { loadSec(); }, []);
  const [rows, setRows] = useState<any[]>([]); const [n, setN] = useState({ email: "", password: "", role: "recruiter" });
  const load = () => api("/api/users").then(setRows); useEffect(() => { load(); }, []);
  return (<div className="space-y-4">{sec && <Card title="Two-factor authentication"><label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={sec.require_mfa_admins} onChange={e => run(() => post("/api/admin/security", { require_mfa_admins: e.target.checked }, "PUT"), loadSec)} />Require two-factor authentication for admins</label>
      <p className="text-xs text-mute mt-1">{sec.admins_without_mfa} active admin(s) have not set it up yet. When this is on they must set it up at their next request. You need it on your own account first.</p></Card>}<Card title="Add user"><div className="flex flex-wrap gap-2 text-sm"><input aria-label="Email" placeholder="Email" value={n.email} onChange={e => setN({ ...n, email: e.target.value })} />
    <input aria-label="Temporary password" type="password" placeholder="Password (10+ characters)" value={n.password} onChange={e => setN({ ...n, password: e.target.value })} />
    <select aria-label="Role" value={n.role} onChange={e => setN({ ...n, role: e.target.value })}><option>admin</option><option>recruiter</option><option>viewer</option></select>
    <button className="bg-ink text-paper rounded px-4 py-1.5" onClick={() => run(() => post("/api/users", n), () => { setN({ ...n, email: "", password: "" }); load(); })}>Add</button></div></Card>
    <table className="w-full text-sm bg-surface border border-line rounded-lg"><thead className="text-left text-mute"><tr>{["Email", "Role", "Status", "2FA", ""].map(h => <th scope="col" key={h} className="p-2 font-medium">{h}</th>)}</tr></thead>
      <tbody>{rows.map(u => <tr key={u.id} className="border-t border-line"><td className="p-2">{u.email}</td>
        <td className="p-2"><select aria-label={`Role for ${u.email}`} value={u.role} onChange={e => run(() => post(`/api/users/${u.id}/role`, { role: e.target.value }, "PATCH"), load)}><option>admin</option><option>recruiter</option><option>viewer</option></select></td>
        <td className="p-2">{u.is_active ? <Badge tone="fern">active</Badge> : <Badge>disabled</Badge>}</td>
        <td className="p-2">{u.mfa_enabled ? <><Badge tone="fern">on</Badge> <button className="underline ml-2" onClick={() => confirm(`Turn off two-factor for ${u.email}? Use this when they lost their device and recovery codes.`) && run(() => post(`/api/users/${u.id}/mfa/reset`, {}), load)}>Reset</button></> : <span className="text-mute">off</span>}</td>
        <td className="p-2 space-x-3"><button className="underline" onClick={() => run(() => api(`/api/users/${u.id}/${u.is_active ? "deactivate" : "activate"}`, { method: u.is_active ? "PATCH" : "POST" }), load)}>{u.is_active ? "Disable" : "Enable"}</button>
          <button className="underline" onClick={() => { const password = prompt("New password (10+ characters)"); if (password) run(() => post(`/api/users/${u.id}/password`, { password })); }}>Reset password</button></td></tr>)}</tbody></table></div>);
}

function Audit() {
  const [d, setD] = useState<any>({ items: [], total: 0 }); const [action, setAction] = useState(""); const [page, setPage] = useState(1);
  useEffect(() => { api(`/api/audit/search?page=${page}&action=${encodeURIComponent(action)}`).then(setD); }, [action, page]);
  return (<div><input aria-label="Filter by action" placeholder="Filter by action" className="mb-3" value={action} onChange={e => { setPage(1); setAction(e.target.value); }} />
    <table className="w-full text-sm bg-surface border border-line rounded-lg"><thead className="text-left text-mute"><tr>{["When", "User", "Action", "Target"].map(h => <th scope="col" key={h} className="p-2 font-medium">{h}</th>)}</tr></thead>
      <tbody>{d.items.map((a: any) => <tr key={a.id} className="border-t border-line"><td className="p-2 whitespace-nowrap">{fmtDate(a.at)}</td><td className="p-2">{a.user ?? "–"}</td><td className="p-2">{a.action}</td><td className="p-2 text-mute">{a.target}</td></tr>)}</tbody></table>
    <div className="flex gap-3 mt-2 text-sm"><button disabled={page < 2} className="underline disabled:opacity-40" onClick={() => setPage(page - 1)}>Previous</button><span>{d.total} events</span><button disabled={page * 50 >= d.total} className="underline disabled:opacity-40" onClick={() => setPage(page + 1)}>Next</button></div></div>);
}

function Providers() {
  const [vend, setVend] = useState<any>(null); const [ve, setVe] = useState<any>(null); const [ps, setPs] = useState<any[]>([]); const [st, setSt] = useState<any>(null); const [sw, setSw] = useState<any>(null); const [edit, setEdit] = useState<Record<string, any>>({});
  const load = () => { api("/api/enrichment/vendor/status").then(v => { setVend(v); setVe({ monthly_limit: v.monthly_limit, cost_per_search: v.cost_per_match }); }); api("/api/admin/providers").then(setPs); api("/api/admin/settings").then(setSt); }; useEffect(load, []);
  return (<div className="space-y-4"><Card title="Search providers">
    <p className="text-xs text-mute mb-3">API keys are read from the server environment and never stored here.</p>
    <table className="w-full text-sm"><thead className="text-left text-mute"><tr>{["Provider", "Status", "Monthly limit", "Cost / search", "Used", ""].map(h => <th scope="col" key={h} className="pb-1 font-medium">{h}</th>)}</tr></thead>
      <tbody>{ps.map(p => { const e = edit[p.name] ?? { monthly_limit: p.monthly_limit, cost_per_search: p.cost_per_search };
        return <tr key={p.name} className="border-t border-line"><td className="py-2">{p.name} {p.active && <Badge tone="fern">active</Badge>}</td>
          <td className="text-xs">{!p.implemented ? "not implemented" : p.credentials_present ? "ready" : `needs ${p.env.join(", ")}`}</td>
          <td><input aria-label={`${p.name} monthly limit`} type="number" className="w-24" value={e.monthly_limit} onChange={x => setEdit({ ...edit, [p.name]: { ...e, monthly_limit: +x.target.value } })} /></td>
          <td><input aria-label={`${p.name} cost per search`} type="number" step="0.001" className="w-24" value={e.cost_per_search} onChange={x => setEdit({ ...edit, [p.name]: { ...e, cost_per_search: +x.target.value } })} /></td><td>{p.used_this_month}</td>
          <td className="space-x-3 whitespace-nowrap"><button className="underline" onClick={() => run(() => post(`/api/admin/providers/${p.name}`, e, "PUT"), load)}>Save</button>
            {!p.active && p.implemented && <button className="underline" onClick={() => run(() => post("/api/admin/active-provider", { name: p.name }, "PUT"), load)}>Make active</button>}</td></tr>; })}</tbody></table></Card>
    {vend && ve && <Card title="Data enrichment (People Data Labs)">
      <p className="text-xs text-mute mb-3">{vend.configured ? "Connected: the API key is set in the server environment." : "Not connected. Set PDL_API_KEY in the server environment to turn this on."} Only matched profiles are billed. Candidates who opted out or withdrew consent are never looked up, and profiles enriched in the last {vend.repeat_days} days are skipped.</p>
      <div className="flex flex-wrap gap-4 items-end text-sm"><label>Monthly limit (matches, 0 = none)<input aria-label="Enrichment monthly limit" type="number" className="block w-28 mt-1" value={ve.monthly_limit} onChange={e => setVe({ ...ve, monthly_limit: +e.target.value })} /></label>
        <label>Cost per match<input aria-label="Enrichment cost per match" type="number" step="0.001" className="block w-28 mt-1" value={ve.cost_per_search} onChange={e => setVe({ ...ve, cost_per_search: +e.target.value })} /></label>
        <span>Used this month: {vend.used_this_month}</span><button className="underline" onClick={() => run(() => post("/api/admin/providers/pdl", ve, "PUT"), load)}>Save</button></div></Card>}
    {st && <Card title="Data retention"><div className="flex flex-wrap gap-4 text-sm items-end">
      <label>Keep profiles for (days)<input type="number" className="block w-28 mt-1" value={st.retention_days} onChange={e => setSt({ ...st, retention_days: +e.target.value })} /></label>
      <label>Keep cached search results for (days)<input type="number" className="block w-28 mt-1" value={st.cache_retention_days} onChange={e => setSt({ ...st, cache_retention_days: +e.target.value })} /></label>
      <button className="bg-ink text-paper rounded px-4 py-1.5" onClick={() => run(() => post("/api/admin/settings", st, "PUT"), load)}>Save</button></div>
      <p className="text-xs text-mute mt-2">The profile period applies to profiles collected from now on. Extend an individual profile from its details panel.</p>
      <div className="flex gap-4 mt-4 text-sm items-center"><button className="border border-line rounded px-3 py-1.5" onClick={() => run(async () => setSw(await post("/api/admin/retention/sweep?dry_run=true", {})))}>Preview sweep</button>
        <button className="border border-line rounded px-3 py-1.5" onClick={() => confirm("Permanently delete every expired profile and purge old cached results?") && run(async () => setSw(await post("/api/admin/retention/sweep?dry_run=false", {})), load)}>Run sweep now</button>
        {sw && <span role="status">{sw.dry_run ? "Would delete" : "Deleted"} {sw.profiles} profiles and {sw.cache_rows} cached results.</span>}</div></Card>}</div>);
}

function Compliance() {
  const [dr, setDr] = useState<any[]>([]); const [oo, setOo] = useState<any[]>([]); const [sp, setSp] = useState<any[]>([]);
  const load = () => { api("/api/deletion-requests").then(setDr); api("/api/admin/opt-outs").then(setOo); api("/api/admin/suppressions").then(setSp); }; useEffect(load, []);
  return (<div className="space-y-4">
    <Card title="Deletion requests">{dr.map(r => <div key={r.id} className="border-t border-line py-2 text-sm flex flex-wrap gap-3 items-center"><div className="flex-1 min-w-52"><div className="break-all">{r.profile_url}</div><div className="text-xs text-mute">{r.requested_by} · {fmtDate(r.requested_at)} · {r.reason}{r.note && ` · note: ${r.note}`}</div></div>
      <Badge tone={r.status === "pending" ? "saffron" : r.status === "completed" ? "fern" : "line"}>{r.status}</Badge>
      {r.status === "pending" && <><button className="underline" onClick={() => confirm("Delete this profile everywhere and block it from being collected again?") && run(() => post(`/api/deletion-requests/${r.id}/approve`, {}), load)}>Approve and delete</button>
        <button className="underline" onClick={() => { const note = prompt("Why is this rejected?"); if (note) run(() => post(`/api/deletion-requests/${r.id}/reject`, { note }), load); }}>Reject</button></>}</div>)}
      {!dr.length && <p className="text-sm text-mute">No requests.</p>}</Card>
    <Card title="Opted-out candidates">{oo.map(p => <div key={p.id} className="border-t border-line py-1.5 text-sm">{p.name ?? "Unknown"} · <span className="text-mute break-all">{p.url}</span> · {fmtDate(p.opted_out_at)}</div>)}{!oo.length && <p className="text-sm text-mute">None.</p>}</Card>
    <Card title="Suppression list"><p className="text-xs text-mute mb-2">These URLs are never collected. Removing one allows it to be discovered again.</p>
      {sp.map(s => <div key={s.id} className="border-t border-line py-1.5 text-sm flex gap-3"><span className="flex-1 break-all">{s.url}</span><span className="text-mute">{s.reason ?? ""}</span>
        <button className="underline" onClick={() => confirm("Allow this profile to be collected again?") && run(() => api(`/api/admin/suppressions/${s.id}`, { method: "DELETE" }), load)}>Remove</button></div>)}{!sp.length && <p className="text-sm text-mute">Empty.</p>}</Card></div>);
}

export default function Admin() {
  const [tab, setTab] = useState(TABS[0]); const View = { Overview, Users, "Audit log": Audit, "Providers and retention": Providers, Compliance }[tab as "Overview"];
  return (<div className="mt-10"><h2 className="font-serif text-2xl mb-3">Administration</h2>
    <div role="tablist" className="flex flex-wrap gap-1 mb-4 border-b border-line">{TABS.map(t => <button key={t} role="tab" aria-selected={tab === t} onClick={() => setTab(t)} className={`px-3 py-2 text-sm -mb-px border-b-2 ${tab === t ? "border-saffron font-medium" : "border-transparent text-mute"}`}>{t}</button>)}</div><View /></div>);
}
