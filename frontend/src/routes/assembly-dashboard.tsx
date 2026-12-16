import { formatIstDate, parseWareHubDate } from "@/lib/ist-date-time";
import { createFileRoute, Link, useNavigate } from "@tanstack/react-router";
import { useMemo, useState } from "react";
import { AssemblyWorkflowHelp } from "@/components/wms/assembly-toolbox";
import { AppShell } from "@/components/wms/app-shell";
import { AssemblyDashboardOverview, useAssemblyDashboard } from "@/components/wms/assembly-dashboard-overview";
import { AssemblyProductionStatus } from "@/components/wms/assembly-production-status";
import { requireRole } from "@/lib/auth-utils";
import { useSiteAccountRole } from "@/lib/site-operation-filters";
import {
  type AssemblyAttentionItem,
  type AssemblyActivityItem,
} from "@/lib/api-client";
import {
  ArrowRight,
  CheckCircle2,
  Clock,
  Plus,
  RefreshCw,
  ShieldAlert,
} from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

export const Route = createFileRoute("/assembly-dashboard")({
  beforeLoad: () => requireRole(["ASSEMBLY_MANAGER", "ASSEMBLY", "ADMIN", "SUPERUSER"]),
  head: () => ({ meta: [{ title: "Assembly Dashboard · WareHub" }] }),
  component: AssemblyDashboard,
});

function formatRelativeTime(dateStr: string | null | undefined): string {
  if (!dateStr) return "";
  try {
    const d = parseWareHubDate(dateStr);
    const now = new Date();
    const diffMs = now.getTime() - d.getTime();
    const diffMins = Math.floor(diffMs / (1000 * 60));
    if (diffMins < 1) return "Just now";
    if (diffMins < 60) return `${diffMins}m ago`;
    const diffHours = Math.floor(diffMins / 60);
    if (diffHours < 24) return `${diffHours}h ago`;
    const diffDays = Math.floor(diffHours / 24);
    if (diffDays < 7) return `${diffDays}d ago`;
    return formatIstDate(d, { month: "short", day: "numeric" });
  } catch {
    return "";
  }
}

