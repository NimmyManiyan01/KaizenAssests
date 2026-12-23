import { expect, test } from "@playwright/test";

const origin = "http://127.0.0.1:5173";
const registers = {
  observations: ["Plant Observations", "Observation title", "Assigned"],
  equipment: ["Equipment Master", "Equipment name", "Active"],
  inspections: ["Third-Party Inspections", "Inspection type", "Expiring Soon"],
  incidents: ["Incidents & Accidents", "Incident title", "Under Investigation"],
  "near-misses": ["Near Miss Reporting", "Near miss title", "Pending Verification"],
} as const;

test.use({
  launchOptions: process.env.HSE_BROWSER_EXECUTABLE ? { executablePath: process.env.HSE_BROWSER_EXECUTABLE } : {},
  trace: "off", video: "off", screenshot: "off",
});

test("Phase 2 register controls and assignee screen on the local application", async ({ page }) => {
  await page.addInitScript(() => {
    const token = "safety-engineer-db-hse-ui-fixture";
    sessionStorage.setItem("auth_token", token);
    sessionStorage.setItem("user_info", JSON.stringify({ token, username: "fixture", roles: ["SAFETY_ENGINEER"] }));
  });
  await page.route("**/api/v1/hse/**", async route => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith("/assigned-actions")) {
      return route.fulfill({ json: [{ id: "fixture", number: "OBS-FIXTURE", module: "observations", status: "Assigned" }] });
    }
    if (path.endsWith("/registers")) {
      const modules = Object.fromEntries(Object.entries(registers).map(([module, [label, title, status]]) => [module, {
        label, title_label: title, location_label: module === "inspections" ? "" : "Location",
        date_label: "Record date", statuses: [status], fields: [], files: ["documents"],
      }]));
      return route.fulfill({ json: { modules, can_write: true } });
    }
    const module = path.split("/").at(-1) as keyof typeof registers;
    if (module in registers) return route.fulfill({ json: {
      items: [], total: 0, kpis: { [registers[module][2]]: 0 }, attention: [],
    } });
    return route.fulfill({ status: 404, json: { detail: "Unexpected fixture request" } });
  });
  for (const [module, [label, title]] of Object.entries(registers)) {
    await page.goto(`${origin}/hse?tab=${module}`, { waitUntil: "domcontentloaded" });
    await expect(page.getByRole("heading", { name: label, exact: true })).toBeVisible();
    await expect(page.getByText("No matching HSE records.")).toBeVisible();
    await expect(page.getByLabel("Location", { exact: true })).toBeVisible();
    await page.getByRole("button", { name: module === "equipment" ? "Add Equipment" : "Create Record" }).click();
    const dialog = page.getByRole("dialog");
    await expect(dialog.getByLabel(new RegExp(title))).toBeVisible();
    if (module === "inspections") await expect(dialog.getByLabel(/Equipment/)).toBeVisible();
    await dialog.getByRole("button", { name: "Cancel" }).click();
  }
  await page.goto(origin + "/hse?tab=assigned", { waitUntil: "domcontentloaded" });
  await page.getByRole("button", { name: "Submit evidence" }).click();
  await expect(page.getByLabel("Action taken")).toBeVisible();
  await expect(page.getByRole("button", { name: "Send for verification" })).toBeVisible();
});

test("all 12 HSE workspace pages load through their existing routes", async ({ page }) => {
  await page.addInitScript(() => {
    const token = "safety-engineer-db-hse-page-smoke";
    sessionStorage.setItem("auth_token", token);
    sessionStorage.setItem("user_info", JSON.stringify({ token, username: "fixture", roles: ["SAFETY_ENGINEER"] }));
  });
  const modules = {
    observations: ["Plant Observations", "Assigned"],
    equipment: ["Equipment Master", "Active"],
    inspections: ["Third-Party Inspections", "Valid"],
    incidents: ["Incidents & Accidents", "Reported"],
    "near-misses": ["Near Miss Reporting", "Reported"],
    training: ["HSE Training", "Planned"],
    toolbox: ["Toolbox Talks", "Completed"],
    hours: ["Safe Working Man-hours", "Recorded"],
    sops: ["SOP Management", "Draft"],
  } as const;
  const templates = ["COLD_WORK", "WORK_AT_HEIGHT", "HOT_WORK", "LIFTING", "LOTO", "ENERGIZED_ELECTRICAL"]
    .map(code => ({ code, name: code, checks: [], version: 1, field_schema: { fields: [] }, demo_only: true }));
  const report = { items: [], recent: [], total: 0, metrics: {}, trend: [], attention: [],
    snapshot: { metrics: {}, attention: [] }, inspection_reminders: [], incident_free_from: null, inspection_reminder_days: 30 };
  await page.route("**/api/v1/hse/**", route => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith("/registers")) {
      const definitions = Object.fromEntries(Object.entries(modules).map(([module, [label, status]]) => [module, {
        label, title_label: "Fixture title", location_label: "Location", date_label: "Date",
        statuses: [status], fields: [], files: [],
      }]));
      return route.fulfill({ json: { modules: definitions, can_write: true } });
    }
    if (path.endsWith("/templates")) return route.fulfill({ json: templates });
    if (path.endsWith("/reports")) return route.fulfill({ json: report });
    if (path.endsWith("/assigned-actions")) return route.fulfill({ json: [] });
    const module = path.split("/").at(-1) as keyof typeof modules;
    if (module in modules) return route.fulfill({ json: { items: [], total: 0, kpis: {}, attention: [] } });
    return route.fulfill({ status: 404, json: { detail: "Unexpected HSE fixture request" } });
  });

  const pages: [string, string][] = [
    ["/hse", "HSE Dashboard"],
    ...Object.entries(modules).map(([module, [label]]) => [`/hse?tab=${module}`, label] as [string, string]),
    ["/hse?tab=reports", "HSE Reports & Analytics"],
  ];
  for (const [url, heading] of pages) {
    await page.goto(origin + url, { waitUntil: "domcontentloaded" });
    await expect(page.getByRole("heading", { name: heading, exact: true })).toBeVisible();
  }
  expect(pages).toHaveLength(11);
  // Work permits belong to the site now: the Safety Engineer is sent back to the HSE dashboard.
  for (const url of ["/hse?tab=permits", "/work-permits"]) {
    await page.goto(origin + url, { waitUntil: "domcontentloaded" });
    await expect(page.getByRole("heading", { name: "HSE Dashboard", exact: true })).toBeVisible();
  }
});

test("assigned staff can open their corrective actions but not the HSE registers", async ({ page }) => {
  await page.addInitScript(() => {
    const token = "staff-db-token-hse-ui-fixture";
    sessionStorage.setItem("auth_token", token);
    sessionStorage.setItem("user_info", JSON.stringify({ token, username: "fixture", roles: ["WAREHOUSE_OPERATOR"] }));
  });
  await page.route("**/api/**", route => route.fulfill({ json: [] }));
  await page.route("**/api/v1/hse/assigned-actions", route => route.fulfill({
    json: [{ id: "fixture", number: "OBS-FIXTURE", module: "observations", status: "Assigned" }],
  }));
  await page.goto(`${origin}/hse?tab=assigned`, { waitUntil: "domcontentloaded" });
  await page.getByRole("button", { name: "Submit evidence" }).click();
  await expect(page.getByLabel("Action taken")).toBeVisible();
  await expect(page).toHaveURL(`${origin}/hse?tab=assigned`);
  await page.goto(`${origin}/hse?tab=incidents`, { waitUntil: "domcontentloaded" });
  await expect(page).not.toHaveURL(/\/hse/);
});
