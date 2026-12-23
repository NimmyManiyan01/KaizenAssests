import { redirect } from "@tanstack/react-router";
import { getPageAccess, type PageAccess } from "@/lib/page-permissions";

export interface UserInfo {
  token: string;
  refresh_token?: string;
  access_expires_at?: number;
  username: string;
  roles: string[];
  supplierId?: string;
  supplierRole?: "SUPPLIER_ADMIN" | "SUPPLIER_USER";
  accountRole?: string;
  assigned_assembly_unit_codes?: string[];
  warehouse_ref_id?: string;
  warehouse_code?: string;
  warehouseRefId?: string;
  warehouseCode?: string;
  employee_id?: string;
  full_name?: string;
  page_permissions?: Record<string, PageAccess>;
}

const AUTH_TOKEN_KEY = "auth_token";
const USER_INFO_KEY = "user_info";

function normalizeRole(role: string): string {
  return role.trim().toUpperCase();
}

function getActiveStorage(): Storage | null {
  if (typeof window === "undefined") return null;
  if (sessionStorage.getItem(AUTH_TOKEN_KEY)) return sessionStorage;
  return null;
}

export function getAuthToken(): string | null {
  return getActiveStorage()?.getItem(AUTH_TOKEN_KEY) ?? null;
}

export function storeAuthSession(user: UserInfo, rememberMe: boolean): void {
  if (typeof window === "undefined") return;
  clearAuthSession();
  // Bearer tokens are intentionally tab-scoped. `rememberMe` is retained in
  // the API for UI compatibility but never persists credentials to disk.
  void rememberMe;
  const storage = sessionStorage;
  storage.setItem(AUTH_TOKEN_KEY, user.token);
  storage.setItem(USER_INFO_KEY, JSON.stringify(user));
}

export function clearAuthSession(): void {
  if (typeof window === "undefined") return;
  for (const storage of [localStorage, sessionStorage]) {
    storage.removeItem(AUTH_TOKEN_KEY);
    storage.removeItem(USER_INFO_KEY);
  }
}

export function getUserInfo(): UserInfo | null {
  const info = getActiveStorage()?.getItem(USER_INFO_KEY);
  if (!info) return null;
  try {
    const user = JSON.parse(info) as Partial<UserInfo>;
    if (
      typeof user.token !== "string" ||
      typeof user.username !== "string" ||
      !Array.isArray(user.roles) ||
      !user.roles.every((role) => typeof role === "string")
    ) {
      return null;
    }

    // Remove sessions manufactured by the retired username-based development
    // login. Staff sessions must now be backed by a user_account row.
    if (
      user.token.startsWith("mock-jwt-") &&
      !user.token.startsWith("mock-jwt-db-user-") &&
      user.token !== "mock-jwt-supplier-token"
    ) {
      clearAuthSession();
      return null;
    }

    return {
      ...user,
      roles: user.roles.map(normalizeRole),
    } as UserInfo;
  } catch {
    return null;
  }
}

const reservedAdministrativeRoles = new Set(["SYSTEM_ADMIN", "HEAD_ADMIN", "SUPPLIER_ADMIN", "SUPPLIER_USER", "SAFETY_ENGINEER"]);

export function isSafetyEngineer(user = getUserInfo()) {
  return Boolean(user?.roles.length === 1 && user.roles[0] === "SAFETY_ENGINEER" && user.token.startsWith("safety-engineer-db-"));
}

export function isSystemAdmin(user = getUserInfo()): boolean {
  return Boolean(
    user?.roles.length === 1 && user.roles[0] === "SYSTEM_ADMIN" && user.token.startsWith("system-admin-db-"),
  );
}

export function isHeadAdmin(user = getUserInfo()): boolean {
  return Boolean(user?.roles.length === 1 && user.roles[0] === "HEAD_ADMIN" && user.token.startsWith("head-admin-db-"));
}

export function isManagedSupplier(user = getUserInfo()): boolean {
  return Boolean(user?.token.startsWith("supplier-team-db-") && user.roles.length === 1 &&
    user.roles[0] === "SUPPLIER" && user.supplierId &&
    (user.supplierRole === "SUPPLIER_ADMIN" || user.supplierRole === "SUPPLIER_USER"));
}

