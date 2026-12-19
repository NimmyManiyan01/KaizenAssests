import { createFileRoute, Link } from "@tanstack/react-router";
import { useCallback, useEffect, useState } from "react";
import { ArrowRight, Boxes, BriefcaseBusiness, ClipboardList, Plus } from "lucide-react";
import { AppShell } from "@/components/wms/app-shell";
import { AssemblyDashboardOverview, AssemblyDashboardRefresh, useAssemblyDashboard } from "@/components/wms/assembly-dashboard-overview";
import { AssemblyProductionStatus } from "@/components/wms/assembly-production-status";
import { AssemblyWorkflowHelp } from "@/components/wms/assembly-toolbox";
import { StatCard } from "@/components/wms/primitives";
import { Button } from "@/components/ui/button";
import { requireRouteAccess } from "@/lib/auth-utils";
import { api } from "@/lib/api-client";

export const Route = createFileRoute("/site-engineer")({
  beforeLoad: () => requireRouteAccess("/site-engineer"),
  component: SiteEngineerWorkspace,
});

type AssignedUnit = {
  id: string;
  code: string;
  name: string;
  project: { id: string; code: string; name: string } | null;
};

type Workspace = {
  units: AssignedUnit[];
  project_count: number;
  assembly_order_count: number;
};

function SiteEngineerWorkspace() {
  const dashboard = useAssemblyDashboard();
  const [workspace, setWorkspace] = useState<Workspace | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      setWorkspace(await api.getMySiteWorkspace());
    } catch (error) {
      setWorkspace(null);
      setError(error instanceof Error ? error.message : "Could not load your assignments.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  const projects = new Map<string, AssignedUnit[]>();
  for (const unit of workspace?.units ?? []) {
    const key = unit.project?.id ?? unit.project?.code ?? `unit:${unit.id}`;
    const units = projects.get(key) ?? [];
    units.push(unit);
    projects.set(key, units);
  }
  const metrics = [
    { label: "Assigned projects", value: workspace?.project_count, icon: BriefcaseBusiness, tone: "primary" },
    { label: "Assigned units", value: workspace?.units.length, icon: Boxes, tone: "teal" },
    { label: "Assembly orders", value: workspace?.assembly_order_count, icon: ClipboardList, tone: "violet" },
  ] as const;

  return (
    <AppShell
      title="Site Engineer Workspace"
      subtitle="Track material requests, production, and quality for your assigned units."
      actions={
        <>
          <AssemblyDashboardRefresh busy={loading || dashboard.loading || dashboard.refreshing} onRefresh={() => {
            void load();
            void dashboard.refresh();
          }} />
          <AssemblyWorkflowHelp />
          <Button asChild><Link to="/assembly/material-requests"><Plus className="size-4" /> Material Requests</Link></Button>
        </>
      }
    >
      <div className="space-y-6" aria-busy={loading}>
        <AssemblyDashboardOverview dashboard={dashboard} />
        <AssemblyProductionStatus data={dashboard.data} loading={dashboard.loading} readOnly={false} />

        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {metrics.map(({ label, value, icon, tone }) => (
            <StatCard key={label} label={label} value={value?.toLocaleString() ?? (loading ? "…" : "Unavailable")} icon={icon} tone={tone} />
          ))}
        </div>

        <section className="rounded-2xl border border-border/70 bg-card p-4 shadow-soft sm:p-6">
          <h2 className="text-xl font-semibold text-foreground">My assignments</h2>
          {error && <p role="alert" className="mt-4 rounded-xl border border-destructive/25 bg-destructive/5 p-4 text-sm text-destructive">{error}</p>}
          {loading && !workspace && <p className="mt-4 text-sm text-muted-foreground">Loading assignments…</p>}
          {workspace && projects.size === 0 && (
            <div className="mt-4 rounded-xl border border-dashed p-8 text-center">
              <p className="font-medium">No active units assigned</p>
              <p className="mt-1 text-sm text-muted-foreground">Contact your Site Manager to request an assignment.</p>
            </div>
          )}
          {projects.size > 0 && (
            <div className="mt-4 grid gap-4 lg:grid-cols-2">
              {Array.from(projects, ([key, units]) => {
                const project = units[0]?.project;
                return (
                  <article key={key} className="overflow-hidden rounded-xl border border-border bg-background">
                    <header className="flex items-center gap-3 border-b border-border bg-primary/5 p-4">
                      <span className="grid size-10 shrink-0 place-items-center rounded-xl bg-primary-soft text-primary">
                        <BriefcaseBusiness className="size-5" aria-hidden="true" />
                      </span>
                      <div className="min-w-0">
                        {project?.code && <p className="text-xs font-semibold text-primary">{project.code}</p>}
                        <h3 className="break-words font-semibold">{project?.name || "Unlinked legacy unit"}</h3>
                      </div>
                    </header>
                    <ul className="divide-y divide-border px-4" aria-label="Assigned units">
                      {units.map((unit) => (
                        <li key={unit.id} className="flex items-center gap-3 py-3">
                          <Boxes className="size-4 shrink-0 text-teal" aria-hidden="true" />
                          <span className="min-w-0 flex-1 break-words text-sm font-medium">{unit.name}</span>
                          <span className="text-xs font-semibold text-muted-foreground">{unit.code}</span>
                        </li>
                      ))}
                    </ul>
                  </article>
                );
              })}
            </div>
          )}
          {projects.size > 0 && (
            <div className="mt-5 flex justify-end">
              <Button asChild>
                <Link to="/assembly-dashboard">Open assembly workspace <ArrowRight className="size-4" aria-hidden="true" /></Link>
              </Button>
            </div>
          )}
        </section>
      </div>
    </AppShell>
  );
}
