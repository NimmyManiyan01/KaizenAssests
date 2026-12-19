import { displayAssemblyMaterial, matchesMaterialDisplay } from "@/lib/material-code-display";
import { Link, useNavigate } from "@tanstack/react-router";
import { useEffect, useMemo, useState } from "react";
import { ArrowRight, Calendar, Layers, PlusCircle, RefreshCw, Search, X } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import type { AssemblyDashboardResponse, AssemblyOrder } from "@/lib/api-client";
import { formatIstDate, parseWareHubDate } from "@/lib/ist-date-time";
import { cn } from "@/lib/utils";

function formatStatus(status: string) {
  const map: Record<string, string> = {
    REJECTED: "Request Rejected",
    MATERIAL_PENDING: "Material Pending",
    MATERIAL_ISSUED: "Awaiting Receipt",
    MATERIAL_READY: "Ready for Production",
    IN_PRODUCTION: "In Production",
    QC_PENDING: "QC Pending",
    COMPLETED: "Completed",
    PLANNED: "Planned",
    REWORK: "Rework Required",
    REWORK_REQUIRED: "Rework Required",
    QC_FAILED: "QC Failed",
    READY_FOR_DISPATCH: "Ready for Dispatch",
  };
  return map[status.toUpperCase()] || status.replace(/_/g, " ");
}

function getStatusBadge(status: string) {
  const s = (status || "").toUpperCase();
  const label = formatStatus(status);

  if (s === "COMPLETED" || s === "READY_FOR_DISPATCH" || s === "PACKED") {
    return (
      <span className="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-xs font-semibold bg-emerald-500/10 text-emerald-700 dark:text-emerald-300 border border-emerald-500/25">
        <span className="size-1.5 rounded-full bg-emerald-500" />
        {label}
      </span>
    );
  }
  if (s === "IN_PRODUCTION" || s === "IN-PROGRESS") {
    return (
      <span className="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-xs font-semibold bg-blue-500/10 text-blue-700 dark:text-blue-300 border border-blue-500/25">
        <span className="size-1.5 rounded-full bg-blue-500 animate-pulse" />
        {label}
      </span>
    );
  }
  if (s === "QC_PENDING") {
    return (
      <span className="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-xs font-semibold bg-purple-500/10 text-purple-700 dark:text-purple-300 border border-purple-500/25">
        <span className="size-1.5 rounded-full bg-purple-500" />
        {label}
      </span>
    );
  }
  if (s === "MATERIAL_PENDING" || s === "PLANNED") {
    return (
      <span className="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-xs font-semibold bg-amber-500/10 text-amber-700 dark:text-amber-300 border border-amber-500/25">
        <span className="size-1.5 rounded-full bg-amber-500" />
        {label}
      </span>
    );
  }
  if (s === "REJECTED" || s === "REWORK" || s === "REWORK_REQUIRED" || s === "QC_FAILED") {
    return (
      <span className="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-xs font-semibold bg-rose-500/10 text-rose-700 dark:text-rose-300 border border-rose-500/25">
        <span className="size-1.5 rounded-full bg-rose-500" />
        {label}
      </span>
    );
  }
  return (
    <Badge variant="outline" className="text-xs font-medium">
      {label}
    </Badge>
  );
}

function formatDate(dateStr: string | null | undefined): string {
  if (!dateStr) return "—";
  try {
    const d = parseWareHubDate(dateStr);
    if (isNaN(d.getTime())) return dateStr;
    return formatIstDate(d, { month: "short", day: "numeric", year: "numeric" });
  } catch {
    return dateStr;
  }
}

