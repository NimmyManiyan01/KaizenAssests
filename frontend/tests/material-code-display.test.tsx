import { expect, test } from "vitest";
import { canonicalMaterialCode, displayAssemblyMaterial, displayMaterialCode, matchesMaterialDisplay } from "@/lib/material-code-display";

test("uses two digits for main DG and AE codes and keeps larger running numbers", () => {
  expect(displayMaterialCode("DG-001 + DG-002 + AE-003 + DG-102")).toBe("DG-01 + DG-02 + AE-03 + DG-102");
  expect(displayAssemblyMaterial("DG", ["DG-001", "DG-002"])).toBe("DG-01 + DG-02");
});

test("preserves child QR payloads and other identifiers", () => {
  const identities = "DG-001-SM-012 BATCH-DG-001 DG-001-V001 FG-DG-001";
  expect(displayMaterialCode(identities)).toBe(identities);
});

test("searches both display and stored codes and converts manual edits back to their stored format", () => {
  expect(matchesMaterialDisplay("DG-002", "DG-02")).toBe(true);
  expect(matchesMaterialDisplay("DG-002 · DG Set", "dg-002")).toBe(true);
  expect(matchesMaterialDisplay("DG-001", "DG-02")).toBe(false);
  expect(canonicalMaterialCode("AE-03")).toBe("AE-003");
});
