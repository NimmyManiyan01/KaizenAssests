import { useCallback, useEffect, useState } from "react";
import { AlertTriangle, Boxes, Factory, PackageCheck, RefreshCw, ShieldCheck } from "lucide-react";
import { api, type AssemblyDashboardResponse, type AssemblyMaterialRequest } from "@/lib/api-client";
import { formatIstDate, istDateKey, shiftIstDay } from "@/lib/ist-date-time";
import { Button } from "@/components/ui/button";
import { StatCard } from "@/components/wms/primitives";

type FinishedGoodsSummary = Awaited<ReturnType<typeof api.getAssemblyFinishedGoodsInventorySummary>>;

export function useAssemblyDashboard() {
  const [data, setData] = useState<AssemblyDashboardResponse | null>(null);
  const [requests, setRequests] = useState<AssemblyMaterialRequest[] | null>(null);
  const [goods, setGoods] = useState<FinishedGoodsSummary | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [unavailable, setUnavailable] = useState<string[]>([]);

  const load = useCallback(async (manual = false) => {
    if (manual) setRefreshing(true);
    const [dashboard, materialRequests, inventory] = await Promise.allSettled([
      api.getAssemblyDashboard(),
      api.getAssemblyMaterialRequests(),
      api.getAssemblyFinishedGoodsInventorySummary(),
    ]);
    const missing: string[] = [];
    if (dashboard.status === "fulfilled") setData(dashboard.value);
    else missing.push("production and quality status");
    if (materialRequests.status === "fulfilled") setRequests(materialRequests.value);
    else {
      setRequests(null);
      missing.push("material requests");
    }
    if (inventory.status === "fulfilled") setGoods(inventory.value);
    else {
      setGoods(null);
      missing.push("finished goods availability");
    }
    setUnavailable(missing);
    setLoading(false);
    setRefreshing(false);
  }, []);

  useEffect(() => { void load(); }, [load]);
  return { data, requests, goods, loading, refreshing, unavailable, refresh: () => load(true) };
}

export function AssemblyDashboardRefresh({ busy, onRefresh }: { busy: boolean; onRefresh: () => void }) {
  return (
    <Button variant="outline" size="icon" onClick={onRefresh} disabled={busy} title="Refresh dashboard" aria-label="Refresh dashboard">
      <RefreshCw className={busy ? "size-4 animate-spin" : "size-4"} aria-hidden="true" />
    </Button>
  );
}

export function AssemblyDashboardOverview({ dashboard }: { dashboard: ReturnType<typeof useAssemblyDashboard> }) {
  const { data, requests, goods, loading, refreshing, unavailable } = dashboard;
  const today = new Date();
  const days = Array.from({ length: 7 }, (_, i) => shiftIstDay(today, i - 6));
  const countByDay = (dates: (string | null | undefined)[]) => days.map((day) => ({
    label: formatIstDate(day, { month: "short", day: "numeric" }),
    value: dates.filter((date) => date && istDateKey(date) === istDateKey(day)).length,
  }));
  const orders = data?.active_orders;
  const metrics = [
    {
      label: "Material Requests", value: requests?.length, delta: "Total assembly requisitions",
      icon: Boxes, tone: "warning", to: "/assembly/material-requests",
      sparkline: requests ? countByDay(requests.map((request) => request.created_at)) : undefined,
    },
    {
      label: "In Production", value: data?.kpis.in_production, delta: "Runs currently on assembly lines",
      icon: Factory, tone: "primary", to: "/assembly/production",
      sparkline: orders && countByDay(orders.filter((order) => ["IN_PRODUCTION", "IN-PROGRESS", "RUNNING"].includes(order.status.toUpperCase())).map((order) => order.started_at || order.created_at)),
    },
    {
      label: "QC Pending", value: data?.kpis.qc_pending, delta: "Runs awaiting quality inspection",
      icon: ShieldCheck, tone: "teal", to: "/assembly/quality",
      sparkline: orders && countByDay(orders.filter((order) => ["QC_PENDING", "QUALITY_PENDING"].includes(order.status.toUpperCase())).map((order) => order.updated_at || order.created_at)),
    },
    {
      label: "FG Available", value: goods?.available, delta: "Available quantity after reservations",
      icon: PackageCheck, tone: "success", to: "/assembly/finished-goods",
      infoTooltip: "Available quantity reported by Assembly inventory after reservations. Open Finished Goods for product and unit details.",
      sparkline: goods ? [
        { label: "Available", value: goods.available },
        { label: "Reserved", value: goods.reserved },
        { label: "Packed", value: goods.packed },
        { label: "Dispatched", value: goods.dispatched },
      ] : undefined,
    },
  ] as const;

  return (
    <>
      {unavailable.length > 0 && (
        <div role="alert" className="flex items-start gap-2 rounded-xl border border-destructive/25 bg-destructive/5 p-4 text-sm text-destructive">
          <AlertTriangle className="size-4 shrink-0" aria-hidden="true" />
          <p>
            Could not refresh {unavailable.join(", ")}.
            {data && unavailable.includes("production and quality status") && " Production and quality show the last successful update."}
          </p>
        </div>
      )}
      <section className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4" aria-label="Assembly overview" aria-busy={loading || refreshing}>
        {metrics.map(({ value, ...metric }) => (
          <StatCard key={metric.label} {...metric} value={value?.toLocaleString() ?? (loading ? "…" : "Unavailable")} showArrow />
        ))}
      </section>
    </>
  );
}