export function AssemblyProductionStatus({
  data, loading, readOnly,
}: {
  data: AssemblyDashboardResponse | null;
  loading: boolean;
  readOnly: boolean;
}) {
  const navigate = useNavigate();
  const [searchQuery, setSearchQuery] = useState("");
  const [statusFilter, setStatusFilter] = useState("ALL");
  const [productionPage, setProductionPage] = useState(1);
  const kpis = data?.kpis;
  const filteredOrders = useMemo(() => {
    if (!data?.active_orders) return [];
    return data.active_orders.filter((ord) => {
      // Status filter
      const status = ord.status.toUpperCase();
      const statusGroups: Record<string, string[]> = {
        MATERIAL_PENDING: ["PLANNED", "MATERIAL_PENDING", "MATERIAL_REQUESTED"],
        IN_PRODUCTION: ["IN_PRODUCTION", "IN-PROGRESS", "RUNNING"],
      };
      if (
        statusFilter !== "ALL" &&
        !(statusGroups[statusFilter] || [statusFilter]).includes(status)
      ) {
        return false;
      }
      // Text search
      if (searchQuery.trim()) {
        const query = searchQuery.toLowerCase().trim();
        const matchesNumber = ord.order_number?.toLowerCase().includes(query);
        const matchesProduct = ord.product_name?.toLowerCase().includes(query);
        const matchesCode = [ord.product_code, ...(ord.source_package_codes ?? [])].some((code) => matchesMaterialDisplay(code, query));
        const matchesLine = ord.assembly_line?.toLowerCase().includes(query);
        return matchesNumber || matchesProduct || matchesCode || matchesLine;
      }
      return true;
    });
  }, [data?.active_orders, statusFilter, searchQuery]);

  const productionPages = Math.max(1, Math.ceil(filteredOrders.length / 3));
  const currentProductionPage = Math.min(productionPage, productionPages);
  const productionStart = (currentProductionPage - 1) * 3;
  const pagedOrders = filteredOrders.slice(productionStart, productionStart + 3);
  useEffect(() => {
    setProductionPage(1);
  }, [searchQuery, statusFilter]);

  return (
    <div className="rounded-2xl border border-border/70 bg-card p-5 shadow-soft">
      {/* Header & Controls */}
      <div className="space-y-4 pb-4 border-b border-border/60">
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
          <div>
            <h2 className="text-base font-bold text-foreground flex items-center gap-2">
              <Layers className="size-4 text-primary" />
              Production Status
            </h2>
            <p className="text-xs text-muted-foreground">
              Track material readiness and progress across assembly runs
            </p>
          </div>
          <Link
            to="/assembly/production"
            className="inline-flex items-center gap-1 text-xs font-semibold text-primary hover:underline self-start sm:self-auto"
          >
            View Production <ArrowRight className="size-3.5" />
          </Link>
        </div>

        {/* Search & Filter Toolbar */}
        <div className="flex flex-col lg:flex-row items-stretch lg:items-center justify-between gap-3 pt-1">
          {/* Status Filter Tabs */}
          <div className="flex flex-wrap items-center gap-1.5 p-1 rounded-xl bg-muted/60 border border-border/60">
            {[
              { key: "ALL", label: `All (${data?.active_orders.length ?? "—"})` },
              {
                key: "MATERIAL_PENDING",
                label: `Material Pending (${kpis?.material_pending ?? "-"})`,
              },
              {
                key: "IN_PRODUCTION",
                label: `In Production (${kpis?.in_production ?? "-"})`,
              },
              { key: "COMPLETED", label: `Completed (${data?.active_orders.filter((order) => order.status.toUpperCase() === "COMPLETED").length ?? "—"})` },
            ].map((tab) => (
              <button
                key={tab.key}
                aria-pressed={statusFilter === tab.key}
                onClick={() => setStatusFilter(tab.key)}
                className={cn(
                  "px-2.5 py-1 text-xs font-semibold rounded-lg transition-all",
                  statusFilter === tab.key
                    ? "bg-card text-foreground shadow-xs border border-border/50"
                    : "text-muted-foreground hover:text-foreground hover:bg-muted",
                )}
              >
                {tab.label}
              </button>
            ))}
          </div>

          {/* Search input */}
          <div className="relative w-full lg:w-64 lg:shrink-0">
            <Search className="absolute left-2.5 top-1/2 -translate-y-1/2 size-3.5 text-muted-foreground" />
            <input
              type="text"
              aria-label="Search production runs"
              placeholder="Search order, product..."
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              className="h-8 w-full rounded-lg border border-border bg-card pl-8 pr-7 text-xs outline-none transition-colors placeholder:text-muted-foreground focus:border-primary focus:ring-1 focus:ring-primary/40"
            />
            {searchQuery && (
              <button
                aria-label="Clear production search"
                onClick={() => setSearchQuery("")}
                className="absolute right-2 top-1/2 -translate-y-1/2 text-muted-foreground hover:text-foreground"
              >
                <X className="size-3.5" />
              </button>
            )}
          </div>
        </div>
      </div>

      {/* Table Content */}
      {loading && !data ? (
        <div className="py-16 text-center space-y-3">
          <RefreshCw className="size-6 animate-spin text-primary mx-auto opacity-70" />
          <p className="text-xs text-muted-foreground">
            Loading production orders…
          </p>
        </div>
      ) : !data ? (
        <p role="status" className="py-10 text-center text-sm text-muted-foreground">Production status is unavailable.</p>
      ) : filteredOrders.length === 0 ? (
        <div className="py-14 text-center">
          <div className="grid size-12 place-items-center rounded-2xl bg-muted mx-auto mb-3 text-muted-foreground">
            <Layers className="size-6 opacity-60" />
          </div>
          <p className="text-sm font-semibold text-foreground">
            {searchQuery || statusFilter !== "ALL"
              ? "No work orders matching filter"
              : "No active assembly orders yet"}
          </p>
          <p className="text-xs text-muted-foreground mt-1 max-w-sm mx-auto">
            {searchQuery || statusFilter !== "ALL"
              ? "Try clearing your search query or switching to 'All' status filter."
              : readOnly ? "Assembly orders will appear here once they are available." : "Create a material request to begin production tracking."}
          </p>
          <div className="mt-4 flex items-center justify-center gap-2">
            {searchQuery || statusFilter !== "ALL" ? (
              <Button
                size="sm"
                variant="outline"
                className="rounded-xl text-xs gap-1.5"
                onClick={() => {
                  setSearchQuery("");
                  setStatusFilter("ALL");
                }}
              >
                Reset Filters
              </Button>
            ) : (
              <Button
                size="sm"
                className="rounded-xl text-xs gap-1.5"
                onClick={() => navigate({ to: "/assembly/material-requests" })}
              >
                <PlusCircle className="size-3.5" />
                {readOnly ? "View Material Requests" : "New Material Request"}
              </Button>
            )}
          </div>
        </div>
      ) : (
        <div className="overflow-x-auto">
          <table className="mt-1 w-full min-w-[720px] table-fixed text-left text-sm">
            <caption className="sr-only">Assembly production runs</caption>
            <thead>
              <tr className="border-b border-border/60 text-[11px] font-semibold uppercase tracking-wide text-muted-foreground">
                <th scope="col" className="w-[25%] py-3 pr-4">
                  Order / Required date
                </th>
                <th scope="col" className="w-[27%] px-3 py-3">
                  Product
                </th>
                <th scope="col" className="w-[20%] px-3 py-3">
                  Production progress
                </th>
                <th scope="col" className="w-[17%] px-3 py-3">
                  Status
                </th>
                <th scope="col" className="w-[11%] py-3 pl-3 text-right">
                  Action
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border/40">
              {pagedOrders.map((ord: AssemblyOrder) => {
                const progressVal = Math.min(100, Math.max(0, ord.progress || 0));
                return (
                  <tr
                    key={ord.id}
                    className="align-top transition-colors hover:bg-muted/30"
                  >
                    <td className="py-4 pr-4">
                      <div className="whitespace-nowrap font-mono text-xs font-semibold">
                        {ord.order_number}
                      </div>
                      <div className="mt-2 flex items-center gap-1.5 text-xs text-muted-foreground">
                        <Calendar className="size-3 shrink-0" />
                        {formatDate(ord.required_date)}
                      </div>
                      <div className="mt-2 flex flex-wrap gap-1.5 text-[10px] text-muted-foreground">
                        <span className="rounded-md bg-muted px-2 py-0.5">
                          {ord.assembly_line || "Unassigned"}
                        </span>
                        {ord.priority && ord.priority !== "NORMAL" && (
                          <span className="rounded-md bg-rose-500/10 px-2 py-0.5 font-medium text-rose-600">
                            {ord.priority}
                          </span>
                        )}
                      </div>
                    </td>
                    <td className="px-3 py-4">
                      <div
                        className="truncate text-xs font-semibold"
                        title={ord.product_name}
                      >
                        {ord.product_name}
                      </div>
                      <div
                        className="mt-1 truncate font-mono text-[11px] text-muted-foreground"
                        title={displayAssemblyMaterial(ord.product_code, ord.source_package_codes)}
                      >
                        {displayAssemblyMaterial(ord.product_code, ord.source_package_codes)}
                      </div>
                      {ord.bom_number && (
                        <div
                          className="mt-1 truncate font-mono text-[10px] text-muted-foreground"
                          title={ord.bom_number}
                        >
                          {ord.bom_number}
                        </div>
                      )}
                    </td>
                    <td className="px-3 py-4">
                      <div className="flex flex-wrap items-center justify-between gap-1 text-xs">
                        <span className="font-semibold tabular-nums">
                          {progressVal}%
                        </span>
                        <span className="text-[11px] tabular-nums text-muted-foreground">
                          {ord.completed_quantity || 0} / {ord.target_quantity}{" "}
                          {ord.uom}
                        </span>
                      </div>
                      <div
                        role="progressbar"
                        aria-label={`Production progress for ${ord.order_number}`}
                        aria-valuemin={0}
                        aria-valuemax={100}
                        aria-valuenow={progressVal}
                        className="mt-2 h-1.5 overflow-hidden rounded-full bg-muted"
                      >
                        <div
                          className={cn(
                            "h-full rounded-full",
                            progressVal >= 100 ? "bg-emerald-500" : "bg-primary",
                          )}
                          style={{ width: `${progressVal}%` }}
                        />
                      </div>
                    </td>
                    <td className="px-3 py-4">{getStatusBadge(ord.status)}</td>
                    <td className="py-4 pl-3 text-right">
                      <Button
                        variant="outline"
                        size="sm"
                        className="h-8 rounded-lg px-2.5 text-xs"
                        aria-label={`View production for ${ord.order_number}`}
                        onClick={() => navigate({ to: "/assembly/production" })}
                      >
                        View
                        <ArrowRight className="ml-1 size-3" />
                      </Button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      {!loading && filteredOrders.length > 0 && (
        <nav
          aria-label="Production Status pagination"
          className="mt-4 flex flex-wrap items-center justify-between gap-3 border-t border-border/60 pt-4 text-xs text-muted-foreground"
        >
          <span>
            Showing {productionStart + 1}-
            {Math.min(productionStart + 3, filteredOrders.length)} of{" "}
            {filteredOrders.length} orders
          </span>
          <div className="flex items-center gap-2">
            <Button
              variant="outline"
              size="sm"
              className="rounded-xl text-xs"
              disabled={currentProductionPage === 1}
              onClick={() => setProductionPage(currentProductionPage - 1)}
            >
              Previous
            </Button>
            <span aria-live="polite">
              Page {currentProductionPage} of {productionPages}
            </span>
            <Button
              variant="outline"
              size="sm"
              className="rounded-xl text-xs"
              disabled={currentProductionPage === productionPages}
              onClick={() => setProductionPage(currentProductionPage + 1)}
            >
              Next
            </Button>
          </div>
        </nav>
      )}
    </div>
  );
}
