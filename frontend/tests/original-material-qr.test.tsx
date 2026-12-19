import QRCode from "qrcode";
import { expect, test } from "vitest";
import type { AssemblyFinishedGoodsTraceabilityMaterial } from "@/lib/api-client";
import { hasOriginalMaterialQr, ORIGINAL_QR_OPTIONS, renderOriginalMaterialQr } from "@/lib/original-material-qr";

test("renders the exact registered Child QR from a verified component putaway", async () => {
  const material: AssemblyFinishedGoodsTraceabilityMaterial = {
    material_code: "DG-002-SM-001",
    material_name: "Radiator",
    grn_batch_id: null,
    component_putaway_id: "stored-putaway-reference",
    batch_number: "GRN-RECEIPT+0001",
    original_qr_identity: "DG-002-SM-001",
    original_qr_payload: " original:child:payload ",
    quantity_consumed: 1,
    uom: "PCS",
    grn_reference: { grn_id: null, grn_number: "GRN-RECEIPT" },
    supplier: { supplier_name: null, source: null },
    consumption_event_ids: [],
  };
  expect(hasOriginalMaterialQr(material)).toBe(true);
  expect(await renderOriginalMaterialQr(material)).toBe(
    await QRCode.toDataURL(material.original_qr_payload!, ORIGINAL_QR_OPTIONS),
  );
  expect(hasOriginalMaterialQr({ ...material, component_putaway_id: null })).toBe(false);
});
