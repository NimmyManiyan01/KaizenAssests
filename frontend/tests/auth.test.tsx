import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { headAdminPages, resolveHeadAdminTab } from "@/lib/head-admin-navigation";
import {
  getAuthToken, storeAuthSession, clearAuthSession, getUserInfo, hasRole,
  getDefaultRouteForUser, requireRouteAccess, isAuthenticated, getHseRedirect, type UserInfo,
} from "@/lib/auth-utils";
import { formatToIST } from "@/lib/utils";

describe("Frontend Authentication Utils", () => {
  beforeEach(() => {
    clearAuthSession();
    vi.stubGlobal("location", new URL("http://localhost/"));
  });
  afterEach(() => vi.unstubAllGlobals());

  it("lands a dedicated Safety Engineer session in HSE and rejects WMS navigation", () => {
    const user = { token: "safety-engineer-db-fixture", username: "fixture", roles: ["SAFETY_ENGINEER"] };
    storeAuthSession(user, false);
    expect(isAuthenticated()).toBe(true);
    expect(getDefaultRouteForUser()).toBe("/hse");
    expect(() => requireRouteAccess("/hse")).not.toThrow();
    expect(() => requireRouteAccess("/inventory")).toThrow();
    storeAuthSession({ ...user, token: "mock-jwt-db-user-fixture" }, false);
    expect(isAuthenticated()).toBe(false);
  });

  it("opens only assigned HSE actions for staff outside the HSE roles", () => {
    const token = "staff-db-token-fixture";
    storeAuthSession({ token, username: "fixture", roles: ["WAREHOUSE_OPERATOR"] }, false);
    expect(() => requireRouteAccess("/hse", "?tab=assigned")).not.toThrow();
    expect(getHseRedirect("?tab=assigned")).toBeNull();
    for (const search of ["", "?tab=permits", "?tab=incidents"]) {
      expect(() => requireRouteAccess("/hse", search)).toThrow();
      expect(getHseRedirect(search)).toBe(getDefaultRouteForUser());
    }
    storeAuthSession({ token, username: "fixture", roles: ["SUPPLIER"] }, false);
    expect(() => requireRouteAccess("/hse", "?tab=assigned")).toThrow();
    expect(getHseRedirect("?tab=assigned")).not.toBeNull();
    clearAuthSession();
    expect(getHseRedirect("?tab=assigned")).toBe("/login?redirect=%2Fhse%3Ftab%3Dassigned");
  });

  it("stores and retrieves auth session in sessionStorage", () => {
    const mockUser: UserInfo = {
      token: "mock-jwt-db-user-test-token-12345",
      username: "admin",
      roles: ["ADMIN"],
      full_name: "System Admin",
      employee_id: "EMP-001",
    };

    storeAuthSession(mockUser, false);

    expect(getAuthToken()).toBe("mock-jwt-db-user-test-token-12345");
    const retrieved = getUserInfo();
    expect(retrieved?.username).toBe("admin");
    expect(retrieved?.roles).toEqual(["ADMIN"]);
  });

  it("clears auth session cleanly", () => {
    const mockUser: UserInfo = {
      token: "mock-jwt-db-user-test-token-12345",
      username: "admin",
      roles: ["ADMIN"],
    };

    storeAuthSession(mockUser, false);
    clearAuthSession();

    expect(getAuthToken()).toBeNull();
    expect(getUserInfo()).toBeNull();
  });

  it("evaluates admin roles correctly with hasRole", () => {
    const mockUser: UserInfo = {
      token: "mock-jwt-db-user-test-token-12345",
      username: "admin",
      roles: ["SUPER_ADMIN"],
    };

    storeAuthSession(mockUser, false);
    expect(hasRole("ADMIN")).toBe(true);
    expect(hasRole("WAREHOUSE_MANAGER")).toBe(true);
  });

  describe("formatToIST", () => {
    it("formats UTC timestamp strings to IST standards (UTC+5:30)", () => {
      // 04:31:47 UTC should become 10:01:47 am IST
      const result = formatToIST("2026-11-16T04:31:47.559407Z");
      expect(result).toMatch(/16\/11\/2026,\s*10:01:47\s*am/i);
    });

    it("formats naive UTC strings to IST standards without local drift", () => {
      const result = formatToIST("2026-11-16T04:31:47.559407");
      expect(result).toMatch(/16\/11\/2026,\s*10:01:47\s*am/i);
    });

    it("returns 'Never' for falsy or missing timestamps", () => {
      expect(formatToIST(null)).toBe("Never");
      expect(formatToIST(undefined)).toBe("Never");
      expect(formatToIST("")).toBe("Never");
    });
  });

  it.each(["SYSTEM_ADMIN", "SUPPLIER_ADMIN", "SUPPLIER_USER"])(
    "keeps %s out of protected routes during the transition",
    (role) => {
      const user = { token: "mock-jwt-db-user-test", username: "reserved", roles: [role, "ADMIN"] };
      storeAuthSession(user, false);
      expect(hasRole("ADMIN")).toBe(false);
      expect(getDefaultRouteForUser(user)).toBe("/login");
      expect(() => requireRouteAccess("/admin/audit")).toThrow();
      expect(() => requireRouteAccess("/inventory")).toThrow();
    },
  );

  it("routes a scoped Head Admin session to business administration", () => {
    const user = { token: "head-admin-db-test-token", username: "head", roles: ["HEAD_ADMIN"] };
    storeAuthSession(user, false);
    expect(hasRole("HEAD_ADMIN")).toBe(true);
    expect(hasRole("ADMIN")).toBe(false);
    expect(hasRole("SYSTEM_ADMIN")).toBe(false);
    expect(getDefaultRouteForUser(user)).toBe("/head-admin");
    for (const { tab } of headAdminPages) {
      expect(resolveHeadAdminTab(tab)).toBe(tab);
      expect(() => requireRouteAccess("/head-admin", `?tab=${tab}`)).not.toThrow();
    }
    expect(new Set(headAdminPages.map(({ tab }) => tab)).size).toBe(headAdminPages.length);
    expect(resolveHeadAdminTab("operations")).toBe("inbound");
    expect(() => requireRouteAccess("/admin/audit")).toThrow();
    expect(() => requireRouteAccess("/inventory")).toThrow();
    expect(getDefaultRouteForUser({ ...user, token: "mock-jwt-db-user-head" })).toBe("/login");
  });

  it("preserves the warehouse dashboard and route guard for existing staff", () => {
    const user = { token: "mock-jwt-db-user-test", username: "warehouse", roles: ["WAREHOUSE_MANAGER"] };
    storeAuthSession(user, false);
    expect(getDefaultRouteForUser(user)).toBe("/inventory?tab=dashboard");
    expect(() => requireRouteAccess("/inventory", "?tab=dashboard")).not.toThrow();
    expect(() => requireRouteAccess("/admin/users")).toThrow();
  });

  it.each([
    ["SITE_MANAGER", "ASSEMBLY_MANAGER", "/site-manager", "/site-engineer"],
    ["SITE_ENGINEER", "ASSEMBLY", "/site-engineer", "/site-manager"],
  ])("opens the %s workspace with existing Assembly grants", (accountRole, role, home, otherHome) => {
    const user: UserInfo = {
      token: "mock-jwt-db-user-site-test",
      username: "site",
      roles: [role],
      accountRole,
      page_permissions: { "/assembly-dashboard": "WRITE" },
    };
    storeAuthSession(user, false);
    expect(getDefaultRouteForUser(user)).toBe(home);
    expect(() => requireRouteAccess(home)).not.toThrow();
    expect(getAuthToken()).toBe(user.token);
    expect(() => requireRouteAccess("/assembly-dashboard")).not.toThrow();
    if (accountRole === "SITE_MANAGER") {
      expect(() => requireRouteAccess("/assembly/production")).not.toThrow();
    } else {
      expect(() => requireRouteAccess("/assembly/production")).toThrow();
    }
    expect(() => requireRouteAccess(otherHome)).toThrow();
  });

  it("limits managed supplier navigation to explicit page grants", () => {
    const user = {
      token: "supplier-team-db-test", username: "reader", roles: ["SUPPLIER"], supplierId: "organization",
      supplierRole: "SUPPLIER_USER", page_permissions: { "/supplier-materials": "READ" },
    } satisfies UserInfo;
    storeAuthSession(user, false);
    expect(getDefaultRouteForUser(user)).toBe("/supplier-materials");
    expect(() => requireRouteAccess("/supplier-materials")).not.toThrow();
    for (const path of ["/supplier/team", "/damage-claims", "/reports", "/admin", "/inventory", "/supplier/asns/new"]) {
      expect(() => requireRouteAccess(path)).toThrow();
    }
    storeAuthSession({ ...user, supplierRole: "SUPPLIER_ADMIN" }, false);
    expect(() => requireRouteAccess("/supplier/team")).not.toThrow();
  });

  it("routes a scoped System Admin into the workspace and denies operational pages", () => {
    const user = { token: "system-admin-db-test-token", username: "system", roles: ["SYSTEM_ADMIN"] };
    storeAuthSession(user, false);
    expect(getDefaultRouteForUser(user)).toBe("/admin");
    expect(hasRole("SYSTEM_ADMIN")).toBe(true);
    expect(hasRole("ADMIN")).toBe(false);
    expect(() => requireRouteAccess("/admin", "?tab=head-admins")).not.toThrow();
    for (const path of ["/admin/users", "/inventory", "/reports", "/assembly/production"]) {
      expect(() => requireRouteAccess(path)).toThrow();
    }
  });
  });
});
