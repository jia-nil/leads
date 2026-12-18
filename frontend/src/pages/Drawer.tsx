import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { api, fmtDate, post } from "../api";
import { Badge, catTone } from "../ui";

const PIPE = ["discovered", "under_review", "shortlisted", "interested", "interviewing", "placed", "rejected", "archived"];
const H = ({ children }: { children: string }) => <h3 className="font-medium mt-6 mb-2 text-sm">{children}</h3>;

export default function Drawer({ id, onClose, onChange }: { id: number; onClose: () => void; onChange: () => void }) {
  const [d, setD] = useState<any>(null); const [team, setTeam] = useState<any[]>([]); const [lists, setLists] = useState<any[]>([]);
  const [vendor, setVendor] = useState<any>(null); const [note, setNote] = useState(""); const [tag, setTag] = useState(""); const [c, setC] = useState({ channel: "email", summary: "", lawful_basis: "" });
  const reload = () => api(`/api/profiles/${id}`).then(setD);
  const box = useRef<HTMLElement>(null); const opener = useRef<HTMLElement | null>(document.activeElement as HTMLElement | null);
  useEffect(() => {     // everything behind the dialog becomes inert while it is open
    const shell = Array.from(document.querySelectorAll("nav[aria-label='Main'], main")); shell.forEach(e => e.setAttribute("inert", ""));
    return () => { shell.forEach(e => e.removeAttribute("inert")); opener.current?.focus?.(); };
  }, []);
  const ready = d !== null;
  useEffect(() => { if (ready) box.current?.querySelector<HTMLElement>("[data-autofocus]")?.focus(); }, [ready]);
  const keys = (e: React.KeyboardEvent) => {
    if (e.key === "Escape") { e.stopPropagation(); onClose(); return; }
    if (e.key !== "Tab" || !box.current) return;
    const f = Array.from(box.current.querySelectorAll<HTMLElement>('a[href],button:not([disabled]),input:not([disabled]),select:not([disabled]),textarea:not([disabled]),[tabindex]:not([tabindex="-1"])')).filter(el => el.offsetParent !== null);
    if (!f.length) return; const first = f[0], last = f[f.length - 1];
    if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); } else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
  };
  useEffect(() => { reload(); api("/api/enrichment/vendor/status").then(setVendor).catch(() => {}); api("/api/team").then(setTeam); api("/api/lists").then(setLists); }, [id]);
  const run = async (fn: () => Promise<unknown>) => { try { await fn(); await reload(); onChange(); } catch (e) { alert((e as Error).message); } };
  const verify = (status: string, fields: string[] = []) => run(async () => {
    const evidence = prompt("Evidence: what does the source say?"); if (!evidence) return;
    const needs = status === "verified" || fields.length > 0; const source_url = needs ? prompt("Source URL that shows this") : null;
    if (needs && !source_url) return; await post(`/api/profiles/${id}/verify`, { status, evidence, source_url, fields }); });
  if (!d) return null;
  const blocked = d.opted_out || d.consent_status === "withdrawn";
  return createPortal(
    <aside ref={box} role="dialog" aria-modal="true" aria-label="Candidate details" onKeyDown={keys} className="fixed inset-y-0 right-0 w-full max-w-lg bg-surface border-l border-line shadow-xl p-5 overflow-y-auto z-20">
      <button data-autofocus className="float-right text-sm underline" onClick={onClose}>Close</button>
      <h2 className="font-serif text-2xl">{d.name ?? "Unknown"}</h2>
      <a className="underline text-sm break-all" href={d.url} target="_blank" rel="noreferrer">{d.url}</a>
      <p className="mt-2 text-sm">{d.headline ?? "No public headline"}</p>
      <div className="flex flex-wrap gap-2 mt-3"><Badge tone={catTone(d.category)}>{d.score} · {d.category}</Badge><Badge>{d.verification_status}</Badge>
        <Badge>consent: {d.consent_status}</Badge>{d.opted_out && <Badge tone="saffron">opted out</Badge>}</div>
      <dl className="grid grid-cols-2 gap-x-3 gap-y-1.5 text-sm mt-4">
        {([["University", d.university], ["Country", d.country], ["Degree", d.degree], ["Field", d.field_of_study], ["Graduation", d.graduation_year], ["Location", d.location], ["Job title", d.current_job_title], ["Skills", d.skills?.join(", ")],
          ["Indian background", d.nationality_status === "explicit" ? "Evidence on record" : "Not established"], ["First seen", fmtDate(d.first_seen)], ["Last updated", fmtDate(d.updated_at)], ["Retained until", fmtDate(d.retention_until)]] as [string, any][])
          .map(([k, v]) => <div key={k} className="contents"><dt className="text-mute">{k}</dt><dd>{v ?? "Not available"}</dd></div>)}</dl>

      <H>Pipeline and ownership</H>
      <div className="grid grid-cols-2 gap-2 text-sm">
        <label>Stage<select className="w-full mt-1" value={d.pipeline_status} disabled={d.opted_out} onChange={e => run(() => post("/api/profiles/bulk", { ids: [id], action: "pipeline_status", value: e.target.value }))}>{PIPE.map(p => <option key={p}>{p}</option>)}</select></label>
        <label>Assigned recruiter<select className="w-full mt-1" value={d.assigned_to ?? ""} onChange={e => run(() => post(`/api/profiles/${id}/assign`, { user_id: e.target.value ? +e.target.value : null }, "PUT"))}>
          <option value="">Unassigned</option>{team.map(u => <option key={u.id} value={u.id}>{u.email}</option>)}</select></label></div>
      <div className="flex flex-wrap gap-2 items-center mt-3 text-sm">{d.tags.map((t: string) => <span key={t} className="bg-paper border border-line rounded px-2 py-0.5">{t} <button aria-label={`Remove tag ${t}`} className="px-1" onClick={() => run(() => api(`/api/profiles/${id}/tags/${encodeURIComponent(t)}`, { method: "DELETE" }))}>×</button></span>)}
        <input aria-label="Add tag" placeholder="Add tag" className="w-28" value={tag} onChange={e => setTag(e.target.value)} onKeyDown={e => { if (e.key === "Enter" && tag.trim()) run(async () => { await post(`/api/profiles/${id}/tags`, { tag }); setTag(""); }); }} /></div>
      <div className="flex flex-wrap gap-2 items-center mt-3 text-sm"><span className="text-mute">Lists:</span>{d.lists.map((l: any) => <Badge key={l.id}>{l.name}</Badge>)}
        <select aria-label="Add to list" className="w-36" value="" disabled={d.opted_out} onChange={e => e.target.value && run(async () => { const r = await post(`/api/lists/${e.target.value}/members`, { profile_ids: [id] }); if (r.already) alert("Already in that list"); })}>
          <option value="">Add to list…</option>{lists.map(l => <option key={l.id} value={l.id}>{l.name}</option>)}</select></div>

      <H>Why this score</H>
      {d.score_breakdown?.map((b: any) => <div key={b.criterion} className="text-xs border-t border-line py-1.5 flex justify-between gap-3"><span><b>{b.label}</b>: {b.reason}</span><span className="whitespace-nowrap">{b.points} / {b.max}</span></div>)}

      {vendor?.configured && <><H>Data enrichment</H>
        <button className="border border-line rounded px-3 py-1.5 text-sm" onClick={() => run(async () => {
          const lawful_basis = prompt("Lawful basis for processing this candidate's data (for example: applied through our website, consent form 7)"); if (!lawful_basis) return;
          const x = (await post("/api/enrichment/vendor", { profile_ids: [id], lawful_basis })).results[0];
          alert(({ enriched: `Enriched: ${x.fields?.length ?? 0} fields updated.`, no_match: "No confident match was found, so nothing changed and nothing was charged.", skipped_recent: "Already enriched in the last 30 days.",
            skipped_opted_out: "This candidate opted out, so they were not looked up.", skipped_consent_withdrawn: "This candidate withdrew consent, so they were not looked up.", budget_reached: "The monthly enrichment budget is used up." } as Record<string, string>)[x.outcome] ?? x.message ?? x.outcome); })}>Enrich from data vendor</button>
        <p className="text-xs text-mute mt-1">Fills job title, skills, education and experience from a licensed provider. It never sets Indian background, which still needs evidence.</p></>}
      <H>Verification</H>
      <div className="flex flex-wrap gap-2 text-sm"><button className="bg-fern text-white rounded px-3 py-1.5" onClick={() => verify("verified", ["nationality_status"])}>Confirm Indian background</button>
        <button className="border border-line rounded px-3 py-1.5" onClick={() => verify("needs_verification")}>Needs verification</button><button className="border border-line rounded px-3 py-1.5" onClick={() => verify("rejected")}>Reject</button></div>
      {d.verifications.map((v: any) => <div key={v.id} className="text-xs border-t border-line py-1.5 mt-1"><b>{v.status}</b>{v.field ? ` (${v.field})` : ""}: {v.evidence}{v.source_url && <> · <a className="underline" href={v.source_url} target="_blank" rel="noreferrer">source</a></>}</div>)}

      <H>Recruiter notes</H>
      <textarea aria-label="New note" className="w-full" rows={2} placeholder="Add a note" value={note} onChange={e => setNote(e.target.value)} />
      <button className="bg-ink text-paper rounded px-3 py-1.5 text-sm mt-1" onClick={() => run(async () => { await post(`/api/profiles/${id}/notes`, { body: note }); setNote(""); })}>Add note</button>
      {d.notes.map((n: any) => <div key={n.id} className="text-sm border-t border-line py-2 mt-2"><div className="text-xs text-mute">{n.author} · {fmtDate(n.created_at)} <button className="underline ml-2" onClick={() => run(() => api(`/api/notes/${n.id}`, { method: "DELETE" }))}>Delete</button></div>{n.body}</div>)}

      <H>Consent and contact record</H>
      <div className="flex gap-2 text-sm">{(["granted", "withdrawn"] as const).map(s => <button key={s} className="border border-line rounded px-3 py-1.5" disabled={d.opted_out}
        onClick={() => { const reference = prompt(`Where is the ${s} consent documented? (form ID, email date…)`); if (reference) run(() => post(`/api/profiles/${id}/consent`, { status: s, reference })); }}>Record consent {s}</button>)}</div>
      {d.consent.map((x: any, i: number) => <div key={i} className="text-xs border-t border-line py-1 mt-1">{x.status} · {x.reference} · {fmtDate(x.at)}</div>)}
      <p className="text-xs text-mute mt-3">This logs contact that happened outside the platform. It never sends messages.</p>
      {blocked ? <p className="text-sm mt-2">Contact logging is disabled: {d.opted_out ? "the candidate has opted out" : "consent was withdrawn"}.</p> : (
        <div className="grid gap-2 mt-2 text-sm"><div className="flex gap-2"><select aria-label="Channel" value={c.channel} onChange={e => setC({ ...c, channel: e.target.value })}>{["email", "phone", "video", "event", "referral", "other"].map(x => <option key={x}>{x}</option>)}</select>
          <input aria-label="Lawful basis" className="flex-1" placeholder="Lawful basis (e.g. consent, form #12)" value={c.lawful_basis} onChange={e => setC({ ...c, lawful_basis: e.target.value })} /></div>
          <input aria-label="Summary" placeholder="What happened?" value={c.summary} onChange={e => setC({ ...c, summary: e.target.value })} />
          <button className="border border-line rounded px-3 py-1.5 justify-self-start" onClick={() => run(async () => { await post(`/api/profiles/${id}/contacts`, c); setC({ ...c, summary: "" }); })}>Log contact</button></div>)}
      {d.contacts.map((x: any) => <div key={x.id} className="text-xs border-t border-line py-1.5 mt-1">{fmtDate(x.occurred_at)} · {x.channel} · {x.summary} <span className="text-mute">({x.lawful_basis}, {x.by})</span></div>)}

      <H>Sources</H>
      {d.sources.map((s: any) => <div key={s.id} className="text-xs border-t border-line py-1.5"><div className="text-mute">{s.provider} · {fmtDate(s.discovered_at)}</div>{s.title && <div className="font-medium">{s.title}</div>}{s.snippet}</div>)}
      <H>Change history</H>
      {d.history.map((h: any) => <div key={h.id} className="text-xs border-t border-line py-1">{fmtDate(h.at)} · {h.field}{h.old ? `: ${h.old} → ${h.new}` : ""}</div>)}

      <div className="mt-8 flex flex-wrap gap-4 text-sm">
        <button className="underline" onClick={() => { const days = prompt("Keep this profile for how many more days?", "90"); const reason = days && prompt("Documented reason for keeping it"); if (days && reason) run(() => post(`/api/profiles/${id}/retention`, { days: +days, reason })); }}>Extend retention</button>
        <button className="underline" onClick={() => { const reason = prompt("Why should this profile be deleted? An admin will review the request."); if (reason) run(async () => { await post("/api/deletion-requests", { profile_id: id, reason }); alert("Deletion request sent to an admin."); }); }}>Request deletion</button></div>
      {!d.opted_out && <button className="mt-4 text-sm underline text-red-600" onClick={() => confirm("Record an opt-out? The candidate is archived, removed from lists and can no longer be contacted or shortlisted.") && run(() => post(`/api/profiles/${id}/opt-out`, { reason: prompt("Reason (optional)") ?? undefined }))}>Record opt-out request</button>}
    </aside>, document.body);
}
