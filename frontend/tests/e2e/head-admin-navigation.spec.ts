import { expect, test } from "@playwright/test";
import { readFile } from "node:fs/promises";
import { headAdminPages } from "../../src/lib/head-admin-navigation";

const frontend = "http://127.0.0.1:5173";
const backend = "http://127.0.0.1:8000";

test.beforeAll(async ({ request }) => {
  expect((await request.get(backend + "/health", { timeout: 4000 })).ok()).toBe(true);
  expect((await request.get(frontend + "/login", { timeout: 4000 })).ok()).toBe(true);
});

test("Head Admin sidebar links open authorized business records and survive refresh", async ({ page }) => {
  test.setTimeout(180_000);
  await page.goto(frontend + "/login", { timeout: 5000 });
  const password = process.env.HEAD_ADMIN_SMOKE_PASSWORD;
  expect(password, "Set HEAD_ADMIN_SMOKE_PASSWORD to the local Head Admin password").toBeTruthy();
  await page.getByPlaceholder("Enter username").fill(process.env.HEAD_ADMIN_SMOKE_USERNAME || "head");
  await page.getByPlaceholder("Enter password").fill(password!);
  await page.getByRole("button", { name: "Sign In", exact: true }).click();
  await expect(page).toHaveURL(frontend + "/head-admin");

  for (const { tab, label } of headAdminPages) {
    await test.step(label, async () => {
      const url = frontend + "/head-admin" + (tab === "dashboard" ? "" : `?tab=${tab}`);
      const path = tab === "dashboard" ? "/admin/overview"
        : tab === "users" ? "/admin/users"
        : "/reports/records";
      const data = () => page.waitForResponse((response) =>
        response.url().startsWith(backend) && new URL(response.url()).pathname.endsWith(path),
        { timeout: 12_000 },
      );
      if (tab === "dashboard") await page.getByRole("link", { name: "User Management", exact: true }).click();
      const clicked = data();
      await page.getByRole("link", { name: label, exact: true }).click();
      const response = await clicked;
      expect(response.ok()).toBe(true);
      await expect(page).toHaveURL(url);
      const title = tab === "dashboard" ? "Head Admin Dashboard" : label;
      await expect(page.getByRole("heading", { name: title, exact: true })).toBeVisible();
      if (tab === "users") {
        await expect(page.getByRole("button", { name: "Assembly Units", exact: true })).toHaveCount(0);
        await page.getByRole("button", { name: /^(Create|Manage) Supplier Admin$/ }).click();
        const supplierDialog = page.getByRole("dialog");
        await expect(supplierDialog.getByLabel("Supplier organization")).toHaveCount(0);
        await expect(supplierDialog.getByRole("heading", { name: /^(Create|Manage) Supplier Admin$/ })).toBeVisible();
        await supplierDialog.getByRole("button", { name: "Close", exact: true }).click();
        await page.getByRole("button", { name: "Create user", exact: true }).click();
        const role = page.getByRole("dialog").getByRole("combobox", { name: "Role", exact: true });
        await expect(role.locator("option")).toHaveText([
          "Warehouse Manager", "Gate Security", "GRN / Receiving", "Site Manager",
        ]);
        await role.selectOption("SITE_MANAGER");
        await page.keyboard.press("Escape");
      }

      const payload = await response.json();
      if (tab !== "dashboard") {
        const rows = Array.isArray(payload) ? payload : payload.rows;
        expect(Array.isArray(rows)).toBe(true);
        if (!rows.length) {
          const message = tab === "users" ? /No users found/ : /No records match these filters/;
          await expect(page.getByText(message)).toBeVisible();
        } else {
          const reference = tab === "users" ? rows[0].username : rows[0][payload.definition.reference];
          await expect(page.getByText(String(reference), { exact: true }).first()).toBeVisible();
        }
      }
      await expect(page.getByRole("button", { name: /^(Add supplier|Create assembly unit|Post GRN|Allocate dock|Submit inspection|Create dispatch)$/i })).toHaveCount(0);
      await expect(page.getByText(/API activity|Failed requests|Request ID|HTTP status/i)).toHaveCount(0);

      const refreshed = data();
      await page.reload();
      expect((await refreshed).ok()).toBe(true);
      await expect(page).toHaveURL(url);
      await expect(page.getByRole("heading", { name: title, exact: true })).toBeVisible();

      const loadedDirectly = data();
      await page.goto(url);
      expect((await loadedDirectly).ok()).toBe(true);
      await expect(page).toHaveURL(url);
      await expect(page.getByRole("heading", { name: title, exact: true })).toBeVisible();
      if (tab === "reports") {
        const module = page.getByRole("combobox", { name: "Report module", exact: true });
        const modules = [
          "General Report — All Modules", "Supplier & ASN", "Gate Entry / Exit", "Dock Allocation",
          "GRN & Receiving", "Damage Claims", "Warehouse & Inventory", "Material Requisition & Picking",
          "Projects & Assembly", "Quality Management", "Finished Goods & Dispatch",
        ];
        await expect(module.locator("option")).toHaveText(modules);
        await expect(module).toHaveValue("");
        await expect(page.getByRole("heading", { name: "Module performance" })).toBeVisible();
        await expect(page.getByRole("tab", { name: /ASN journey/i })).toHaveCount(0);
        for (const title of modules.slice(1)) {
          await module.selectOption({ label: title });
          await expect(page.getByRole("heading", { name: title, exact: true })).toBeVisible();
          await expect(page.getByRole("combobox", { name: "Report workflow" })).not.toHaveValue("");
        }
        const start = page.getByLabel("Report start date");
        const end = page.getByLabel("Report end date");
        await start.fill("2000-01-01");
        await end.fill("2000-01-02");
        await expect(page.getByText("No records match these filters.")).toBeVisible();
        for (const title of modules) {
          await module.selectOption({ label: title });
          const download = page.waitForEvent("download");
          await page.getByRole("button", { name: "Export summary CSV" }).click();
          const csv = await download;
          expect(csv.suggestedFilename()).toBe(`${(await module.inputValue()) || "general-report"}-summary.csv`);
          const contents = await readFile(await csv.path(), "utf8");
          expect(contents).toContain('"2000-01-01","2000-01-02","0"');
          expect(contents).toContain(`"${title === modules[0] ? modules[1] : title}"`);
        }
      }
    });
  }
});
