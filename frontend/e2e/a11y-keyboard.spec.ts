import { expect, test, type Page } from "@playwright/test";
import { api, seedMock, signIn } from "./helpers";

const lum = (hex: string) => { const [r, g, b] = [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16) / 255).map(c => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4)); return 0.2126 * r + 0.7152 * g + 0.0722 * b; };
const ratio = (a: string, b: string) => { const [x, y] = [lum(a), lum(b)].sort((p, q) => q - p); return (x + 0.05) / (y + 0.05); };

test("colours meet WCAG contrast in both themes: text 4.5:1, charts and focus ring 3:1", async ({ page }) => {
  await signIn(page);
  for (const theme of ["light", "dark"]) {
    await page.addInitScript(t => localStorage.setItem("theme", t), theme);
    await page.goto("/#/overview"); await page.reload();
    const c = await page.evaluate(() => { const s = getComputedStyle(document.documentElement); return Object.fromEntries(["--ink", "--paper", "--surface", "--mute", "--accent", "--focus"].map(k => [k, s.getPropertyValue(k).trim()])); });
    const FERN = "#2F7D5B";
    expect(ratio(c["--ink"], c["--paper"]), `${theme} body text`).toBeGreaterThanOrEqual(4.5);
    expect(ratio(c["--mute"], c["--surface"]), `${theme} muted text on cards`).toBeGreaterThanOrEqual(4.5);
    expect(ratio(c["--mute"], c["--paper"]), `${theme} muted text on page`).toBeGreaterThanOrEqual(4.5);
    expect(ratio(c["--accent"], c["--surface"]), `${theme} amber chart marks on cards`).toBeGreaterThanOrEqual(3);
    expect(ratio(FERN, c["--surface"]), `${theme} green chart marks on cards`).toBeGreaterThanOrEqual(3);
    expect(ratio(c["--focus"], c["--paper"]), `${theme} focus ring on page`).toBeGreaterThanOrEqual(3);
    expect(ratio(c["--focus"], c["--surface"]), `${theme} focus ring on cards`).toBeGreaterThanOrEqual(3);
  }
});

test("keyboard: skip link, page title and focus follow navigation, and the focus ring is visible", async ({ page }) => {
  await signIn(page); await page.goto("/#/overview");
  await expect(page).toHaveTitle("Overview · Global Student Finder");
  await page.keyboard.press("Tab");
  const skip = page.getByRole("link", { name: "Skip to main content" }); await expect(skip).toBeFocused(); await expect(skip).toBeInViewport();
  await page.keyboard.press("Enter");
  expect(await page.evaluate(() => document.activeElement?.id)).toBe("main-content");
  await page.getByRole("link", { name: "Jobs" }).click();
  await expect(page).toHaveTitle("Jobs · Global Student Finder");
  expect(await page.evaluate(() => document.activeElement?.id)).toBe("main-content");              // a screen reader reads the new page
  await page.getByRole("link", { name: "Overview" }).focus(); await page.keyboard.press("Tab");
  const ring = await page.evaluate(() => { const s = getComputedStyle(document.activeElement!); return { w: parseFloat(s.outlineWidth), style: s.outlineStyle }; });
  expect(ring.style).toBe("solid"); expect(ring.w).toBeGreaterThanOrEqual(2);
});

async function nameButton(page: Page, name: RegExp) { return page.getByRole("button", { name }); }

test("keyboard: open a candidate with Enter; focus stays inside, Escape closes and returns focus; the page behind is inert", async ({ page }) => {
  await seedMock(page, await signIn(page)); await page.goto("/#/profiles");
  const opener = await nameButton(page, /^Meera Iyer$/); await expect(opener).toBeVisible();
  await opener.focus(); await page.keyboard.press("Enter");
  const dialog = page.getByRole("dialog", { name: "Candidate details" }); await expect(dialog).toBeVisible();
  await expect(dialog).toHaveAttribute("aria-modal", "true");
  await expect(dialog.getByRole("button", { name: "Close" })).toBeFocused();
  expect(await page.locator("main").getAttribute("inert")).not.toBeNull();
  expect(await page.locator("nav[aria-label='Main']").getAttribute("inert")).not.toBeNull();
  for (let i = 0; i < 60; i++) { await page.keyboard.press("Tab"); expect(await page.evaluate(() => !!document.activeElement?.closest("[role=dialog]")), `Tab ${i} left the dialog`).toBe(true); }
  for (let i = 0; i < 5; i++) { await page.keyboard.press("Shift+Tab"); expect(await page.evaluate(() => !!document.activeElement?.closest("[role=dialog]"))).toBe(true); }
  await page.keyboard.press("Escape");
  await expect(dialog).toHaveCount(0);
  await expect(opener).toBeFocused();
  expect(await page.locator("main").getAttribute("inert")).toBeNull();
});

test("charts have a text alternative and colour-coded scores also say it in words", async ({ page }) => {
  await seedMock(page, await signIn(page));
  await page.goto("/#/overview");
  const chart = page.getByRole("img", { name: /^Candidate pipeline: discovered \d+/ }); await expect(chart).toBeVisible();
  await expect(page.getByRole("img", { name: /^Top countries of study:/ })).toBeVisible();
  await page.goto("/#/profiles");
  await expect(page.getByRole("row", { name: /Aarav Shah/ }).getByText(/\((High|Medium|Low) relevance|\(Needs verification\)/)).toBeAttached();
});

test("the layout reflows at 320px (the WCAG reflow width) with no sideways scrolling", async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 700 });
  const token = await signIn(page); await seedMock(page, token);
  await api(page, token, "get", "/api/profiles?q=a very long search phrase&country=United Kingdom&university=Technical University of Munich&degree=Master's&track=true");   // a long "Recent searches" entry
  for (let i = 0; i < 6; i++) {          // long names and a long history, as a real workspace accumulates
    await api(page, token, "post", "/api/saved-searches", { name: `A very long saved search name for stress number ${i} in Canada and the United Kingdom`, filters: { country: "Canada" } });
    await api(page, token, "get", `/api/profiles?q=a very long search phrase ${i}&country=United Kingdom&university=Technical University of Munich&degree=Master's&track=true`);
  }
  const bad: Record<string, unknown> = {};
  for (const route of ["overview", "discover", "profiles", "shortlists", "jobs", "matching", "saved", "history", "analytics", "settings"]) {
    await page.goto(`/#/${route}`); await page.waitForLoadState("networkidle");
    const r = await page.evaluate(() => {
      const w = document.documentElement.clientWidth, over = document.documentElement.scrollWidth - w;
      const els = over > 1 ? Array.from(document.querySelectorAll("main *")).filter(e => !e.closest(".overflow-x-auto") && e.getBoundingClientRect().right > w + 0.5).slice(0, 4).map(e => `${e.tagName.toLowerCase()}.${String(e.className).slice(0, 50)} right=${Math.round(e.getBoundingClientRect().right)}`) : [];
      return { over, els };
    });
    if (r.over > 1) bad[route] = r;
  }
  expect(bad, "pages that scroll sideways at 320px").toEqual({});
});