/** Site Engineers raise permits, the Site Manager runs them, and Head Admin and Supplier Admins follow them. */
export function canOpenWorkPermits(user = getUserInfo()): boolean {
  if (!user) return false;
  if (isHeadAdmin(user)) return true;
  if (isManagedSupplier(user)) return user.supplierRole === "SUPPLIER_ADMIN";
  return (user.accountRole === "SITE_MANAGER" && user.roles.includes("ASSEMBLY_MANAGER"))
    || (user.accountRole === "SITE_ENGINEER" && user.roles.includes("ASSEMBLY"));
}

export const supplierTeamPages = [
  { path: "/supplier-dashboard", label: "Dashboard" },
  { path: "/supplier-materials", label: "Material Master" },
  { path: "/supplier/asns", label: "ASN Management" },
  { path: "/supplier/dispatch", label: "FG Dispatch Requests" },
  { path: "/damage-claims", label: "Damage Claims" },
  { path: "/reports", label: "Reports & Analytics" },
] as const;

export function managedSupplierPageAccess(user: UserInfo | null, pathname: string): PageAccess | null {
  if (!isManagedSupplier(user)) return null;
  if (pathname === "/supplier/team") return user?.supplierRole === "SUPPLIER_ADMIN" ? "WRITE" : null;
  if (pathname === "/work-permits") return canOpenWorkPermits(user) ? "READ" : null;
  const page = supplierTeamPages.find(({ path }) => pathname === path || (path === "/supplier/asns" && pathname.startsWith(path + "/")));
  const access = page ? user?.page_permissions?.[page.path] : undefined;
  if (pathname === "/supplier/asns/new" && access !== "WRITE") return null;
  return access === "READ" || access === "WRITE" ? access : null;
}

function hasReservedAdministrativeRole(roles: string[]): boolean {
  return roles.some((role) => reservedAdministrativeRoles.has(normalizeRole(role).replace(/[\s-]+/g, "_")));
}

export function hasRole(roles: string[] | string): boolean {
  const user = getUserInfo();
  const requiredRoles = (Array.isArray(roles) ? roles : [roles]).map(normalizeRole);
  if (!user) return false;
  if (isSystemAdmin(user)) return requiredRoles.includes("SYSTEM_ADMIN");
  if (isHeadAdmin(user)) return requiredRoles.includes("HEAD_ADMIN");
  if (isSafetyEngineer(user)) return requiredRoles.includes("SAFETY_ENGINEER");
  if (hasReservedAdministrativeRole(user.roles)) return false;
  const userRoles = user.roles.map(normalizeRole);
  if (userRoles.some((role) => ["ADMIN", "SUPERUSER", "SUPER_ADMIN"].includes(role))) {
    return requiredRoles.some((role) => role !== "SYSTEM_ADMIN");
  }
  return requiredRoles.some((role) => userRoles.includes(role));
}

