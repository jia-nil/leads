import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";
import { ADMIN, api, seedMock, signIn, tokenFor } from "./helpers";

const TAGS = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"];
type Spot = { name: string; go: (p: Page) => Promise<void> };

const coverage = { rulesPassed: 0, screens: 0, needsReview: new Set<string>() };
async function violations(page: Page) {
  const r = await new AxeBuilder({ page }).withTags(TAGS).analyze();
  coverage.screens++; coverage.rulesPassed += r.passes.length; r.incomplete.forEach(i => coverage.needsReview.add(i.id));   // incomplete = axe could not decide
  return r.violations.map(v => ({ id: v.id, impact: v.impact, help: v.help, nodes: v.nodes.map(n => n.target.join(" ")).slice(0, 4), count: v.nodes.length }));
}

/** Seeds a realistic, populated workspace so every screen has tables, badges, charts and a profile to open. */
async function seed(page: Page) {
  const token = await signIn(page); await seedMock(page, token);
  const rows = ["a", "b", "c"].map((n, i) => ({ linkedin_url: `https://www.linkedin.com/in/a11y-${n}`, name: `Access ${n.toUpperCase()}`, country: "Canada", degree: ["MBA", "Master's", "PhD"][i], university: "McGill University", headline: "Python and SQL analyst", education_status: "student", self_declared_indian: "yes", current_job_title: "Analyst" }));
  await api(page, token, "post", "/api/enrichment/import", { consent_reference: "a11y", rows });
  const v = await api(page, token, "post", "/api/vacancies", { title: "A11y Analyst", employer: "Acme", country: "Canada", required_degrees: ["MBA"], required_skills: ["python"] });
  await api(page, token, "post", `/api/vacancies/${v.id}/match?background=false`);
  const l = await api(page, token, "post", "/api/lists", { name: `A11y list ${Date.now()}` });
  const p = (await api(page, token, "get", "/api/profiles?q=Access A")).items[0]; await api(page, token, "post", `/api/lists/${l.id}/members`, { profile_ids: [p.id] });
  await api(page, token, "post", "/api/saved-searches", { name: `A11y search ${Date.now()}`, filters: { country: "Canada" } });
  await api(page, token, "post", "/api/schedules", { name: `A11y schedule ${Date.now()}`, countries: ["Canada"], degrees: ["MS"], frequency: "weekly", max_queries: 2, start_at: "2999-01-01T00:00:00Z" });
  return { token, vacancy: v.id };
}

const spots = (vacancy: number): Spot[] => [
  { name: "overview", go: p => p.goto("/#/overview") }, { name: "discover", go: p => p.goto("/#/discover") },
  { name: "profiles", go: p => p.goto("/#/profiles") },
  { name: "profile drawer", go: async p => { await p.goto("/#/profiles"); await p.getByRole("row", { name: /Access A/ }).click(); await p.getByRole("dialog").waitFor(); } },
  { name: "shortlists", go: async p => { await p.goto("/#/shortlists"); await p.getByText(/A11y list/).first().click(); await p.getByRole("row", { name: /Access A/ }).waitFor(); } },
  { name: "jobs", go: p => p.goto("/#/jobs") }, { name: "matching", go: async p => { await p.goto(`/#/matching/${vacancy}`); await p.getByRole("row", { name: /Access A/ }).waitFor(); } },
  { name: "saved searches", go: async p => { await p.goto("/#/saved"); await p.getByText(/A11y schedule/).first().waitFor(); } },
  { name: "crawl history", go: p => p.goto("/#/history") }, { name: "analytics", go: async p => { await p.goto("/#/analytics"); await p.waitForLoadState("networkidle"); } },
  { name: "settings", go: p => p.goto("/#/settings") },
  ...["Overview", "Users", "Audit log", "Providers and retention", "Compliance"].map(tab => ({ name: `admin: ${tab}`, go: async (p: Page) => { await p.goto("/#/settings"); await p.getByRole("tab", { name: tab }).click(); await p.waitForLoadState("networkidle"); } })),
];

for (const theme of ["light", "dark"]) {
  test(`no accessibility violations on any screen (${theme} theme)`, async ({ page }) => {
    test.setTimeout(180_000);
    const { vacancy } = await seed(page);
    await page.addInitScript(t => localStorage.setItem("theme", t), theme);
    const found: Record<string, unknown> = {};
    for (const s of spots(vacancy)) { await s.go(page); await page.waitForLoadState("networkidle"); const v = await violations(page); if (v.length) found[s.name] = v; }
    console.log(`A11Y ${theme}: ` + JSON.stringify(found) + ` | screens=${coverage.screens} rulesPassed=${coverage.rulesPassed} needsReview=${[...coverage.needsReview].join(",")}`);
    expect(found).toEqual({});
  });
}

test("no accessibility violations on the public screens (sign in, forgot password, reset)", async ({ page }) => {
  const found: Record<string, unknown> = {};
  await page.goto("/"); let v = await violations(page); if (v.length) found["sign in"] = v;
  await page.getByRole("button", { name: "Forgot password?" }).click(); v = await violations(page); if (v.length) found["forgot"] = v;
  await page.goto("/#/reset?token=abc"); await page.getByRole("heading", { name: "Choose a new password" }).waitFor(); v = await violations(page); if (v.length) found["reset"] = v;
  console.log("A11Y public: " + JSON.stringify(found)); expect(found).toEqual({});
});

test("the scanner itself works: it reports a missing alt text, an unlabelled field, and low contrast", async ({ page }) => {
  await page.setContent('<html lang="en"><head><title>t</title></head><body><main><h1>x</h1><img src="data:image/gif;base64,R0lGODlhAQABAAAAACw="><input type="text"><p style="color:#bbb;background:#fff">faint text</p></main></body></html>');
  const ids = (await violations(page)).map(v => v.id);
  expect(ids).toEqual(expect.arrayContaining(["image-alt", "label", "color-contrast"]));
});
