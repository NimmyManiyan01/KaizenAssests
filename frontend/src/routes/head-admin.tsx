import { PreassemblyExceptionsPanel } from "@/components/wms/preassembly-inspection";
import { MaterialPackagesPanel } from "@/components/wms/material-packages-panel";
import { createFileRoute, Link, redirect } from "@tanstack/react-router";
import { useCallback, useEffect, useState } from "react";
import { ArrowUpRight, Boxes, ClipboardList, Factory, PackageCheck, RefreshCw, ShieldCheck, Truck, Users, Warehouse } from "lucide-react";
import { AppShell } from "@/components/wms/app-shell";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import hero from "@/assets/admin-dashboard-hero.png";
import { api } from "@/lib/api-client";
import { getDefaultRouteForUser, isHeadAdmin, requireAuth } from "@/lib/auth-utils";
import { AdminUsersPage } from "./admin_.users";
import { headAdminPages, resolveHeadAdminTab, type HeadAdminTab } from "@/lib/head-admin-navigation";
import { ReportsPage, type BusinessReportView } from "./reports";

const reportViews: Record<Exclude<HeadAdminTab, "dashboard" | "users">, BusinessReportView> = {
  tracking: {
    title: "DG & AE Tracking",
    description: "Search available material codes, stock batches, production orders and finished-goods records.",
    keys: ["stock", "putaways", "issues", "orders", "finished_goods"],
  },
  inbound: {
    title: "Inbound & Receiving",
    description: "Review inbound gate arrivals, shipment notices, dock allocations and goods receipts.",
    keys: ["receipts", "gate_entries", "asns", "docks"],
  },
  inventory: {
    title: "Warehouse & Inventory",
    description: "Review stock by batch, putaway, material requests, picks and issues.",
    keys: ["stock", "putaways", "material_requests", "picks", "pickup_batches", "issues"],
  },
  assembly: {
    title: "Projects & Assembly",
    description: "Review projects, project units, production orders and assembly requisitions.",
    keys: ["orders", "requisitions"],
  },
  quality: {
    title: "Quality Management",
    description: "Review recorded assembly inspections, goods receipt quality results and supplier damage claims.",
    keys: ["inspections", "receipts", "claims"],
    pending: "Intermediate QC depends on Prompt 3.",
  },
  dispatch: {
    title: "Finished Goods & Dispatch",
    description: "Review finished goods, supplier pickup requests and outbound dispatch records.",
    keys: ["finished_goods", "fg_requests", "dispatches", "gate_pickups"],
  },
  reports: {
    title: "Reports & Analytics",
    description: "Filter, inspect and export operational records across WareHub.",
    facility: true,
  },
};

export const Route = createFileRoute("/head-admin")({
  validateSearch: (search: Record<string, unknown>): { tab?: HeadAdminTab } => ({
    tab: search.tab == null ? undefined : resolveHeadAdminTab(search.tab),
  }),
  beforeLoad: () => {
    if (typeof window === "undefined") return;
    requireAuth();
    if (!isHeadAdmin()) throw redirect({ to: getDefaultRouteForUser() as "/admin" });
  },
  component: HeadAdminWorkspace,
});

function HeadAdminWorkspace() {
  const { tab } = Route.useSearch();
  const [mounted, setMounted] = useState(false);
  useEffect(() => { setMounted(true); }, []);
  if (!mounted) return null;
  switch (tab) {
    case "users": return <AdminUsersPage />;
    case "tracking": return <ReportsPage key={tab} view={reportViews[tab]}><MaterialPackagesPanel /></ReportsPage>;
    case "assembly": return <ReportsPage key={tab} view={reportViews[tab]}><AssemblyUnitOverview /></ReportsPage>;
    case "quality": return <ReportsPage key={tab} view={reportViews[tab]}><PreassemblyExceptionsPanel /></ReportsPage>;
    case "dashboard":
    case undefined: return <HeadAdminDashboard />;
    default: return <ReportsPage key={tab} view={reportViews[tab]} />;
  }
}

function AssemblyUnitOverview() {
  const [units, setUnits] = useState<Awaited<ReturnType<typeof api.getAdminAssemblyUnits>>>();
  const [projects, setProjects] = useState<any[]>();
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let active = true;
    void Promise.all([api.getAdminAssemblyUnits(), api.getSiteProjects()])
      .then(([rows, projectRows]) => { if (active) { setUnits(rows); setProjects(projectRows); } })
      .catch(() => { if (active) setFailed(true); });
    return () => { active = false; };
  }, []);
  return (
    <Card className="space-y-3 border-slate-200 p-5 shadow-sm">
      <h2 className="font-semibold">Projects and units · read only</h2>
      {failed ? <p role="alert" className="text-sm text-red-700">Unable to load project and unit records.</p>
        : !units || !projects ? <p role="status" className="text-sm text-muted-foreground">Loading project and unit records...</p>
        : <div className="space-y-4">
          {projects.length === 0 && <p className="text-sm text-muted-foreground">No projects have been created.</p>}
          {projects.map((project) => <article key={project.id} className="rounded-lg border p-4">
            <div className="flex flex-wrap justify-between gap-2"><div><h3 className="font-semibold">{project.code} · {project.name}</h3><p className="text-sm text-muted-foreground">{project.customer_name || "No customer set"} · {project.status} · {project.completion_percent}% actual assembly completion</p></div><span className="text-sm">{project.assembly_order_count} orders</span></div>
            <div className="mt-3 flex flex-wrap gap-2">{project.units.map((unit: any) => <span key={unit.id} className="rounded-full bg-blue-50 px-3 py-1 text-sm">{unit.code} · {unit.name} · {unit.status}</span>)}</div>
          </article>)}
          {units.filter((unit) => !projects.some((project) => project.units.some((linked: any) => linked.id === unit.id))).map((unit) => <span key={unit.id} className="rounded-full bg-amber-50 px-3 py-1 text-sm">Unlinked historical unit: {unit.code} · {unit.name}</span>)}
        </div>}
    </Card>
  );
}

