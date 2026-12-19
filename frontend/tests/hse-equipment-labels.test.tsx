import jsQR from "jsqr";
import { expect, test } from "vitest";
import { tpiHeadline } from "@/lib/hse";
import { equipmentQr, labelText } from "@/lib/hse-equipment-labels";

const label = { number: "CHK-EQ-LFT-0001", title: "Crane", category: "Lifting Equipment" };

test("the equipment QR decodes to the tracking ID only", () => {
  const { size, data } = equipmentQr(label.number).modules;
  const scale = 6;
  const side = (size + 8) * scale;
  const pixels = new Uint8ClampedArray(side * side * 4).fill(255);
  for (let y = 0; y < side; y += 1) for (let x = 0; x < side; x += 1) {
    const row = Math.floor(y / scale) - 4;
    const column = Math.floor(x / scale) - 4;
    if (row >= 0 && column >= 0 && row < size && column < size && data[row * size + column]) pixels.fill(0, (y * side + x) * 4, (y * side + x) * 4 + 3);
  }
  expect(jsQR(pixels, side, side)?.data).toBe(label.number);
});

test("the printed label carries only details that never change", () => {
  // Live details on the record must not reach the label.
  const record = { ...label, location: "Bay 1", status: "Active", tpi: { status: "Failed", expiry_date: "2027-01-15" } };
  expect(labelText(record)).toEqual({
    id: "CHK-EQ-LFT-0001", name: "Crane", details: [["Category", "Lifting Equipment"], ["Plant", "Chakan Plant"]],
    note: "Scan for current inspection status",
  });
});

test("the scanned status says how many days are left", () => {
  const tpi = { title: "Load test", expiry_date: "2027-01-15" };
  expect(tpiHeadline({ ...tpi, status: "Expiring Soon", days: 12 })).toBe("Expiring in 12 days");
  expect(tpiHeadline({ ...tpi, status: "Expiring Soon", days: 1 })).toBe("Expiring in 1 day");
  expect(tpiHeadline({ ...tpi, status: "Expiring Soon", days: 0 })).toBe("Expires today");
  expect(tpiHeadline({ ...tpi, status: "Expired", days: -3 })).toBe("Expired");
  expect(tpiHeadline({ ...tpi, status: "Failed", days: null })).toBe("Failed");
});