export function getRequiredRolesForPath(pathname: string): string[] | null {
  if (pathname === "/site-manager") return ["ASSEMBLY_MANAGER"];
  if (pathname === "/site-engineer") return ["ASSEMBLY"];
  if (pathname === "/reports") return ["ADMIN", "SUPERUSER", "SUPER_ADMIN", "SUPPLIER",
    "GATE_SECURITY", "GATE_OPERATOR", "GRN", "GRN_MANAGER", "RECEIVING", "OPERATIONS", "OPERATIONS_MANAGER",
    "WAREHOUSE", "WAREHOUSE_MANAGER", "WAREHOUSE_OPERATOR", "ASSEMBLY", "ASSEMBLY_MANAGER",
    "DISPATCH", "DISPATCH_MANAGER", "DISPATCH_OFFICER", "DISPATCH_OPERATOR", "QUALITY", "QC",
    "PROCUREMENT", "PROCUREMENT_OFFICER", "MANAGER"];

  if (pathname.startsWith("/admin")) return ["ADMIN", "HEAD_ADMIN", "SUPERUSER", "SUPER_ADMIN"];
  if (
    pathname.startsWith("/supplier") ||
    pathname === "/supplier-dashboard" ||
    pathname === "/submit-quotation" ||
    pathname === "/damage-claims"
  )
    return ["SUPPLIER", "PROCUREMENT", "ADMIN", "SUPERUSER"];
  if (pathname.startsWith("/gate/finished-goods-pickup"))
    return ["GATE_SECURITY", "GATE_OPERATOR", "ADMIN", "SUPERUSER"];
  if (pathname.startsWith("/assembly/quality"))
    return ["QUALITY", "QC", "ASSEMBLY", "ASSEMBLY_MANAGER", "ADMIN", "SUPERUSER"];
  if (pathname.startsWith("/assembly"))
    return ["ASSEMBLY", "ASSEMBLY_MANAGER", "ADMIN", "SUPERUSER"];
  if (["/dispatch-picking-packing", "/dispatch-loading"].includes(pathname))
    return ["ASSEMBLY", "ASSEMBLY_MANAGER", "DISPATCH", "DISPATCH_MANAGER", "ADMIN", "SUPERUSER"];
  // These outbound gate screens use a dispatch-prefixed URL, but are operated
  // from the gate-security sidebar. Keep them ahead of the broader dispatch
  // route match so gate users are not redirected back to their dashboard.
  if (pathname === "/dispatch-gate-out")
    return [
      "GATE_SECURITY",
      "GATE_OPERATOR",
      "WAREHOUSE",
      "WAREHOUSE_MANAGER",
      "ADMIN",
      "SUPERUSER",
    ];
  if (pathname.startsWith("/dispatch") || pathname.startsWith("/dispatch-"))
    return ["DISPATCH", "DISPATCH_MANAGER", "ADMIN", "SUPERUSER"];
  if (
    pathname === "/gate-dashboard" ||
    pathname === "/vehicle-exit"
  )
    return [
      "GATE_SECURITY",
      "GATE_OPERATOR",
      "WAREHOUSE",
      "WAREHOUSE_MANAGER",
      "ADMIN",
      "SUPERUSER",
    ];
  if (pathname === "/grn" || pathname === "/receiving")
    return ["GRN", "GRN_MANAGER", "RECEIVING", "WAREHOUSE", "ADMIN", "SUPERUSER"];
  if (pathname === "/inventory")
    return ["WAREHOUSE", "WAREHOUSE_MANAGER", "WAREHOUSE_OPERATOR", "ADMIN", "SUPERUSER"];
  if (
    pathname.startsWith("/warehouse") ||
    pathname === "/warehouse-dashboard" ||
    pathname === "/dock-management" ||
    pathname === "/dock-master" ||
    pathname === "/inventory" ||
    pathname === "/putaway-tasks" ||
    pathname === "/reports"
  )
    return [
      "WAREHOUSE",
      "WAREHOUSE_MANAGER",
      "WAREHOUSE_OPERATOR",
      "ADMIN",
      "SUPERUSER",
    ];
  return null;
}

export function isPublicPath(pathname: string): boolean {
  if (!pathname) return true;
  const clean = pathname.trim().replace(/\/+$/, "") || "/";
  return clean === "/" || clean === "" || clean === "/login" || clean.startsWith("/login");
}

export function isSiteMonitoringPage(user: UserInfo | null, pathname: string): boolean {
  return user?.accountRole === "SITE_MANAGER" && [
    "/assembly-dashboard", "/assembly/material-requests", "/assembly/production",
    "/assembly/quality", "/assembly/finished-goods", "/assembly/dispatch", "/reports",
  ].includes(pathname.replace(/\/+$/, ""));
}

export function getStaffPageAccess(user: UserInfo | null, pathname: string, search = "") {
  const workspace = pathname.replace(/\/+$/, "");
  if (workspace === "/site-manager" || workspace.startsWith("/site-manager/")) {
    return user?.accountRole === "SITE_MANAGER" && user.roles.includes("ASSEMBLY_MANAGER")
      ? "WRITE" : null;
  }
  if (workspace === "/site-engineer") {
    return user?.accountRole === "SITE_ENGINEER" && user.roles.includes("ASSEMBLY")
      ? "READ" : null;
  }
  if (isSiteMonitoringPage(user, workspace)) return "READ";
  if (workspace === "/work-permits") return canOpenWorkPermits(user) ? "WRITE" : null;
  return getPageAccess(user?.page_permissions, pathname, search);
}

const assignedHseActionsPath = "/hse?tab=assigned";

export function isAssignedHseActionsPage(pathname: string, search = ""): boolean {
  return pathname === "/hse" && new URLSearchParams(search).get("tab") === "assigned";
}