type Overview = {
  users: { active: number };
  operations: Record<string, number>;
};

const workspaces = headAdminPages.filter(({ tab }) => tab !== "dashboard");

const metrics = [
  { key: "active_staff", label: "Active operational users", icon: Users, tone: "bg-blue-50 text-blue-700" },
  { key: "materials", label: "Material records", icon: Boxes, tone: "bg-blue-50 text-blue-700" },
  { key: "asns", label: "Advance shipment notices", icon: ClipboardList, tone: "bg-sky-50 text-sky-700" },
  { key: "gate_entries", label: "Gate entries", icon: Truck, tone: "bg-amber-50 text-amber-700" },
  { key: "docks", label: "Active docks", icon: Warehouse, tone: "bg-blue-50 text-blue-700" },
  { key: "grns", label: "Goods receipts", icon: PackageCheck, tone: "bg-emerald-50 text-emerald-700" },
  { key: "quality_inspections", label: "Assembly inspections", icon: ShieldCheck, tone: "bg-emerald-50 text-emerald-700" },
  { key: "inventory_balances", label: "Inventory balances", icon: Boxes, tone: "bg-blue-50 text-blue-700" },
  { key: "putaway_tasks", label: "Putaway tasks", icon: Warehouse, tone: "bg-violet-50 text-violet-700" },
  { key: "assembly_orders", label: "Assembly orders", icon: Factory, tone: "bg-violet-50 text-violet-700" },
  { key: "assembly_units", label: "Assembly units", icon: Factory, tone: "bg-sky-50 text-sky-700" },
  { key: "finished_goods", label: "Finished goods records", icon: PackageCheck, tone: "bg-emerald-50 text-emerald-700" },
  { key: "dispatch_orders", label: "Dispatch orders", icon: Truck, tone: "bg-amber-50 text-amber-700" },
];

function HeadAdminDashboard() {
  const [data, setData] = useState<Overview | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      setData(await api.getAdminOverview());
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unable to load facility data.");
    } finally {
      setLoading(false);
    }
  }, []);
  useEffect(() => { void load(); }, [load]);

  return <AppShell>
    <div className="admin-dashboard-content space-y-6">
      <section className="relative overflow-hidden rounded-2xl border border-white/70 bg-slate-100 shadow-sm">
        <div aria-hidden="true" className="absolute inset-0">
          <img src={hero} alt="" className="h-full w-full object-cover brightness-[.82] contrast-[1.18] saturate-[1.08]" />
          <div className="absolute inset-0 bg-gradient-to-r from-white/65 via-white/20 to-transparent" />
        </div>
        <div className="relative flex min-h-[270px] flex-wrap items-center justify-between gap-5 p-5 sm:p-8">
          <div className="dashboard-title-card max-w-2xl">
            <div className="mb-3 inline-flex items-center gap-2 rounded-full border border-white/50 bg-blue-700/80 px-3 py-1 text-xs font-semibold uppercase tracking-wide text-white">
              <Warehouse className="size-4" /> Business administration
            </div>
            <h1 className="text-3xl font-bold tracking-tight text-slate-900 sm:text-4xl">Head Admin Dashboard</h1>
            <p className="mt-2 text-sm leading-6 text-slate-800 sm:text-base">Review facility metrics and manage operational staff.</p>
          </div>
          <div className="admin-dashboard-actions flex flex-wrap gap-2">
            <Button variant="outline" aria-label="Refresh facility data" onClick={() => void load()} disabled={loading}>
              <RefreshCw className={loading ? "animate-spin" : undefined} />
            </Button>
            <Button asChild><Link to="/head-admin" search={{ tab: "users" }}><Users /> Manage operational users</Link></Button>
          </div>
        </div>
      </section>
      {error && <p role="alert" className="rounded-lg border border-red-200 bg-red-50 p-4 text-sm text-red-700">{error}</p>}
      <section aria-label="Facility metrics" aria-busy={loading} className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        {metrics.map(({ key, label, icon: Icon, tone }) => {
          const value = key === "active_staff" ? data?.users.active : data?.operations[key];
          return <Card key={key} className="flex items-center justify-between gap-3 border-slate-200 p-4 shadow-sm">
            <div><p className="text-sm font-medium text-slate-600">{label}</p><p className="mt-1 text-2xl font-bold text-slate-900">{value?.toLocaleString() ?? "—"}</p></div>
            <span className={`rounded-lg p-2.5 ${tone}`}><Icon className="size-4" /></span>
          </Card>;
        })}
      </section>
      <section className="space-y-3 rounded-2xl border border-white/70 bg-white/40 p-4 shadow-sm sm:p-5">
        <h2 className="text-lg font-semibold text-slate-900">Business workspaces</h2>
        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
          {workspaces.map(({ tab, label, icon: Icon }) =>
            <Card key={label} className="flex flex-col border-slate-200 bg-white/80 p-4 shadow-sm">
              <span className="mb-2 w-fit rounded-lg bg-blue-50 p-2 text-blue-700"><Icon className="size-4" /></span>
              <h3 className="mb-3 flex-1 font-semibold">{label}</h3>
              <Button asChild size="sm" variant="outline" className="justify-between">
                <Link to="/head-admin" search={{ tab }} aria-label={`Open ${label}`}>Open workspace <ArrowUpRight /></Link>
              </Button>
            </Card>,
          )}
        </div>
      </section>
    </div>
  </AppShell>;
}
