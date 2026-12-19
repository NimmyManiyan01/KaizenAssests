import { expect, test } from "vitest";
import { groupInventoryPackages } from "../src/lib/inventory-packages";

test("groups registered components while keeping separate stock and locations", () => {
  const radiator = { code: "DG-001-SM-001", name: "Radiator", uom: "PCS" };
  const panel = { code: "DG-001-SM-002", name: "Panel", uom: "PCS" };
  const parent = { code: "DG-001", name: "DG Set" };
  const overview = groupInventoryPackages([
    {
      material_code: radiator.code, material_name: radiator.name, package: { ...parent, child: radiator },
      warehouse_balances: [
        { available_quantity: 1, hold_quantity: 0, on_hand_quantity: 1, location_code: "BIN-001" },
        { available_quantity: 0, hold_quantity: 1, on_hand_quantity: 1, location_code: "DAMAGE-BIN" },
      ],
    },
    { material_code: parent.code, material_name: parent.name, package: { ...parent, components: [radiator, panel] } },
    { material_code: "BULK-001", material_name: "Bulk stock" },
  ]);

  expect(overview.map((item) => item.material_code)).toEqual(["DG-001", "BULK-001"]);
  expect(overview[0].packageStock?.available).toBe(0);
  expect(overview[0].componentStock).toMatchObject([
    { code: radiator.code, available: 1, onHold: 1, balances: [{ location_code: "BIN-001" }, { location_code: "DAMAGE-BIN" }] },
    { code: panel.code, available: 0, balances: [] },
  ]);
});
