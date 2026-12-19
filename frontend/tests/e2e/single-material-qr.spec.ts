import { expect, test } from "@playwright/test";

const username = process.env.WAREHUB_GRN_QR_SMOKE_USERNAME;
const password = process.env.WAREHUB_GRN_QR_SMOKE_PASSWORD;
const parent = process.env.WAREHUB_GRN_QR_SMOKE_PARENT;
const child = process.env.WAREHUB_GRN_QR_SMOKE_CHILD;

test.use({ channel: process.env.MATERIAL_QR_BROWSER_CHANNEL, video: "off" });
test.skip(!username || !password || !parent || !child, "Supply disposable local GRN and package fixtures.");

test("legacy GRN step opens Documents and scans only saved material identities", async ({ page }) => {
  const auth = await page.request.post("http://127.0.0.1:8000/api/v1/auth/login", {
    data: { username, password },
  });
  expect(auth.status()).toBe(200);
  const account = await auth.json();
  await page.addInitScript((session) => {
    sessionStorage.setItem("auth_token", session.token);
    sessionStorage.setItem("user_info", JSON.stringify(session));
  }, account);
  const ready = page.waitForResponse((response) => response.url().includes("/api/v1/warehouse/docks"), { timeout: 30_000 });
  await page.goto("http://127.0.0.1:5173/grn?tab=wizard&page=6");
  expect((await ready).ok()).toBe(true);
  await expect(page.getByRole("button", { name: "Complete & Post Goods Receiving" })).toBeVisible({ timeout: 30_000 });
  await expect(page.getByText("QR Generation", { exact: false })).toHaveCount(0);
  for (const payload of [parent!, child!]) {
    const input = page.getByPlaceholder("Paste or scan the original Parent QR or a saved Child QR");
    await expect(async () => {
      if (!(await input.isVisible())) await page.getByRole("button", { name: "Look up existing QR" }).click();
      await expect(input).toBeVisible({ timeout: 1200 });
    }).toPass({ timeout: 10_000 });
    await input.fill(payload);
    const scanned = page.waitForResponse((response) => response.url().includes("/api/receiving/grn/qr-lookup?"));
    await page.getByRole("button", { name: "Verify & Scan" }).click();
    expect((await scanned).ok()).toBe(true);
    const dialog = page.getByRole("dialog");
    const identity = dialog.getByText("Original Parent QR:", { exact: true });
    await expect(identity).toBeVisible();
    await expect(dialog.getByText(/Registered Child QRs/)).toContainText("(1)");
    await expect(dialog.getByRole("button", { name: /Print label/i })).toBeVisible();
    await dialog.press("Escape");
  }
});
