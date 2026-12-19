export type InventoryComponent = {
  code: string;
  name: string;
  uom: string;
  originalQr?: string;
};

export type InventoryPackage = {
  code: string;
  name: string;
  child?: InventoryComponent;
  components?: InventoryComponent[];
};

type InventoryRow = {
  material_code: string;
  material_name: string;
  package?: InventoryPackage | null;
  warehouse_balances?: StoredBalance[];
};

type StoredBalance = {
  available_quantity: number;
  hold_quantity: number;
  on_hand_quantity: number;
  batch_number?: string;
  location_code?: string;
  bin_code?: string;
  zone_code?: string;
};

export type PackageComponentStock = InventoryComponent & {
  available: number;
  onHand: number;
  onHold: number;
  balances: StoredBalance[];
};

export function componentStock(component: InventoryComponent, balances: StoredBalance[] = []): PackageComponentStock {
  return {
    ...component,
    available: balances.reduce((total, balance) => total + Number(balance.available_quantity || 0), 0),
    onHand: balances.reduce((total, balance) => total + Number(balance.on_hand_quantity || 0), 0),
    onHold: balances.reduce((total, balance) => total + Number(balance.hold_quantity || 0), 0),
    balances,
  };
}

export function groupInventoryPackages<T extends InventoryRow>(rows: T[]) {
  const packages = new Map<string, InventoryPackage>();
  const byCode = new Map(rows.map((row) => [row.material_code, row]));
  for (const row of rows) {
    const materialPackage = row.package;
    if (!materialPackage) continue;
    const previous = packages.get(materialPackage.code);
    packages.set(materialPackage.code, {
      ...materialPackage,
      components: materialPackage.components ?? previous?.components,
    });
  }
  const listedPackages = new Set<string>();
  return rows.flatMap<T & { componentStock?: PackageComponentStock[]; packageStock?: PackageComponentStock }>((row) => {
    const materialPackage = row.package ?? packages.get(row.material_code);
    if (!materialPackage) return [{ ...row, componentStock: undefined, packageStock: undefined }];
    const { code, name } = materialPackage;
    if (listedPackages.has(code)) return [];
    listedPackages.add(code);
    const actualComponents = rows.flatMap((entry) =>
      entry.package?.code === code && entry.package.child ? [entry.package.child] : [],
    );
    const registeredComponents = packages.get(code)?.components ?? [];
    const knownCodes = new Set(registeredComponents.map((component) => component.code));
    const manifest = [...registeredComponents, ...actualComponents.filter((component) => !knownCodes.has(component.code))];
    const parent = byCode.get(code);
    return [{
      ...(parent ?? row),
      material_code: code,
      material_name: name,
      componentStock: manifest.map((component) => componentStock(component, byCode.get(component.code)?.warehouse_balances)),
      packageStock: componentStock({ code, name, uom: "SET" }, parent?.warehouse_balances),
    }];
  });
}