/** Mirrors the backend rule for who can be assigned a corrective action. */
export function canOpenAssignedHseActions(user = getUserInfo()): boolean {
  return Boolean(user?.token && !isSystemAdmin(user) && !isHeadAdmin(user) && !isManagedSupplier(user) &&
    !user.roles.some((role) => ["SYSTEM_ADMIN", "HEAD_ADMIN", "SUPPLIER", "SUPPLIER_ADMIN", "SUPPLIER_USER"].includes(role)));
}

/** Where the HSE page must send this session, or null when it may stay. */
export function getHseRedirect(search = "", user = getUserInfo()): string | null {
  if (isSafetyEngineer(user) || isHeadAdmin(user)) return null;
  const assigned = isAssignedHseActionsPage("/hse", search);
  if (!user) return `/login?redirect=${encodeURIComponent(assigned ? assignedHseActionsPath : "/hse")}`;
  return assigned && canOpenAssignedHseActions(user) ? null : getDefaultRouteForUser(user);
}

export function requireRouteAccess(pathname: string, search = ""): void {
  if (typeof window === "undefined" || isPublicPath(pathname)) {
    return;
  }
  const assignedHseActions = isAssignedHseActionsPage(pathname, search);
  requireAuth(assignedHseActions ? assignedHseActionsPath : undefined);
  const user = getUserInfo();
  if (pathname === "/work-permits") {
    if (canOpenWorkPermits(user)) return;
    // A Safety Engineer is sent back to HSE below; everyone else to their own start page.
    if (!isSafetyEngineer(user)) redirectToDefault(user, pathname, search);
  }
  if (isSafetyEngineer(user) || pathname === "/hse" && isHeadAdmin(user)) {
    if (pathname !== "/hse") throw redirect({ to: "/hse" });
    return;
  }
  if (assignedHseActions && canOpenAssignedHseActions(user)) return;
  if (pathname === "/hse") {
    redirectToDefault(user, pathname, search);
    return;
  }
  if (["SITE_MANAGER", "SITE_ENGINEER"].includes(user?.accountRole ?? "")) {
    if (pathname === "/assembly/requests") throw redirect({ to: "/assembly/material-requests" });
    if (pathname === "/dispatch-loading" || pathname === "/dispatch-picking-packing") {
      throw redirect({ to: "/assembly/dispatch" });
    }
  }
  if (isSystemAdmin(user)) {
    if (pathname !== "/admin") throw redirect({ to: "/admin" });
    return;
  }
  if (isHeadAdmin(user)) {
    if (pathname !== "/head-admin") {
      const legacyTab = {
        "/admin/users": "users", "/admin/operations": "inbound",
        "/reports": "reports",
      } as const;
      throw redirect({ to: "/head-admin", search: { tab: legacyTab[pathname as keyof typeof legacyTab] } });
    }
    return;
  }
  if (isManagedSupplier(user)) {
    if (!managedSupplierPageAccess(user, pathname)) redirectToDefault(user, pathname, search);
    return;
  }
  const supplierDamageClaims = pathname === "/damage-claims" && hasRole("SUPPLIER");
  if (!supplierDamageClaims && getStaffPageAccess(user, pathname, search) === null) {
    redirectToDefault(user, pathname, search);
  }
  const requiredRoles = getRequiredRolesForPath(pathname);
  if (requiredRoles && !hasRole(requiredRoles)) {
    redirectToDefault(user, pathname, search);
  }
}

function redirectToDefault(user: UserInfo | null, pathname: string, search = ""): never {
  if (!user || !user.token) {
    clearAuthSession();
    throw redirect({ to: "/login" });
  }
  const target = getDefaultRouteForUser(user);
  const targetUrl = new URL(target, window.location.origin);
  const currentSearch = search
    ? search.startsWith("?")
      ? search
      : `?${search}`
    : "";

  // A bad or stale permission assignment must not redirect back to the same
  // forbidden URL forever. Clear that unusable session and return to login.
  if (targetUrl.pathname === pathname && targetUrl.search === currentSearch) {
    clearAuthSession();
    throw redirect({ to: "/login" });
  }

  throw redirect({
    to: targetUrl.pathname as any,
    search: Object.fromEntries(targetUrl.searchParams) as any,
  });
}

