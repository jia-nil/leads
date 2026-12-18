import { expect, test } from "@playwright/test";
import { ADMIN, api, mailCount, mailTo, makeUser, seedMock, signIn, signInOnce, tokenFor, totp } from "./helpers";

test("sign-in rejects a wrong password and accepts the right one", async ({ page }) => {
  await page.goto("/");
  await page.getByLabel("Email").fill(ADMIN.email);
  await page.getByLabel("Password").fill("not-the-password");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("alert")).toContainText("Incorrect email or password");
  await page.getByLabel("Password").fill(ADMIN.password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("heading", { name: "Overview" })).toBeVisible();
  await expect(page.getByText("Unique profiles")).toBeVisible();
});

test("discovery finds profiles and the table links to LinkedIn without leaving the app", async ({ page }) => {
  await signIn(page);
  await page.goto("/#/discover");
  await page.getByRole("button", { name: "Run discovery" }).click();
  await expect(page.getByText("Discovery started.")).toBeVisible();
  await expect(page.getByText(/Latest job #\d+/)).toBeVisible({ timeout: 15_000 });
  await expect(page.getByText("completed").first()).toBeVisible({ timeout: 15_000 });
  await page.goto("/#/profiles");
  const row = page.getByRole("row", { name: /Aarav Shah/ });
  await expect(row).toBeVisible();
  const link = row.getByRole("link", { name: "Open profile" });
  await expect(link).toHaveAttribute("href", /linkedin\.com\/in\/aarav-shah/);
  await expect(link).toHaveAttribute("target", "_blank");
  await expect(row).toContainText("University of Toronto");
  await expect(row).toContainText("Canada");
});

test("candidate drawer: score explanation, notes, tags, verification with a source", async ({ page }) => {
  await seedMock(page, await signIn(page));
  await page.goto("/#/profiles");
  await page.getByRole("row", { name: /Meera Iyer/ }).click();
  const drawer = page.getByRole("dialog", { name: "Candidate details" });
  await expect(drawer.getByRole("heading", { name: "Meera Iyer" })).toBeVisible();
  await expect(drawer.getByText("Why this score")).toBeVisible();
  await expect(drawer.getByText(/Explicit evidence|No explicit evidence/).first()).toBeVisible();
  await drawer.getByLabel("New note").fill("Strong analytics profile");
  await drawer.getByRole("button", { name: "Add note" }).click();
  await expect(drawer.getByText("Strong analytics profile")).toBeVisible();
  await drawer.getByLabel("Add tag").fill("Data Science");
  await drawer.getByLabel("Add tag").press("Enter");
  await expect(drawer.getByRole("button", { name: "Remove tag data science" })).toBeVisible();   // tags are normalised
  const answers = ["Her profile says she is an Indian national", "https://www.linkedin.com/in/meera-iyer-77"];
  page.on("dialog", d => d.accept(answers.shift() ?? ""));
  await drawer.getByRole("button", { name: "Confirm Indian background" }).click();
  await expect(drawer.getByText("Evidence on record", { exact: true })).toBeVisible();
  await expect(drawer.getByText(/nationality_status/)).toBeVisible();   // the verification record names the field
  await expect(drawer.getByRole("link", { name: "source" })).toHaveAttribute("href", /meera-iyer-77/);
});

test("importing a consented CSV creates candidates and requires a consent reference", async ({ page }) => {
  await signIn(page);
  await page.goto("/#/discover");
  const csv = "linkedin_url,name,country,university,degree,education_status,self_declared_indian\nhttps://www.linkedin.com/in/ui-import-1,UI Import One,Canada,McGill University,MBA,student,yes\n";
  await page.getByLabel("CSV file").setInputFiles({ name: "c.csv", mimeType: "text/csv", buffer: Buffer.from(csv) });
  await expect(page.getByText("1 rows ready.")).toBeVisible();
  await expect(page.getByRole("button", { name: "Import" })).toBeDisabled();
  await page.getByLabel("Consent reference").fill("web-form-2026-12");
  await page.getByRole("button", { name: "Import" }).click();
  await expect(page.getByRole("status")).toContainText("1 created");
  await page.goto("/#/profiles");
  await page.getByLabel("Search name or headline").fill("UI Import One");
  await expect(page.getByRole("row", { name: /UI Import One/ })).toContainText("McGill University");
});

test("vacancy, ranked matching, human review, shortlist and a real CSV download", async ({ page }) => {
  const token = await signIn(page);
  await api(page, token, "post", "/api/enrichment/import", { consent_reference: "ui-e2e", rows: [
    { linkedin_url: "https://www.linkedin.com/in/ui-match-a", name: "UI Match Strong", country: "Canada", degree: "MBA", headline: "Python and SQL analyst", education_status: "student", self_declared_indian: "yes" },
    { linkedin_url: "https://www.linkedin.com/in/ui-match-b", name: "UI Match Weak", country: "Canada", degree: "PhD", education_status: "student", self_declared_indian: "yes" }] });
  await page.goto("/#/jobs");
  await page.getByLabel("Job title").fill("UI Analyst");
  await page.getByLabel("Employer").fill("Acme");
  await page.getByLabel("Country").fill("Canada");
  await page.getByLabel("Required degrees (comma separated)").fill("MBA");
  await page.getByLabel("Required skills").fill("python, sql");
  await page.getByRole("button", { name: "Create vacancy" }).click();
  await expect(page.getByRole("row", { name: /UI Analyst/ })).toBeVisible();
  await page.getByRole("row", { name: /UI Analyst/ }).getByRole("link", { name: "Matches" }).click();
  await page.getByRole("button", { name: "Run matching" }).click();
  const rows = page.getByRole("row").filter({ hasText: /UI Match/ });
  await expect(rows).toHaveCount(2);
  await expect(rows.first()).toContainText("UI Match Strong");            // ranked first
  await expect(rows.first()).toContainText("python");                     // the reason is shown
  await expect(rows.last()).toContainText("not among the required degrees");
  page.once("dialog", d => d.accept("call this week"));
  await rows.first().getByRole("button", { name: "Approve" }).click();
  await expect(rows.first().getByText("approved")).toBeVisible();
  await page.getByLabel("Select UI Match Strong").check();
  await page.getByRole("button", { name: "Create job shortlist from selection" }).click();
  await expect(page.getByRole("status")).toContainText("1 added");
  await page.goto("/#/shortlists");
  await page.getByText("UI Analyst shortlist").click();
  await expect(page.getByRole("row", { name: /UI Match Strong/ })).toBeVisible();
  const [download] = await Promise.all([page.waitForEvent("download"), page.getByRole("button", { name: "Export CSV" }).click()]);
  const text = (await (await download.createReadStream())!.toArray()).join("");
  expect(text).toContain("UI Match Strong");
  expect(text.split("\n")[0]).toContain("name,url,university");
});

test("saved searches can be created, reopened and filter the table", async ({ page }) => {
  await seedMock(page, await signIn(page));
  await page.goto("/#/profiles");
  await page.getByLabel("Country", { exact: true }).selectOption("Canada");
  await expect(page.getByRole("row", { name: /Aarav Shah/ })).toBeVisible();
  await expect(page.getByRole("row", { name: /Meera Iyer/ })).toHaveCount(0);
  page.once("dialog", d => d.accept("Canada only"));
  await page.getByRole("button", { name: "Save this search" }).click();
  await page.getByRole("button", { name: "Clear filters" }).click();
  await expect(page.getByRole("row", { name: /Meera Iyer/ })).toBeVisible();
  await page.getByLabel("Saved searches").selectOption({ label: "Canada only" });
  await expect(page.getByRole("row", { name: /Meera Iyer/ })).toHaveCount(0);
});

test("dark mode toggles, persists across reloads, and keeps text readable", async ({ page }) => {
  await signIn(page);
  await page.goto("/#/overview");
  await page.getByRole("button", { name: "Dark mode" }).click();
  await expect(page.locator("html")).toHaveClass(/dark/);
  await page.reload();
  await expect(page.locator("html")).toHaveClass(/dark/);
  const [fg, bg] = await page.evaluate(() => [getComputedStyle(document.body).color, getComputedStyle(document.body).backgroundColor]);
  expect(fg).not.toBe(bg);
  await page.getByRole("button", { name: "Light mode" }).click();
  await expect(page.locator("html")).not.toHaveClass(/dark/);
});

test("viewers can read but the UI hides actions they cannot perform", async ({ page }) => {
  const admin = await tokenFor(page, ADMIN.email, ADMIN.password);
  await seedMock(page, admin);
  const viewer = await makeUser(page, admin, "ui-viewer@e2e.test", "viewer");
  await signIn(page, viewer);
  await page.goto("/#/profiles");
  await expect(page.getByRole("row", { name: /Aarav Shah/ })).toBeVisible();
  await expect(page.getByRole("button", { name: "CSV", exact: true })).toHaveCount(0);
  await page.goto("/#/jobs");
  await expect(page.getByRole("button", { name: "Create vacancy" })).toHaveCount(0);
  await page.goto("/#/matching");
  await expect(page.getByRole("button", { name: "Run matching" })).toHaveCount(0);
  await page.goto("/#/settings");
  await expect(page.getByRole("heading", { name: "Administration" })).toHaveCount(0);
});

test("admin console: users, providers and compliance are reachable and work", async ({ page }) => {
  await signIn(page);
  await page.goto("/#/settings");
  await expect(page.getByRole("heading", { name: "Administration" })).toBeVisible();
  await expect(page.getByText("Backups", { exact: true })).toBeVisible();
  await expect(page.getByText("Backups are not configured on this server.")).toBeVisible();   // the test server has no backup service
  await page.getByRole("tab", { name: "Users" }).click();
  await expect(page.getByLabel(`Role for ${ADMIN.email}`)).toHaveValue("admin");
  await page.getByRole("tab", { name: "Providers and retention" }).click();
  await expect(page.getByRole("cell", { name: /serpapi/ })).toBeVisible();
  await expect(page.getByText(/needs SERPAPI_API_KEY/)).toBeVisible();     // credentials come from the environment, not the UI
  await page.getByRole("tab", { name: "Audit log" }).click();
  await expect(page.getByRole("cell", { name: "login" }).first()).toBeVisible();
});

test("the layout never scrolls sideways on a phone", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 800 });
  await signIn(page);
  for (const route of ["overview", "discover", "profiles", "shortlists", "jobs", "analytics", "history", "settings"]) {
    await page.goto(`/#/${route}`);
    await expect(page.locator("main")).toBeVisible();
    await page.waitForLoadState("networkidle");
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    expect(overflow, `${route} overflows by ${overflow}px`).toBeLessThanOrEqual(1);
  }
});

