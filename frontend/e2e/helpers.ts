import { expect, type Page } from "@playwright/test";
import { createHmac } from "crypto";
import { existsSync, readdirSync, readFileSync } from "fs";
import { join } from "path";

export const ADMIN = { email: "admin@e2e.test", password: "e2e-admin-pass-1" };

export async function tokenFor(page: Page, email: string, password: string) {
  const r = await page.request.post("/api/auth/login", { data: { email, password } });
  expect(r.ok()).toBeTruthy();
  return (await r.json()).token as string;
}
/** Signs in by API and hands the token to the app, so tests don't repeat the login screen. */
export async function signIn(page: Page, who = ADMIN) {
  const token = await tokenFor(page, who.email, who.password);
  await page.addInitScript(t => localStorage.setItem("token", t), token);
  return token;
}
export async function api(page: Page, token: string, method: "get" | "post" | "put" | "patch", url: string, data?: unknown) {
  const r = await page.request[method](url, { headers: { Authorization: `Bearer ${token}` }, data });
  expect(r.ok(), `${method} ${url} -> ${r.status()}`).toBeTruthy();
  return r.json();
}
export async function makeUser(page: Page, adminToken: string, email: string, role: string, password = "e2e-user-pass-1") {
  await page.request.post("/api/users", { headers: { Authorization: `Bearer ${adminToken}` }, data: { email, password, role } });
  return { email, password };
}

/** RFC 6238 one-time code, so tests can act as an authenticator app. offsetSteps=1 gives the next 30-second code. */
export function totp(secret: string, offsetSteps = 0) {
  const alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"; let bits = "";
  for (const ch of secret.replace(/=+$/, "").toUpperCase()) bits += alphabet.indexOf(ch).toString(2).padStart(5, "0");
  const key = Buffer.from(bits.match(/.{8}/g)!.map(b => parseInt(b, 2)));
  const buf = Buffer.alloc(8); buf.writeBigUInt64BE(BigInt(Math.floor(Date.now() / 30000) + offsetSteps));
  const h = createHmac("sha1", key).update(buf).digest(); const o = h[h.length - 1] & 0xf;
  return String((((h[o] & 0x7f) << 24) | (h[o + 1] << 16) | (h[o + 2] << 8) | h[o + 3]) % 1_000_000).padStart(6, "0");
}
/** Waits for an email to `to` in the local SMTP sink and returns its text. */
export async function mailTo(to: string, timeoutMs = 10000, afterCount = 0) {
  const dir = join(process.cwd(), "e2e", ".mail"); const end = Date.now() + timeoutMs;
  while (Date.now() < end) {
    const files = existsSync(dir) ? readdirSync(dir).sort() : [];
    const hit = files.slice(afterCount).map(f => readFileSync(join(dir, f), "utf-8")).filter(t => t.includes(`To: ${to}`)).pop();
    if (hit) return hit.replace(/=\r?\n/g, "").replace(/=([0-9A-F]{2})/g, (_, h) => String.fromCharCode(parseInt(h, 16)));   // decode quoted-printable like a mail client
    await new Promise(r => setTimeout(r, 250));
  }
  throw new Error(`no email to ${to} within ${timeoutMs}ms`);
}
export const mailCount = () => { const dir = join(process.cwd(), "e2e", ".mail"); return existsSync(dir) ? readdirSync(dir).length : 0; };

/** Signs in once (no init script), so the test can sign out and back in through the real UI. */
export async function signInOnce(page: Page, who = ADMIN) {
  const token = await tokenFor(page, who.email, who.password);
  await page.goto("/"); await page.evaluate(t => localStorage.setItem("token", t), token); await page.reload();
}

/** Makes sure the sample profiles from the mock search provider exist, so a test never depends on another test having run first. */
export async function seedMock(page: Page, token: string) {
  await api(page, token, "post", "/api/crawl", { max_queries: 2 });
  await expect.poll(async () => (await api(page, token, "get", "/api/profiles?q=Meera Iyer")).total, { timeout: 15_000 }).toBeGreaterThan(0);
}
