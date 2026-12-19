export type PageAccess = "READ" | "WRITE";

export type PermissionPage = {
  key: string;
  label: string;
};

export const ROLE_PAGES: Record<string, PermissionPage[]> = {
  SUPPLIER: [
    { key: "/supplier-dashboard", label: "Dashboard" },
    { key: "/supplier-materials", label: "Material Master" },
    { key: "/supplier/asns", label: "ASN Management" },
    { key: "/damage-claims", label: "Damage Claims" },
    { key: "/supplier/dispatch", label: "FG Dispatch Requests" },
  ],
  WAREHOUSE_MANAGER: [
    { key: "/inventory?tab=dashboard", label: "Dashboard" },
    { key: "/inventory?tab=putaway", label: "Putaway" },
    { key: "/inventory?tab=inventory", label: "Inventory" },
    { key: "/inventory?tab=picking", label: "Requisitions & Picking" },
    { key: "/inventory?tab=locations", label: "Locations" },
    { key: "/dock-management", label: "Dock Allocation" },
  ],
  WAREHOUSE: [
    { key: "/inventory?tab=dashboard", label: "Dashboard" },
    { key: "/inventory?tab=putaway", label: "Putaway" },
    { key: "/inventory?tab=inventory", label: "Inventory" },
    { key: "/inventory?tab=picking", label: "Requisitions & Picking" },
    { key: "/inventory?tab=locations", label: "Locations" },
    { key: "/dock-management", label: "Dock Allocation" },
  ],
  WAREHOUSE_OPERATOR: [
    { key: "/inventory?tab=dashboard", label: "Dashboard" },
    { key: "/inventory?tab=putaway", label: "Putaway" },
    { key: "/inventory?tab=inventory", label: "Inventory" },
    { key: "/inventory?tab=picking", label: "Requisitions & Picking" },
    { key: "/inventory?tab=locations", label: "Locations" },
  ],
  GATE_SECURITY: [
    { key: "/gate-dashboard", label: "Dashboard" },
    { key: "/vehicle-queue", label: "Vehicle Entry & Exit" },
    { key: "/gate/finished-goods-pickup", label: "FG Pickup Entry & Exit" },
  ],
  GRN: [
    { key: "/grn?tab=dashboard", label: "Dashboard" },
    { key: "/grn?tab=wizard", label: "Create GRN" },
    { key: "/grn?tab=records", label: "GRN History" },
  ],
  ASSEMBLY_MANAGER: [
    { key: "/assembly-dashboard", label: "Dashboard" },
    { key: "/assembly/material-requests", label: "Material Requests" },
    { key: "/assembly/production", label: "Production" },
    { key: "/assembly/quality", label: "Quality Check" },
    { key: "/assembly/finished-goods", label: "Finished Goods Records" },
    { key: "/assembly/dispatch", label: "FG Dispatch" },
  ],
  DISPATCH: [
    { key: "/dispatch-orders", label: "Dispatch Orders" },
    { key: "/dispatch-picking-packing", label: "Picking & Packing" },
    { key: "/dispatch-loading", label: "Loading" },
    { key: "/dispatch-gate-out", label: "Gate Out" },
  ],
  QUALITY: [
    { key: "/grn?tab=records", label: "Incoming QC" },
    { key: "/assembly/quality", label: "Finished-Goods QC" },
  ],
  SUPER_ADMIN: [
    { key: "/admin", label: "Admin Overview" },
    { key: "/admin/users", label: "User Management" },
    { key: "/admin/audit", label: "Audit Log" },
    { key: "/warehouse-dashboard", label: "Operations" },
  ],
  ADMIN: [
    { key: "/admin", label: "Admin Overview" },
    { key: "/admin/users", label: "User Management" },
    { key: "/admin/audit", label: "Audit Log" },
    { key: "/warehouse-dashboard", label: "Operations" },
  ],
};

ROLE_PAGES.SITE_MANAGER = [...(ROLE_PAGES.ASSEMBLY_MANAGER ?? [])];

for (const pages of Object.values(ROLE_PAGES)) {
  pages.push({ key: "/reports", label: "Reports & Analytics" });
}

export function permissionKeyForLocation(pathname: string, search = ""): string {
  const params = new URLSearchParams(search.startsWith("?") ? search.slice(1) : search);
  const tab = params.get("tab") || (pathname === "/inventory" ? "dashboard" : "");
  return tab ? `${pathname}?tab=${tab}` : pathname;
}

export function getPageAccess(
  permissions: Record<string, PageAccess> | undefined,
  pathname: string,
  search = "",
): PageAccess | null | undefined {
  // Reports are built-in read access; the API enforces the role and data scope.
  if (pathname === "/reports") return permissions?.["/reports"] || "READ";
  if (!permissions || Object.keys(permissions).length === 0) return undefined;
  const key = permissionKeyForLocation(pathname, search);
  const exactAccess = permissions[key] ?? permissions[pathname];
  if (exactAccess) return exactAccess;

  // Inventory routes: accessing /inventory or /inventory?tab=dashboard aliases to dashboard access
  if (pathname === "/inventory") {
    const dashboardAccess = permissions["/inventory?tab=dashboard"] ?? permissions["/inventory"];
    if (dashboardAccess) return dashboardAccess;
    const anyInventory = Object.entries(permissions).find(([k]) => k.startsWith("/inventory?tab="));
    if (anyInventory) return anyInventory[1];
  }

  // If checking /warehouse-dashboard, alias to /inventory?tab=dashboard
  if (pathname === "/warehouse-dashboard") {
    const whAccess =
      permissions["/inventory?tab=dashboard"] ??
      permissions["/warehouse-dashboard"] ??
      permissions["/inventory"];
    if (whAccess) return whAccess;
  }

  // A permission for a route section also covers its nested screens. For
  // example, /supplier/asns must authorize /supplier/asns/new.
  const parentEntry = Object.entries(permissions)
    .filter(([permissionKey]) => !permissionKey.includes("?"))
    .sort(([left], [right]) => right.length - left.length)
    .find(([permissionKey]) => pathname.startsWith(`${permissionKey}/`));

  return parentEntry?.[1] ?? null;
}
