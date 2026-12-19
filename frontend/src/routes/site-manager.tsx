import { createFileRoute, Link } from "@tanstack/react-router";
import { useCallback, useEffect, useState } from "react";
import { Activity, ArrowRight, Boxes, BriefcaseBusiness, Factory, Plus, Users } from "lucide-react";
import { AppShell } from "@/components/wms/app-shell";
import { AssemblyDashboardOverview, AssemblyDashboardRefresh, useAssemblyDashboard } from "@/components/wms/assembly-dashboard-overview";
import { AssemblyProductionStatus } from "@/components/wms/assembly-production-status";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { StatCard } from "@/components/wms/primitives";
import { requireRouteAccess } from "@/lib/auth-utils";
import { api } from "@/lib/api-client";
import { formatIstDateTime } from "@/lib/ist-date-time";

export const Route = createFileRoute("/site-manager")({
  beforeLoad: () => requireRouteAccess("/site-manager"),
  component: SiteManagerDashboard,
});

type Project = {
  id: string;
  code: string;
  name: string;
  status: string;
  created_at?: string;
  unit_count: number;
  assembly_order_count: number;
  completion_percent: number | null;
};
type Unit = { project?: { code: string; name: string } | null; engineers: { id: string }[] };
type Engineer = { status: string };

const actions = [
  { label: "Create Project", to: "/site-manager/projects", icon: BriefcaseBusiness },
  { label: "Create Assembly Unit", to: "/site-manager/units", icon: Boxes },
  { label: "Create Site Engineer", to: "/site-manager/engineers", icon: Users },
  { label: "Manage Assignments", to: "/site-manager/assignments", icon: Activity },
] as const;