function AssemblyDashboard() {
  const readOnly = useSiteAccountRole() === "SITE_MANAGER";
  const navigate = useNavigate();
  const dashboard = useAssemblyDashboard();
  const { data, loading } = dashboard;
  const [showMoreActivity, setShowMoreActivity] = useState(false);
  const [alertsOnlyShortages, setAlertsOnlyShortages] = useState(false);

  const filteredAlerts = useMemo(() => {
    if (!data?.needs_attention) return [];
    if (!alertsOnlyShortages) return data.needs_attention;
    return data.needs_attention.filter((item) => item.type.toLowerCase().includes("shortage"));
  }, [data?.needs_attention, alertsOnlyShortages]);

  return (
    <AppShell
      title="Assembly Dashboard"
      subtitle="Operational monitoring, production tracking & quality status"
      actions={
        <div className="flex flex-wrap items-center gap-2.5">
          <AssemblyWorkflowHelp />
          <Button
            size="sm"
            onClick={() => navigate({ to: "/assembly/material-requests" })}
            className="rounded-xl text-xs gap-1.5 font-semibold shadow-soft"
          >
            <Plus className="size-3.5" />
            {readOnly ? "View Material Requests" : "New Material Request"}
          </Button>
        </div>
      }
    >
      <div className="space-y-6">
        <AssemblyDashboardOverview dashboard={dashboard} />
        {(loading || data) && (
          <>
            {/* Main Grid: Active Orders & Right Sidebars */}
            <div className="grid grid-cols-1 gap-5">
              {/* Active Work Orders (2 Cols) */}
              <div className="min-w-0 space-y-4">
                <AssemblyProductionStatus data={data} loading={loading} readOnly={readOnly} />
              </div>

              {/* Attention and activity remain secondary to the production queue. */}
              <div className="grid min-w-0 grid-cols-1 items-start gap-5 lg:grid-cols-2">
                {/* Needs Attention Card */}
                <div className="rounded-2xl border border-border/70 bg-card p-5 shadow-soft">
                  <div className="flex items-center justify-between pb-3 border-b border-border/60">
                    <div className="flex items-center gap-2">
                      <div className="grid size-7 place-items-center rounded-lg bg-amber-500/15 text-amber-600 dark:text-amber-400">
                        <ShieldAlert className="size-4" />
                      </div>
                      <div>
                        <h2 className="text-sm font-bold text-foreground">Needs Attention</h2>
                        <p className="text-[11px] text-muted-foreground">
                          Actionable bottlenecks & shortages
                        </p>
                      </div>
                    </div>
                    {data?.needs_attention && data.needs_attention.length > 0 && (
                      <Badge
                        variant="outline"
                        className="text-xs font-bold border-amber-500/40 text-amber-600 dark:text-amber-400 bg-amber-500/10"
                      >
                        {data.needs_attention.length} Alert
                        {data.needs_attention.length > 1 ? "s" : ""}
                      </Badge>
                    )}
                  </div>

                  {/* Filter toggle if alerts exist */}
                  {data?.needs_attention && data.needs_attention.length > 0 && (
                    <div className="mt-3 flex items-center justify-between text-xs">
                      <span className="text-muted-foreground font-medium">Production alerts</span>
                      <button
                        aria-pressed={alertsOnlyShortages}
                        onClick={() => setAlertsOnlyShortages(!alertsOnlyShortages)}
                        className={cn(
                          "text-[11px] font-semibold px-2 py-0.5 rounded-md border transition-colors",
                          alertsOnlyShortages
                            ? "bg-rose-500/15 text-rose-600 border-rose-500/30"
                            : "bg-muted text-muted-foreground border-border/60 hover:text-foreground",
                        )}
                      >
                        {alertsOnlyShortages ? "Showing Shortages" : "Show Shortages Only"}
                      </button>
                    </div>
                  )}

                  {/* Alert Items List with Scroll */}
                  <div className="mt-3.5 space-y-2.5 max-h-[380px] overflow-y-auto pr-1">
                    {loading ? (
                      <div className="py-8 text-center text-xs text-muted-foreground">
                        Checking conditions...
                      </div>
                    ) : filteredAlerts.length === 0 ? (
                      <div className="py-8 text-center">
                        <div className="grid size-10 place-items-center rounded-full bg-emerald-500/15 text-emerald-600 dark:text-emerald-400 mx-auto mb-2">
                          <CheckCircle2 className="size-5" />
                        </div>
                        <p className="text-xs font-bold text-foreground">
                          {alertsOnlyShortages ? "No shortage alerts" : "No attention items"}
                        </p>
                        <p className="text-[11px] text-muted-foreground mt-0.5">
                          {alertsOnlyShortages
                            ? "No shortages in the latest response. Other alerts may still need attention."
                            : "No alerts in the latest dashboard response."}
                        </p>
                      </div>
                    ) : (
                      filteredAlerts.map((item: AssemblyAttentionItem) => {
                        const isShortage = item.type.toLowerCase().includes("shortage");

                        return (
                          <div
                            key={item.id}
                            className={cn(
                              "rounded-xl border p-3.5 space-y-2 text-xs transition-all",
                              isShortage
                                ? "border-rose-500/30 bg-rose-500/5 hover:border-rose-500/50"
                                : "border-amber-500/30 bg-amber-500/5 hover:border-amber-500/50",
                            )}
                          >
                            <div className="flex items-center justify-between">
                              <span className="font-bold text-foreground font-mono text-[11px]">
                                {item.order_number}
                              </span>
                              <span
                                className={cn(
                                  "text-[10px] font-bold px-2 py-0.5 rounded-full border",
                                  isShortage
                                    ? "bg-rose-500/15 text-rose-600 dark:text-rose-400 border-rose-500/30"
                                    : "bg-amber-500/15 text-amber-600 dark:text-amber-400 border-amber-500/30",
                                )}
                              >
                                {item.type}
                              </span>
                            </div>

                            {item.item_name && (
                              <div className="font-semibold text-foreground text-xs">
                                {item.item_name}
                              </div>
                            )}

                            {item.required !== undefined &&
                            item.available !== undefined &&
                            item.shortage !== undefined ? (
                              <div className="grid grid-cols-3 gap-1 pt-1.5 pb-0.5 text-[11px] border-t border-border/40">
                                <div>
                                  <span className="text-muted-foreground">Req:</span>{" "}
                                  <span className="font-bold text-foreground">
                                    {item.required} {item.uom}
                                  </span>
                                </div>
                                <div>
                                  <span className="text-muted-foreground">Avail:</span>{" "}
                                  <span className="font-bold text-foreground">
                                    {item.available} {item.uom}
                                  </span>
                                </div>
                                <div className="text-rose-600 dark:text-rose-400 font-bold">
                                  Short: {item.shortage} {item.uom}
                                </div>
                              </div>
                            ) : (
                              <p className="text-[11px] text-muted-foreground leading-relaxed">
                                {item.message}
                              </p>
                            )}

                            {/* Quick Action Button right on the alert card */}
                            <div className="pt-1 flex items-center justify-end">
                              <Button
                                variant="ghost"
                                size="sm"
                                className="h-6 px-2 text-[11px] font-semibold text-primary hover:text-primary gap-1"
                                onClick={() => navigate({ to: "/assembly/material-requests" })}
                              >
                                {isShortage && !readOnly ? "Request Material" : "View Requisitions"}
                                <ArrowRight className="size-3" />
                              </Button>
                            </div>
                          </div>
                        );
                      })
                    )}
                  </div>
                </div>

                {/* Recent Activity Feed */}
                <div className="rounded-2xl border border-border/70 bg-card p-5 shadow-soft">
                  <div className="flex items-center justify-between pb-3 border-b border-border/60">
                    <div className="flex items-center gap-2">
                      <div className="grid size-7 place-items-center rounded-lg bg-primary/15 text-primary">
                        <Clock className="size-4" />
                      </div>
                      <div>
                        <h2 className="text-sm font-bold text-foreground">
                          Recent Assembly Activity
                        </h2>
                        <p className="text-[11px] text-muted-foreground">
                          Chronological audit & assembly log
                        </p>
                      </div>
                    </div>
                  </div>

                  <div className="mt-4 space-y-3">
                    {loading ? (
                      <div className="py-6 text-center text-xs text-muted-foreground">
                        Loading activity log...
                      </div>
                    ) : !data?.recent_activity || data.recent_activity.length === 0 ? (
                      <div className="py-6 text-center text-xs text-muted-foreground">
                        No recent activity recorded yet.
                      </div>
                    ) : (
                      <div
                        id="recent-assembly-activity-list"
                        className="relative pl-4 border-l-2 border-border/60 space-y-4 ml-2"
                      >
                        {data.recent_activity
                          .slice(0, showMoreActivity ? undefined : 3)
                          .map((act: AssemblyActivityItem) => (
                            <div key={act.id} className="relative group text-xs">
                              {/* Node circle */}
                              <div className="absolute -left-[21px] top-1 size-2.5 rounded-full bg-primary border-2 border-card" />
                              <div className="space-y-0.5">
                                <div className="flex items-center justify-between gap-1">
                                  <span className="font-semibold text-foreground text-xs">
                                    {act.action}
                                  </span>
                                  <span className="text-[10px] text-muted-foreground whitespace-nowrap">
                                    {formatRelativeTime(act.timestamp)}
                                  </span>
                                </div>
                                <p className="text-[11px] text-muted-foreground leading-relaxed">
                                  {act.description}
                                </p>
                                <div className="text-[10px] text-muted-foreground/75 font-mono">
                                  By {act.user} • {ordNumOnly(act.order_number)}
                                </div>
                              </div>
                            </div>
                          ))}
                      </div>
                    )}
                    {!loading && (data?.recent_activity?.length || 0) > 3 && (
                      <div className="border-t border-border/60 pt-3 text-right">
                        <Button
                          variant="outline"
                          size="sm"
                          className="rounded-xl text-xs"
                          aria-expanded={showMoreActivity}
                          aria-controls="recent-assembly-activity-list"
                          onClick={() => setShowMoreActivity((value) => !value)}
                        >
                          {showMoreActivity
                            ? "Show Less"
                            : "More"}
                        </Button>
                      </div>
                    )}
                  </div>
                </div>
              </div>
            </div>
          </>
        )}
      </div>
    </AppShell>
  );
}

function ordNumOnly(str: string | null | undefined): string {
  if (!str) return "";
  return str.trim();
}
