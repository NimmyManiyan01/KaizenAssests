import { expect, test } from "@playwright/test";
import QRCode from "qrcode";
import jsQR from "jsqr";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const { PNG } = require("pngjs");
const writer = process.env.MATERIAL_QR_SMOKE_WRITER;
const reader = process.env.MATERIAL_QR_SMOKE_READER;
const password = process.env.MATERIAL_QR_SMOKE_PASSWORD;
const head = process.env.MATERIAL_QR_SMOKE_HEAD;
const frontend = "http://127.0.0.1:5173";
const backend = "http://127.0.0.1:8000";

if (process.env.MATERIAL_QR_BROWSER_CHANNEL) test.use({ channel: process.env.MATERIAL_QR_BROWSER_CHANNEL });
test.skip(!writer || !reader || !password || !head, "Supply disposable local material fixture accounts.");

test("registers DG and AE, traces and prints exact QR labels, and gates read-only actions", async ({ browser }) => {
  test.setTimeout(120_000);
  const context = await browser.newContext({ acceptDownloads: true });
  await context.addInitScript(() => {
    window.print = () => document.documentElement.setAttribute("data-smoke-printed", "true");
  });
  let page = await context.newPage();

  async function signIn(username: string, path: string) {
    const response = await context.request.post(backend + "/api/v1/auth/login", { data: { username, password } });
    expect(response.status()).toBe(200);
    const user = await response.json();
    await page.close();
    page = await context.newPage();
    await page.addInitScript((session) => {
      sessionStorage.setItem("auth_token", session.token);
      sessionStorage.setItem("user_info", JSON.stringify({
        ...session, supplierId: session.supplier_id, supplierRole: session.supplier_role,
      }));
    }, user);
    const loaded = page.waitForResponse((response) => response.url().includes("/api/v1/material-packages?"));
    await page.goto(frontend + path);
    expect((await loaded).ok()).toBe(true);
    return { Authorization: "Bearer " + user.token };
  }

  const writerHeaders = await signIn(writer!, "/supplier-materials");
  await expect(page.getByRole("heading", { name: "Existing material catalog" })).toHaveCount(0);
  await expect(page.getByRole("heading", { name: "DG & AE Packages" })).toBeVisible();
  const parents: string[] = [];
  const children: string[] = [];
  for (const [type, name] of [["DG", "DG Set"], ["AE", "Acoustic Enclosure"]] as const) {
    const parent = "WAREHUB-TEST:" + writer + ":" + type;
    parents.push(parent);
    await page.getByRole("button", { name: "Add Material", exact: true }).click();
    const registration = page.getByRole("dialog");
    await registration.getByLabel("Master material type").selectOption(type);
    await expect(registration.getByLabel("Material name", { exact: true })).toHaveValue(name);
    await expect(registration.getByRole("checkbox")).toHaveCount(0);
    await registration.getByText("Standard sub-materials").click();
    await expect(registration.getByText(/Provisional local template/)).toBeVisible();
    await expect(registration.getByText("Radiator").first()).toBeVisible();
    await registration.getByText("Standard sub-materials").click();
    if (type === "DG") {
      await registration.getByRole("button", { name: /Add additional sub-material/i }).click();
      await registration.getByLabel("Additional sub-material name").fill("Disposable extra component");
      await registration.getByLabel("Quantity for Disposable extra component").fill("3");
    }
    const png = await QRCode.toBuffer(parent, { type: "png" });
    await registration.locator('input[type="file"]').setInputFiles({ name: "fixture.png", mimeType: "image/png", buffer: png });
    await expect(registration.getByText("QR verified")).toBeVisible();
    const createdResponse = page.waitForResponse((response) =>
      response.url().endsWith("/api/v1/material-packages") && response.request().method() === "POST",
    );
    await registration.getByRole("button", { name: "Save Material & Generate QRs" }).click();
    const created = await createdResponse;
    expect(created.status(), await created.text()).toBe(201);
    const record = await created.json();
    expect(record.parent_qr).toBe(parent);
    expect(record.children).toHaveLength(type === "DG" ? 13 : 12);
    expect(record.children[0].name).toBe("Radiator");
    children.push(record.children[0].payload);
    const details = page.getByRole("dialog");
    await expect(details.getByRole("heading", { name: /Original Parent QR/ })).toBeVisible();
    await expect(details.getByRole("img", { name: "Original supplier Parent QR" })).toBeVisible();
    await expect(details.getByText(parent)).toBeVisible();
    if (type === "DG") {
      const downloadPromise = page.waitForEvent("download");
      await details.getByRole("button", { name: "Download QR", exact: true }).first().click();
      const download = await downloadPromise;
      const stream = await download.createReadStream();
      const buffers: Buffer[] = [];
      for await (const part of stream!) buffers.push(part);
      const png = PNG.sync.read(Buffer.concat(buffers));
      expect(jsQR(new Uint8ClampedArray(png.data), png.width, png.height)?.data).toBe(children[0]);

      const popupPromise = page.waitForEvent("popup");
      await details.getByRole("button", { name: "Print All Child QR Labels" }).click();
      const popup = await popupPromise;
      await expect(popup.locator("html")).toHaveAttribute("data-smoke-printed", "true");
      const images = await popup.locator("img").evaluateAll((rows) => rows.map((row) => row.getAttribute("src")));
      expect(images).toHaveLength(13);
      for (const [index, src] of images.entries()) {
        const png = PNG.sync.read(Buffer.from(src!.split(",")[1]!, "base64"));
        expect(jsQR(new Uint8ClampedArray(png.data), png.width, png.height)?.data).toBe(record.children[index].payload);
      }
      await popup.close();
      const afterPrint = await page.request.get(backend + "/api/v1/material-packages/" + record.id, { headers: writerHeaders });
      expect((await afterPrint.json()).children).toEqual(record.children);
    }
    await details.press("Escape");
  }
  expect(children[0]).not.toBe(children[1]);

  // Concurrent retries for the same original QR are resolved by PostgreSQL.
  const concurrent = "WAREHUB-TEST:" + writer + ":CONCURRENT";
  const buffer = await QRCode.toBuffer(concurrent, { type: "png" });
  const register = () => page.request.post(backend + "/api/v1/material-packages", {
    headers: writerHeaders, multipart: { image: { name: "fixture.png", mimeType: "image/png", buffer },
      registration: JSON.stringify({ type: "DG" }) },
  });
  const results = await Promise.all([register(), register()]);
  expect(results.map((response) => response.status()).sort()).toEqual([201, 409]);

  const readHeaders = await signIn(reader!, "/supplier-materials");
  await expect(page.getByRole("row").filter({ hasText: "Acoustic Enclosure" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Add Material", exact: true })).toHaveCount(0);
  await page.getByLabel("Search packages and sub-materials").fill(children[0]!);
  const childResult = page.getByRole("row").filter({ hasText: "Registered · awaiting shipment" });
  await expect(childResult).toHaveCount(1);
  await expect(childResult.getByText("No confirmed storage location")).toBeVisible();
  await childResult.getByRole("button", { name: /^DG-\d+$/ }).click();
  await expect(page.getByRole("heading", { name: "Matched Child QR" })).toBeVisible();
  await expect(page.getByRole("dialog").getByText(parents[0]!, { exact: true })).toBeVisible();
  expect((await page.request.post(backend + "/api/v1/material-packages", { headers: readHeaders })).status()).toBe(403);
  await signIn(head!, "/head-admin?tab=tracking");
  await expect(page.getByRole("table").filter({ has: page.getByRole("columnheader", { name: "Master code" }) })
    .getByRole("row").filter({ hasText: "Acoustic Enclosure" }).first()).toBeVisible();
  await expect(page.getByRole("button", { name: "Add Material", exact: true })).toHaveCount(0);
  await page.getByLabel("Search packages and sub-materials").fill(parents[1]!);
  await page.getByRole("row").filter({ hasText: "Registered · awaiting shipment" })
    .getByRole("button", { name: /^AE-\d+$/ }).click();
  await expect(page.getByRole("dialog").getByText(children[1]!, { exact: false })).toBeVisible();
  await context.close();
});