function SiteManagerDashboard() {
  const dashboard = useAssemblyDashboard();
  const [projects, setProjects] = useState<Project[] | null>(null);
  const [units, setUnits] = useState<Unit[] | null>(null);
  const [engineers, setEngineers] = useState<Engineer[] | null>(null);
  const [loading, setLoading] = useState(true);

  const loadManagement = useCallback(async () => {
    setLoading(true);
    const [projectsResult, unitsResult, engineersResult] = await Promise.allSettled([
      api.getSiteProjects(), api.getSiteUnits(), api.getSiteEngineers(),
    ]);
    setProjects(projectsResult.status === "fulfilled" ? projectsResult.value : null);
    setUnits(unitsResult.status === "fulfilled" ? unitsResult.value : null);
    setEngineers(engineersResult.status === "fulfilled" ? engineersResult.value : null);
    setLoading(false);
  }, []);

  useEffect(() => { void loadManagement(); }, [loadManagement]);

  const activeEngineers = engineers?.filter((engineer) => engineer.status === "ACTIVE");
  const assigned = units?.filter((unit) => unit.engineers?.length).length;
  const legacyUnits = units?.filter((unit) => !unit.project).length;
  const projectStatuses = new Map<string, number>();
  for (const project of projects ?? []) {
    projectStatuses.set(project.status, (projectStatuses.get(project.status) ?? 0) + 1);
  }
  const metrics = [
    { label: "Total projects", value: projects?.length, icon: BriefcaseBusiness, tone: "primary", to: "/site-manager/projects" },
    { label: "Active projects", value: projects && (projectStatuses.get("ACTIVE") ?? 0), icon: Factory, tone: "teal", to: "/site-manager/projects",
      delta: projects ? `${projectStatuses.get("COMPLETED") ?? 0} completed` : undefined },
    { label: "Assembly units", value: units?.length, icon: Boxes, tone: "warning", to: "/site-manager/units",
      delta: units && assigned !== undefined ? `${assigned} assigned · ${units.length - assigned} unassigned` : undefined },
    { label: "Active Site Engineers", value: activeEngineers?.length, icon: Users, tone: "success", to: "/site-manager/engineers",
      delta: engineers ? `${engineers.length} total accounts` : undefined },
  ] as const;
  const recentProjects = [...(projects ?? [])]
    .sort((a, b) => (Date.parse(b.created_at ?? "") || 0) - (Date.parse(a.created_at ?? "") || 0))
    .slice(0, 6);
  const activities = dashboard.data?.recent_activity;
  const pendingRequests = dashboard.requests?.filter((request) =>
    ["PENDING", "SUBMITTED", "REQUESTED", "AWAITING_APPROVAL", "PENDING_WAREHOUSE_APPROVAL"].includes(String(request.status ?? "").toUpperCase()),
  ).length;

  return (
    <AppShell
      title="Site Manager Dashboard"
      subtitle="Monitor production, quality, and finished goods across all projects and units."
      actions={
        <>
          <AssemblyDashboardRefresh busy={loading || dashboard.loading || dashboard.refreshing} onRefresh={() => {
            void loadManagement();
            void dashboard.refresh();
          }} />
          <Button asChild><Link to="/site-manager/projects"><Plus className="size-4" /> Manage projects</Link></Button>
        </>
      }
    >
      <div className="space-y-6">
        <AssemblyDashboardOverview dashboard={dashboard} />
        <AssemblyProductionStatus data={dashboard.data} loading={dashboard.loading} readOnly />

        <section className="space-y-4" aria-busy={loading}>
          <h2 className="text-xl font-bold">Site management</h2>
          {!loading && (!projects || !units || !engineers) && (
            <p role="alert" className="rounded-xl border border-destructive/25 bg-destructive/5 p-4 text-sm text-destructive">
              Some project, unit, or engineer records could not be loaded. Use Refresh dashboard to retry.
            </p>
          )}
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
            {metrics.map(({ value, ...metric }) => (
              <StatCard key={metric.label} {...metric} value={value?.toLocaleString() ?? (loading ? "…" : "Unavailable")} showArrow />
            ))}
          </div>
          {!!legacyUnits && (
            <p className="text-sm text-muted-foreground">{legacyUnits} legacy {legacyUnits === 1 ? "unit has" : "units have"} no project association.</p>
          )}
          <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
            {actions.map(({ label, to, icon: Icon }) => (
              <Button key={to} variant="outline" asChild className="h-auto justify-start px-4 py-3">
                <Link to={to}><Icon className="size-4 text-primary" />{label}<ArrowRight className="ml-auto size-4" /></Link>
              </Button>
            ))}
          </div>
        </section>

        <section className="grid gap-5 lg:grid-cols-[minmax(0,2fr)_minmax(0,1fr)]">
          <article className="min-w-0 rounded-2xl border border-border/70 bg-card p-5 shadow-soft">
            <div className="flex flex-wrap items-center justify-between gap-2 border-b pb-4">
              <h2 className="text-base font-bold">Recent projects</h2>
              <Link to="/site-manager/projects" className="inline-flex items-center gap-1 text-xs font-semibold text-primary hover:underline">
                View projects <ArrowRight className="size-4" />
              </Link>
            </div>
            {recentProjects.length ? (
              <div className="overflow-x-auto">
                <table className="w-full min-w-[500px] text-left text-sm">
                  <thead className="border-b text-xs uppercase text-muted-foreground">
                    <tr>{["Project", "Status", "Units", "Orders", "Completion"].map((column) => <th key={column} scope="col" className="px-3 py-3">{column}</th>)}</tr>
                  </thead>
                  <tbody className="divide-y">
                    {recentProjects.map((project) => (
                      <tr key={project.id}>
                        <td className="px-3 py-3"><p className="font-semibold">{project.name}</p><p className="font-mono text-xs text-muted-foreground">{project.code}</p></td>
                        <td className="px-3 py-3"><Badge variant="outline">{project.status.replaceAll("_", " ")}</Badge></td>
                        <td className="px-3 py-3">{project.unit_count}</td>
                        <td className="px-3 py-3">{project.assembly_order_count}</td>
                        <td className="px-3 py-3 tabular-nums">
                          {project.completion_percent == null ? "—" : (
                            <div className="flex items-center gap-2">
                              <div className="h-1.5 w-14 shrink-0 rounded-full bg-muted" aria-hidden="true">
                                <div className="h-full rounded-full bg-primary" style={{ width: `${Math.max(0, Math.min(100, project.completion_percent))}%` }} />
                              </div>
                              {project.completion_percent}%
                            </div>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <p className="py-8 text-center text-sm text-muted-foreground">{loading ? "Loading projects…" : projects ? "No projects have been created." : "Projects are unavailable."}</p>
            )}
          </article>
          <article className="rounded-2xl border border-border/70 bg-card p-5 shadow-soft">
            <h2 className="border-b pb-4 text-base font-bold">Project status</h2>
            {projects?.length ? (
              <ul className="space-y-4 pt-4">
                {[...projectStatuses].map(([status, count]) => (
                  <li key={status}>
                    <div className="mb-1 flex justify-between text-sm"><span>{status.replaceAll("_", " ")}</span><strong>{count}</strong></div>
                    <div className="h-2 rounded-full bg-muted" aria-hidden="true">
                      <div className="h-full rounded-full bg-primary" style={{ width: `${count / projects.length * 100}%` }} />
                    </div>
                  </li>
                ))}
              </ul>
            ) : <p className="pt-4 text-sm text-muted-foreground">{loading ? "Loading project status…" : projects ? "No project statuses to show." : "Project status is unavailable."}</p>}
          </article>
        </section>

        <section className="grid gap-5 lg:grid-cols-2">
          <article className="rounded-2xl border border-border/70 bg-card p-5 shadow-soft">
            <h2 className="border-b pb-4 text-base font-bold">Operational summary</h2>
            <dl className="divide-y text-sm">
              {[
                ["Pending material requests", pendingRequests],
                ["Completed today", dashboard.data?.kpis.completed_today],
                ["Units produced", dashboard.goods?.total_produced],
                ["Finished goods dispatched", dashboard.goods?.dispatched],
              ].map(([label, value]) => (
                <div key={label} className="flex justify-between gap-3 py-3"><dt>{label}</dt><dd className="font-semibold">{value ?? (dashboard.loading ? "…" : "Unavailable")}</dd></div>
              ))}
            </dl>
          </article>
          <article className="rounded-2xl border border-border/70 bg-card p-5 shadow-soft">
            <h2 className="flex items-center gap-2 border-b pb-4 text-base font-bold"><Activity className="size-4 text-primary" />Recent activity</h2>
            {activities?.length ? (
              <ul className="divide-y">
                {activities.slice(0, 5).map((item) => (
                  <li key={item.id} className="py-3 text-sm">
                    <p className="font-medium">{item.description || item.action}</p>
                    <p className="text-xs text-muted-foreground">{[item.user, item.timestamp && formatIstDateTime(item.timestamp)].filter(Boolean).join(" · ")}</p>
                  </li>
                ))}
              </ul>
            ) : <p className="pt-4 text-sm text-muted-foreground">{dashboard.loading ? "Loading activity…" : activities ? "No recent operational activity." : "Activity is unavailable."}</p>}
          </article>
        </section>
      </div>
    </AppShell>
  );
}