test("email preference is saved and the test email really arrives", async ({ page }) => {
  await signIn(page);
  await page.goto("/#/settings");
  const box = page.getByLabel(/Email me when discovery runs/);
  await expect(box).toBeChecked();
  await box.uncheck();
  await page.reload();
  await expect(page.getByLabel(/Email me when discovery runs/)).not.toBeChecked();
  await page.getByLabel(/Email me when discovery runs/).check();
  await page.getByRole("button", { name: "Send a test email" }).click();
  await expect(page.getByRole("status").filter({ hasText: "Sent to" })).toContainText(ADMIN.email);
  expect(await mailTo(ADMIN.email)).toContain("If you can read this, email delivery works.");
});

test("two-factor: set up in the UI, then sign in with a code, a rejected wrong code, and a single-use recovery code", async ({ page }) => {
  const admin = await tokenFor(page, ADMIN.email, ADMIN.password);
  const user = await makeUser(page, admin, `mfa-ui-${Date.now()}@e2e.test`, "recruiter");
  await signInOnce(page, user);
  await page.goto("/#/settings");
  await page.getByRole("button", { name: "Set up two-factor authentication" }).click();
  await expect(page.getByAltText("QR code for your authenticator app")).toBeVisible();
  const secret = (await page.getByLabel("Setup key").textContent())!.trim();
  await page.getByLabel("6-digit code from your app").fill(totp(secret));
  await page.getByRole("button", { name: "Turn on" }).click();
  const items = page.getByRole("list", { name: "Recovery codes" }).getByRole("listitem");
  await expect(items).toHaveCount(10);                          // allTextContents() does not wait, so wait for the list first
  const codes = await items.allTextContents();
  await page.getByRole("button", { name: "I have saved them" }).click();
  await expect(page.getByText(/On\. 10 recovery codes left/)).toBeVisible();

  const signInWith = async (secretOrCode: string) => {
    await page.evaluate(() => localStorage.removeItem("token"));
    await page.goto("/"); await page.reload();
    await page.getByLabel("Email").fill(user.email); await page.getByLabel("Password").fill(user.password);
    await page.getByRole("button", { name: "Sign in" }).click();
    await expect(page.getByText(/6-digit code from your authenticator app/)).toBeVisible();
    await page.getByLabel("Authentication code or recovery code").fill(secretOrCode);
    await page.getByRole("button", { name: "Verify" }).click();
  };
  await signInWith("000000");
  await expect(page.getByRole("alert")).toContainText("Incorrect code");
  await page.getByLabel("Authentication code or recovery code").fill(totp(secret, 1));
  await page.getByRole("button", { name: "Verify" }).click();
  await expect(page.getByRole("heading", { name: "Overview" })).toBeVisible();

  await signInWith(codes[0]);
  await expect(page.getByRole("heading", { name: "Overview" })).toBeVisible();
  await signInWith(codes[0]);                                           // the same recovery code a second time
  await expect(page.getByRole("alert")).toContainText("Incorrect code");
});

