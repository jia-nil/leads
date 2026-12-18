export const token = () => localStorage.getItem("token") ?? "";
export const authed = (u: string, init: RequestInit = {}) =>
  fetch(u, { ...init, headers: { "Content-Type": "application/json", ...(init.headers as object), Authorization: `Bearer ${token()}` } });
export const api = async (u: string, init?: RequestInit): Promise<any> => {
  const r = await authed(u, init);
  if (r.status === 401) { localStorage.removeItem("token"); location.reload(); }
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(typeof j.detail === "string" ? j.detail : "Request failed");
  return j;
};
export const post = (u: string, body: unknown, method = "POST") => api(u, { method, body: JSON.stringify(body) });
export const qs = (o: Record<string, unknown>) =>
  new URLSearchParams(Object.entries(o).filter(([, v]) => v !== "" && v != null).map(([k, v]) => [k, String(v)])).toString();
const save = async (r: Response, name: string) => {
  if (r.status === 202) { window.dispatchEvent(new CustomEvent("jobs:changed")); return "queued" as const; }   // big export: it appears in the Background tasks panel
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail ?? "Export failed");
  const a = document.createElement("a"); a.href = URL.createObjectURL(await r.blob()); a.download = name; a.click(); return "saved" as const;
};
export const download = async (u: string, name: string) => save(await authed(u), name);
export const downloadPost = async (u: string, body: unknown, name: string) => save(await authed(u, { method: "POST", body: JSON.stringify(body) }), name);
/** Polls a background task until it finishes; throws with the task's message if it failed. */
export const waitForJob = async (id: number, onProgress?: (j: any) => void) => {
  for (;;) {
    const j = await api(`/api/background-jobs/${id}`); onProgress?.(j);
    if (j.status === "done") return j; if (j.status === "failed") throw new Error(j.error ?? "The task failed");
    await new Promise(r => setTimeout(r, 1000));
  }
};
export const fmtDate = (s?: string | null) => (s ? s.slice(0, 10) : "–");
