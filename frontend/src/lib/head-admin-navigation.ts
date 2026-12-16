import { BarChart3, Boxes, Factory, LayoutDashboard, PackageCheck, QrCode, ShieldCheck, Truck, Users } from "lucide-react";

export const headAdminPages = [
  { tab: "dashboard", label: "Dashboard", icon: LayoutDashboard },
  { tab: "users", label: "User Management", icon: Users },
  { tab: "tracking", label: "DG & AE Tracking", icon: QrCode },
  { tab: "inbound", label: "Inbound & Receiving", icon: Truck },
  { tab: "inventory", label: "Warehouse & Inventory", icon: Boxes },
  { tab: "assembly", label: "Projects & Assembly", icon: Factory },
  { tab: "quality", label: "Quality Management", icon: ShieldCheck },
  { tab: "dispatch", label: "Finished Goods & Dispatch", icon: PackageCheck },
  { tab: "reports", label: "Reports & Analytics", icon: BarChart3 },
] as const;

export type HeadAdminTab = (typeof headAdminPages)[number]["tab"];

export function resolveHeadAdminTab(tab: unknown): HeadAdminTab {
  if (tab === "operations") return "inbound";
  return headAdminPages.find((page) => page.tab === tab)?.tab ?? "dashboard";
}