export function isAuthenticated(): boolean {
  const token = getAuthToken();
  const user = getUserInfo();
  return Boolean(token?.trim() && user && user.token === token &&
    (isSystemAdmin(user) || isHeadAdmin(user) || isSafetyEngineer(user) || !hasReservedAdministrativeRole(user.roles)));
}

/**
 * Returns an in-app location only. This prevents a login URL such as
 * `/login?redirect=https://example.com` from sending users off-site.
 */
export function getSafeRedirectPath(redirectPath: unknown): string | null {
  if (
    typeof redirectPath !== "string" ||
    !redirectPath.startsWith("/") ||
    redirectPath.startsWith("//")
  ) {
    return null;
  }

  return redirectPath;
}

export function getDefaultRouteForUser(user = getUserInfo()): string {
  const roles = user?.roles || [];
  if (isSystemAdmin(user)) return "/admin";
  if (isHeadAdmin(user)) return "/head-admin";
  if (isSafetyEngineer(user)) return "/hse";
  if (isManagedSupplier(user)) {
    return supplierTeamPages.find(({ path }) => managedSupplierPageAccess(user, path))?.path ??
      (user?.supplierRole === "SUPPLIER_ADMIN" ? "/supplier/team" : "/login");
  }
  if (hasReservedAdministrativeRole(roles)) return "/login";
  if (user?.accountRole === "SITE_MANAGER") return "/site-manager";
  if (user?.accountRole === "SITE_ENGINEER") return "/site-engineer";
  const permissions = user?.page_permissions;

  const permittedDefault = (target: string): string | null => {
    const url = new URL(target, typeof window === "undefined" ? "http://localhost" : window.location.origin);
    return getPageAccess(permissions, url.pathname, url.search) === null ? null : target;
  };

  if (roles.includes("ADMIN") || roles.includes("SUPERUSER") || roles.includes("SUPER_ADMIN")) {
    const target = permittedDefault("/admin");
    if (target) return target;
  }

  // GRN users may also carry warehouse permissions, but their landing page
  // must remain the GRN operations dashboard.
  if (
    roles.includes("GRN") ||
    roles.includes("GRN_MANAGER") ||
    roles.includes("OPERATIONS_MANAGER") ||
    roles.includes("OPERATIONS") ||
    roles.includes("RECEIVING")
  ) {
    const target = permittedDefault("/grn?tab=dashboard");
    if (target) return target;
  }

  if (
    roles.includes("WAREHOUSE") ||
    roles.includes("WAREHOUSE_MANAGER") ||
    roles.includes("WAREHOUSE_OPERATOR")
  ) {
    const target =
      permittedDefault("/inventory?tab=dashboard") ||
      permittedDefault("/inventory") ||
      permittedDefault("/warehouse-dashboard");
    if (target) return target;
  }
  if (roles.includes("GATE_SECURITY")) {
    const target = permittedDefault("/gate-dashboard");
    if (target) return target;
  }
  if (roles.includes("SUPPLIER")) {
    const target = permittedDefault("/supplier-dashboard");
    if (target) return target;
  }
  if (
    roles.includes("ASSEMBLY_MANAGER") ||
    roles.includes("ASSEMBLY") ||
    roles.includes("ASSEMBLY_OPERATOR")
  ) {
    const target = permittedDefault("/assembly-dashboard");
    if (target) return target;
  }

  // If permissions exist, prefer an operational page over /reports
  if (permissions && Object.keys(permissions).length > 0) {
    const preferred = Object.keys(permissions).find((key) => key !== "/reports");
    if (preferred) return preferred;
    const assignedPage = Object.keys(permissions)[0];
    if (assignedPage) return assignedPage;
  }

  return "/inventory?tab=dashboard";
}

export function requireAuth(returnTo?: string) {
  if (typeof window === "undefined") return;
  if (!isAuthenticated()) {
    throw redirect({
      to: "/login",
      search: {
        redirect: returnTo ?? window.location.pathname,
      },
    });
  }
}

export function requireRole(roles: string[] | string) {
  if (typeof window === "undefined") return;
  requireAuth();
  if (!hasRole(roles)) {
    // If they are authenticated but don't have the role, send them to their primary dashboard
    const user = getUserInfo();
    throw redirect({ to: getDefaultRouteForUser(user) as any });
  }
}
