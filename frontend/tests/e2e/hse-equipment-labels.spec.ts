import { expect, test } from "@playwright/test";

const origin = "http://127.0.0.1:5173";
const statuses = [["Valid", 200, "Valid"], ["Expiring Soon", 12, "Expiring in 12 days"], ["Expired", -3, "Expired"], ["Failed", null, "Failed"],
  ["Inspection Pending", 300, "Inspection Pending"], ["Not inspected", null, "Not inspected"], ["Expiring Soon", 12, "Expiring in 12 days"]] as const;
const rows = Array.from({ length: 12 }, (_, index) => ({
  id: `id-${index + 1}`, number: `CHK-EQ-LFT-${String(index + 1).padStart(4, "0")}`, module: "equipment",
  title: `Crane ${index + 1}`, location: "Bay 1", event_date: "2026-01-01", status: "Active", related_id: null,
  created_by: "fixture", updated_at: "2026-01-01T00:00:00Z", category: "Lifting Equipment",
}));

test.use({
  launchOptions: process.env.HSE_BROWSER_EXECUTABLE ? { executablePath: process.env.HSE_BROWSER_EXECUTABLE } : {},
  trace: "off", video: "off", screenshot: "off",
});

test("a downloaded equipment label scans back to the same record and labels print in bulk", async ({ page, context }) => {
  await context.addInitScript(() => {
    window.print = () => undefined;
    const token = "safety-engineer-db-hse-label-fixture";
    sessionStorage.setItem("auth_token", token);
    sessionStorage.setItem("user_info", JSON.stringify({ token, username: "fixture", roles: ["SAFETY_ENGINEER"] }));
  });
  const detail = (row?: (typeof rows)[number]) => row
    ? { json: { ...row, qr: row.number, data: { category: row.category }, history: [], attachments: [], certifications: [], sensitive_restricted: false,
        tpi: { status: statuses[rows.indexOf(row)]![0], title: "Load test", expiry_date: "2027-01-15", days: statuses[rows.indexOf(row)]![1] } } }
    : { status: 404, json: { detail: "HSE equipment QR not found" } };
  const scans: string[] = [];
  await page.route("**/api/v1/hse/**", async route => {
    const url = new URL(route.request().url());
    if (url.pathname.endsWith("/registers")) return route.fulfill({ json: { can_write: true, modules: { equipment: {
      label: "Equipment Master", title_label: "Equipment name", location_label: "Plant location", date_label: "Registration date",
      statuses: ["Active"], fields: [], files: [] } } } });
    if (url.pathname.endsWith("/registers/equipment")) return route.fulfill({ json: { items: rows, total: rows.length, kpis: {} } });
    if (url.pathname.endsWith("/equipment-qr")) {
      scans.push(url.searchParams.get("payload")!);
      return route.fulfill(detail(rows.find(row => row.number === scans.at(-1))));
    }
    return route.fulfill(detail(rows.find(row => url.pathname.endsWith(`/records/${row.id}`))));
  });

  await page.goto(`${origin}/hse?tab=equipment`);
  await page.getByRole("button", { name: rows[6].number, exact: true }).click();
  const dialog = page.getByRole("dialog");
  const downloading = page.waitForEvent("download");
  await dialog.getByRole("button", { name: "Download PNG" }).click();
  const download = await downloading;
  expect(download.suggestedFilename()).toBe(`${rows[6].number}.png`);
  const file = test.info().outputPath("label.png");
  await download.saveAs(file);
  const single = page.waitForEvent("popup");
  await dialog.getByRole("button", { name: "Print label" }).click();
  await expect((await single).getByRole("img")).toHaveCount(1);
  await dialog.getByRole("button", { name: "Close", exact: true }).first().click();

  await page.getByLabel("Upload QR image").setInputFiles(file);
  await expect(page.getByRole("dialog").getByRole("heading", { name: `${rows[6].number} · Crane 7` })).toBeVisible();
  expect(scans).toEqual([rows[6].number]);
  await expect(page.getByRole("region", { name: "Inspection status" })).toContainText("Expiring in 12 days");
  await page.getByRole("dialog").getByRole("button", { name: "Close", exact: true }).first().click();

  // The shared theme can repaint panels, so check the colours that are actually shown.
  for (const [index, [, , headline]] of statuses.entries()) {
    await page.getByRole("button", { name: rows[index].number, exact: true }).click();
    const banner = page.getByRole("region", { name: "Inspection status" });
    await expect(banner).toContainText(headline);
    const { contrast, background } = await banner.evaluate(element => {
      const context = document.createElement("canvas").getContext("2d", { willReadFrequently: true })!;
      const rgb = (color: string) => {
        context.fillStyle = color;
        context.fillRect(0, 0, 1, 1);
        return Array.from(context.getImageData(0, 0, 1, 1).data.slice(0, 3));
      };
      const light = (color: number[]) => color.map(value => value / 255)
        .map(value => value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4)
        .reduce((sum, value, channel) => sum + value * [0.2126, 0.7152, 0.0722][channel], 0);
      const style = getComputedStyle(element);
      const shown = rgb(style.backgroundColor);
      const pair = [light(shown), light(rgb(style.color))].sort((a, b) => b - a);
      return { contrast: (pair[0] + 0.05) / (pair[1] + 0.05), background: shown };
    });
    expect(contrast, headline).toBeGreaterThan(4.5);
    expect(Math.min(...background), `${headline} is coloured`).toBeLessThan(150);
    await page.getByRole("dialog").getByRole("button", { name: "Close", exact: true }).first().click();
  }

  await page.getByRole("checkbox", { name: "Select all on this page" }).check();
  const bulk = page.waitForEvent("popup");
  await page.getByRole("button", { name: "Print QR labels (12)" }).click();
  const sheet = await bulk;
  await expect(sheet.getByRole("img")).toHaveCount(12);
  await expect(sheet.locator("section")).toHaveCount(2);
});
