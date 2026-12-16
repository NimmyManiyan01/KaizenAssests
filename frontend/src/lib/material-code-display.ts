// Only the standalone main material code has a shorter display form.
// Child QR payloads, batch IDs, and other compound identifiers stay intact.
const mainMaterialCode = /(?<![\w-])(DG|AE)-(\d+)(?![\w-])/gi;

export function displayMaterialCode<T>(value: T): T {
  if (typeof value !== "string") return value;
  return value.replace(mainMaterialCode, (_, type: string, digits: string) =>
    `${type.toUpperCase()}-${digits.replace(/^0+(?=\d)/, "").padStart(2, "0")}`,
  ) as T;
}

export function matchesMaterialDisplay(value: unknown, query: string): boolean {
  const text = String(value ?? "").toLowerCase();
  const search = query.trim().toLowerCase();
  return text.includes(search) ||
    displayMaterialCode(text).toLowerCase().includes(displayMaterialCode(search).toLowerCase());
}

export function canonicalMaterialCode(input: string): string {
  return input.replace(/^(DG|AE)-(\d+)$/i, (_, type: string, digits: string) =>
    `${type.toUpperCase()}-${digits.replace(/^0+(?=\d)/, "").padStart(3, "0")}`,
  );
}

export function displayAssemblyMaterial(productCode: string, sourceCodes?: string[]): string {
  return sourceCodes?.length ? sourceCodes.map(displayMaterialCode).join(" + ") : displayMaterialCode(productCode);
}