test("forgot password: the emailed link works exactly once and the old password stops working", async ({ page }) => {
  const admin = await tokenFor(page, ADMIN.email, ADMIN.password);
  const user = await makeUser(page, admin, `reset-ui-${Date.now()}@e2e.test`, "viewer");
  await page.goto("/");
  await page.getByRole("button", { name: "Forgot password?" }).click();
  const before = mailCount();
  await page.getByLabel("Email").fill("nobody-here@e2e.test");
  await page.getByRole("button", { name: "Send reset link" }).click();
  await expect(page.getByRole("status")).toContainText("If that account exists");     // same answer for an unknown address
  await page.getByLabel("Email").fill(user.email);
  await page.getByRole("button", { name: "Send reset link" }).click();
  const mail = await mailTo(user.email, 10000, before);
  const link = mail.match(/http:\/\/127\.0\.0\.1:4173\/#\/reset\?token=[\w-]+/)![0];
  await page.goto(link);
  await page.getByLabel("New password (10+ characters)").fill("brand-new-password-9");
  await page.getByLabel("Confirm new password").fill("different-password-9");
  await page.getByRole("button", { name: "Set new password" }).click();
  await expect(page.getByRole("alert")).toContainText("do not match");
  await page.getByLabel("Confirm new password").fill("brand-new-password-9");
  await page.getByRole("button", { name: "Set new password" }).click();
  await expect(page.getByRole("status")).toContainText("Your password was changed");
  expect((await page.request.post("/api/auth/login", { data: { email: user.email, password: user.password } })).status()).toBe(401);
  expect((await page.request.post("/api/auth/login", { data: { email: user.email, password: "brand-new-password-9" } })).status()).toBe(200);
  await page.reload();                                                // open the same link again
  await page.getByLabel("New password (10+ characters)").fill("yet-another-password-9");
  await page.getByLabel("Confirm new password").fill("yet-another-password-9");
  await page.getByRole("button", { name: "Set new password" }).click();
  await expect(page.getByRole("alert")).toContainText("invalid or has expired");     // single use
});

test("when two-factor is required, an admin without it sees only the setup screen", async ({ page }) => {
  const admin = await tokenFor(page, ADMIN.email, ADMIN.password);
  const gateAdmin = `mfa-admin-${Date.now()}@e2e.test`; await makeUser(page, admin, gateAdmin, "admin");
  const me = await tokenFor(page, gateAdmin, "e2e-user-pass-1");
  const secret = (await api(page, me, "post", "/api/me/mfa/setup")).secret;
  const enabled = await api(page, me, "post", "/api/me/mfa/enable", { code: totp(secret) });
  try {
    await api(page, enabled.token, "put", "/api/admin/security", { require_mfa_admins: true });
    await signIn(page);                                                     // the default admin has no two-factor
    await page.goto("/#/overview");
    await expect(page.getByRole("heading", { name: "Set up two-factor authentication" })).toBeVisible();
    await expect(page.getByRole("navigation", { name: "Main" })).toHaveCount(0);
    await page.getByRole("button", { name: "Set up two-factor authentication" }).click();
    await expect(page.getByAltText("QR code for your authenticator app")).toBeVisible();
  } finally {
    await api(page, enabled.token, "put", "/api/admin/security", { require_mfa_admins: false });
  }
});

test("large exports run as background tasks and are collected from the Background tasks panel", async ({ page }) => {
  const token = await signIn(page);
  const rows = [1, 2, 3, 4].map(n => ({ linkedin_url: `https://www.linkedin.com/in/tray-seed-${n}`, name: `Tray Seed ${n}`, country: "Canada", education_status: "student" }));
  await api(page, token, "post", "/api/enrichment/import", { consent_reference: "tray-test", rows });   // this test makes its own data
  await page.goto("/#/profiles");
  await page.getByLabel("Search name or headline").fill("Tray Seed");
  await expect(page.getByRole("row", { name: /Tray Seed/ })).toHaveCount(4, { timeout: 15_000 });
  await page.getByRole("button", { name: "CSV", exact: true }).click();          // 4 rows is more than BACKGROUND_THRESHOLD (3) in the test server
  const tray = page.getByRole("region", { name: "Background tasks" });
  await expect(tray).toContainText("Preparing export");
  const download = tray.getByRole("button", { name: "Download" }).first();
  await expect(download).toBeVisible({ timeout: 20_000 });
  const [file] = await Promise.all([page.waitForEvent("download"), download.click()]);
  const text = (await (await file.createReadStream())!.toArray()).join("");
  expect(text.split("\n")[0]).toContain("name,url,university");
  expect(text).toContain("Tray Seed 1"); expect(text.trim().split("\n")).toHaveLength(5);
  await tray.getByRole("button", { name: "Dismiss" }).first().click();
});

test("enrich a candidate from the data vendor: fields fill in with their source, and Indian background is untouched", async ({ page }) => {
  const token = await signIn(page);
  const slug = `enrich-ui-${Date.now()}`;
  await api(page, token, "post", "/api/enrichment/import", { consent_reference: "vendor-ui", rows: [{ linkedin_url: `https://www.linkedin.com/in/${slug}`, name: `Enrich UI ${slug}`, education_status: "student" }] });
  await page.goto("/#/profiles");
  await page.getByLabel("Search name or headline").fill(slug);
  await page.getByRole("row", { name: new RegExp(slug) }).click();
  const drawer = page.getByRole("dialog", { name: "Candidate details" });
  const dialogs: string[] = [];
  page.on("dialog", d => { dialogs.push(`${d.type()}: ${d.message()}`); d.accept(d.type() === "prompt" ? "Applied through our website (form 7)" : undefined); });
  await drawer.getByRole("button", { name: "Enrich from data vendor" }).click();
  await expect(drawer.getByText("Data Analyst", { exact: true })).toBeVisible();
  await expect(drawer.getByText("python, sql, tableau")).toBeVisible();
  await expect(drawer.getByText("University of Toronto", { exact: true })).toBeVisible();
  await expect(drawer.getByText("Not established")).toBeVisible();                       // the vendor cannot establish Indian background
  await expect(drawer.getByText(/Lawful basis: Applied through our website/)).toBeVisible();   // and the basis is recorded with the source
  expect(dialogs.some(d => d.startsWith("alert: Enriched: "))).toBeTruthy();
  await drawer.getByRole("button", { name: "Enrich from data vendor" }).click();         // again: no second charge
  await expect.poll(() => dialogs.filter(d => d.includes("Already enriched in the last 30 days")).length).toBe(1);
});

test("administrators can see the enrichment connection and set its budget", async ({ page }) => {
  await signIn(page);
  await page.goto("/#/settings");
  const open = async () => { await page.getByRole("tab", { name: "Providers and retention" }).click(); return page.locator("section", { hasText: "Data enrichment (People Data Labs)" }); };
  let card = await open();
  await expect(card.getByText(/Connected: the API key is set in the server environment/)).toBeVisible();
  await card.getByLabel("Enrichment monthly limit").fill("250");
  await card.getByRole("button", { name: "Save" }).click();
  await page.reload(); card = await open();
  await expect(card.getByLabel("Enrichment monthly limit")).toHaveValue("250");
  await card.getByLabel("Enrichment monthly limit").fill("0");
  await card.getByRole("button", { name: "Save" }).click();
  await page.reload(); card = await open();
  await expect(card.getByLabel("Enrichment monthly limit")).toHaveValue("0");
});
