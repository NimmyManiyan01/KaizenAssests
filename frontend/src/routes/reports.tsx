import { formatIstDate, formatIstDateTime, istDateKey, parseWareHubDate } from "@/lib/ist-date-time";
import { displayMaterialCode } from "@/lib/material-code-display";
import { createFileRoute } from "@tanstack/react-router";
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import {
  Activity,
  ArrowDownToLine,
  ArrowRight,
  BarChart3,
  CheckCircle2,
  Clock3,
  Filter,
  Loader2,
  RefreshCw,
  Search,
} from "lucide-react";
import { AppShell, StatusBadge } from "@/components/wms/app-shell";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { api, BUSINESS_API_URL } from "@/lib/api-client";
import { getAuthToken, getUserInfo, requireAuth } from "@/lib/auth-utils";
import { toast } from "sonner";

export const Route = createFileRoute("/reports")({
  beforeLoad: () => requireAuth(),
  component: () => <ReportsPage />,
});
type Bucket = "PENDING" | "IN_PROGRESS" | "DONE" | "ATTENTION" | "CANCELLED" | "OTHER";
type Definition = {
  key: string;
  module: string;
  label: string;
  columns: string[];
  reference: string;
  date_field: string;
  date_basis: string;
};
type ReportSummary = Definition & {
  open_over_7_days: number;
  total: number;
  counts: Record<Bucket, number>;
  statuses: { status: string; count: number }[];
};
type Catalog = {
  modules: { key: string; label: string }[];
  reports: Definition[];
  scope: string;
};
type Summary = {
  total: number;
  counts: Record<Bucket, number>;
  reports: ReportSummary[];
  trend: { date: string; count: number }[];
  generated_at: string;
  note: string;
};
type Row = Record<string, unknown> & { id: string; lifecycle: Bucket };
const DASHBOARD_BUCKETS: Bucket[] = ["PENDING", "IN_PROGRESS", "DONE", "ATTENTION", "CANCELLED", "OTHER"];
const COLORS: Record<Bucket, string> = {
  PENDING: "#8A5100",
  IN_PROGRESS: "#16479C",
  DONE: "#166044",
  ATTENTION: "#991B1B",
  CANCELLED: "#334155",
  OTHER: "#51308C",
};
const label = (value: string) =>
  value.replaceAll("_", " ").replace(/\b\w/g, (c) => c.toUpperCase());
const number = (value: number) => value.toLocaleString(undefined, { maximumFractionDigits: 4 });
function display(value: unknown, key = ""): string {
  if (value == null || value === "") return "Not recorded";
  if (typeof value === "boolean") return value ? "Yes" : "No";
  if (typeof value === "number") return number(value);
  if (typeof value === "object") return JSON.stringify(value);
  if (/(?:_at|_date)$/.test(key) || key === "expected_arrival") {
    const raw = String(value);
    if (!Number.isNaN(parseWareHubDate(raw).getTime())) {
      return /^\d{4}-\d{2}-\d{2}$/.test(raw)
        ? formatIstDate(raw, { dateStyle: "medium" })
        : formatIstDateTime(raw, { dateStyle: "medium", timeStyle: "short" });
    }
  }
  if (key === "status" || key.endsWith("_type")) return label(String(value)).toLowerCase().replace(/^./, (c) => c.toUpperCase());
  return /^(?:material|item|product|package|master|parent_material|source_package)(?:_code|_name)?$/.test(key)
    ? displayMaterialCode(String(value))
    : String(value);
}
const moduleReportKeys: Record<string, string[]> = {
  gate: ["gate_entries", "gate_pickups"],
  supplier: ["asns", "fg_requests"],
  grn: ["receipts"],
  warehouse: ["stock", "putaways", "picks", "pickup_batches", "issues"],
  assembly: ["orders", "inspections", "finished_goods"],
  dispatch: ["dispatches"],
};

const facilityModules = [
  { key: "supplier", label: "Supplier & ASN", reports: ["asns"] },
  { key: "gate", label: "Gate Entry / Exit", reports: ["gate_entries"] },
  { key: "dock", label: "Dock Allocation", reports: ["docks"] },
  { key: "grn", label: "GRN & Receiving", reports: ["receipts"] },
  { key: "damage", label: "Damage Claims", reports: ["claims", "returns", "replacement_shipments"] },
  { key: "warehouse", label: "Warehouse & Inventory", reports: ["stock", "putaways", "issues"] },
  { key: "picking", label: "Material Requisition & Picking", reports: ["requisitions", "material_requests", "picks", "pickup_batches"] },
  { key: "assembly", label: "Projects & Assembly", reports: ["orders"] },
  { key: "quality", label: "Quality Management", reports: ["inspections"] },
  { key: "dispatch", label: "Finished Goods & Dispatch", reports: ["finished_goods", "fg_requests", "dispatches", "gate_pickups"] },
];

const generalReport = { key: "", label: "General Report — All Modules" };

function lifecycleCounts(reports: ReportSummary[]) {
  const counts: Record<Bucket, number> = { PENDING: 0, IN_PROGRESS: 0, DONE: 0, ATTENTION: 0, CANCELLED: 0, OTHER: 0 };
  for (const row of reports) {
    for (const key of Object.keys(counts) as Bucket[]) counts[key] += row.counts[key];
  }
  return counts;
}

function downloadCsv(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

type KpiDefinition = { title: string; value: number; help: string; tone: string };

function moduleKpis(moduleKey: string, summary: Summary): KpiDefinition[] {
  const report = (key: string) => summary.reports.find((item) => item.key === key);
  const total = (key: string) => report(key)?.total || 0;
  const count = (key: string, bucket: Bucket) => report(key)?.counts[bucket] || 0;
  const active = (key: string) => count(key, "PENDING") + count(key, "IN_PROGRESS");
  const kpis: Record<string, KpiDefinition[]> = {
    gate: [
      { title: "Inbound vehicles", value: total("gate_entries"), help: "Gate arrivals in the selected period", tone: "text-blue-700" },
      { title: "Vehicles inside", value: active("gate_entries") + active("gate_pickups"), help: "Currently pending or moving through gate", tone: "text-amber-700" },
      { title: "FG pickup vehicles", value: total("gate_pickups"), help: "Finished-good collection visits", tone: "text-violet-700" },
      { title: "Gate movements closed", value: count("gate_entries", "DONE") + count("gate_pickups", "DONE"), help: "Completed entry and exit movements", tone: "text-emerald-700" },
    ],
    supplier: [
      { title: "Shipment notices", value: total("asns"), help: "Advance shipment notices submitted", tone: "text-blue-700" },
      { title: "Open shipments", value: active("asns"), help: "Shipments awaiting receipt completion", tone: "text-amber-700" },
      { title: "FG pickup requests", value: total("fg_requests"), help: "Finished-good requests raised", tone: "text-violet-700" },
      { title: "Completed supplier flows", value: count("asns", "DONE") + count("fg_requests", "DONE"), help: "Completed receipts and pickups", tone: "text-emerald-700" },
    ],
    grn: [
      { title: "Goods receipts", value: total("receipts"), help: "GRNs in the selected period", tone: "text-blue-700" },
      { title: "Awaiting posting", value: count("receipts", "PENDING"), help: "Receipts not yet posted", tone: "text-amber-700" },
      { title: "Receiving in progress", value: count("receipts", "IN_PROGRESS"), help: "Active receiving records", tone: "text-violet-700" },
      { title: "Posted receipts", value: count("receipts", "DONE"), help: "Completed goods receipts", tone: "text-emerald-700" },
    ],
    warehouse: [
      { title: "Stock batches", value: total("stock"), help: "Material batches currently on hand", tone: "text-blue-700" },
      { title: "Open putaways", value: active("putaways"), help: "Batches waiting for storage", tone: "text-amber-700" },
      { title: "Open picks", value: active("picks") + active("pickup_batches"), help: "Material picking work in queue", tone: "text-violet-700" },
      { title: "Material issues", value: total("issues"), help: "Completed issue transactions", tone: "text-emerald-700" },
    ],
    assembly: [
      { title: "Production orders", value: total("orders"), help: "Assembly orders in scope", tone: "text-blue-700" },
      { title: "Orders in production", value: count("orders", "IN_PROGRESS"), help: "Currently active production orders", tone: "text-amber-700" },
      { title: "QC completed", value: count("inspections", "DONE"), help: "Quality-certified production orders", tone: "text-violet-700" },
      { title: "Finished-good units", value: total("finished_goods"), help: "Serialized finished-good records", tone: "text-emerald-700" },
    ],
    dispatch: [
      { title: "Dispatch orders", value: total("dispatches"), help: "Outbound orders in scope", tone: "text-blue-700" },
      { title: "Awaiting dispatch", value: count("dispatches", "PENDING"), help: "Orders waiting to start", tone: "text-amber-700" },
      { title: "In transit", value: count("dispatches", "IN_PROGRESS"), help: "Active outbound movements", tone: "text-violet-700" },
      { title: "Completed deliveries", value: count("dispatches", "DONE"), help: "Closed outbound orders", tone: "text-emerald-700" },
    ],
  };
  return kpis[moduleKey] || [];
}
function detailGroups(record: Record<string, unknown>) {
  const groups: { title: string; fields: [string, unknown][] }[] = [
    { title: "Record overview", fields: [] }, { title: "Shipment & assignment", fields: [] },
    { title: "Quantities & quality", fields: [] }, { title: "Dates & progress", fields: [] },
    { title: "Additional details", fields: [] },
  ];
  for (const entry of Object.entries(record)) {
    const [key, value] = entry;
    if (key === "id" || key.endsWith("_id") || value == null || value === "") continue;
    const index = /status|number$|name$|code$|type$|priority|reference/.test(key) ? 0
      : /quantity|uom|quality|result/.test(key) ? 2
      : /_at$|_date$|expected_arrival/.test(key) ? 3
      : /vehicle|driver|dock|location|warehouse|transporter|destination|assigned/.test(key) ? 1 : 4;
    groups[index]?.fields.push(entry);
  }
  return groups.filter((group) => group.fields.length);
}
function Breakdown({ counts, total }: { counts: Record<Bucket, number>; total: number }) {
  return (
    <div
      className="flex h-2.5 overflow-hidden rounded-full bg-slate-100"
      role="img"
      aria-label={DASHBOARD_BUCKETS.map((b) => label(b) + ": " + counts[b]).join(", ")}
    >
      {DASHBOARD_BUCKETS.map(
        (b) =>
          counts[b] > 0 && (
            <span
              key={b}
              style={{
                width: (counts[b] / Math.max(total, 1)) * 100 + "%",
                backgroundColor: COLORS[b],
              }}
            />
          ),
      )}
    </div>
  );
}
export type BusinessReportView = {
  title: string;
  description: string;
  keys?: readonly string[];
  facility?: boolean;
  pending?: string;
};

export function ReportsPage({ view, children }: { view?: BusinessReportView; children?: ReactNode }) {
  const [catalog, setCatalog] = useState<Catalog>();
  const [summary, setSummary] = useState<Summary>();
  const [records, setRecords] = useState<{
    rows: Row[];
    total: number;
    definition: Definition;
    quantity_totals: Record<string, number | string>[];
  }>();
  const [module, setModule] = useState("");
  const [report, setReport] = useState("");
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const [bucket, setBucket] = useState("");
  const [status, setStatus] = useState("");
  const [search, setSearch] = useState("");
  const [query, setQuery] = useState("");
  const [page, setPage] = useState(0);
  const [refresh, setRefresh] = useState(0);
  const [loading, setLoading] = useState(true);
  const [tableLoading, setTableLoading] = useState(false);
  const [error, setError] = useState("");
  const [tableError, setTableError] = useState("");
  const [exporting, setExporting] = useState(false);
  const [detail, setDetail] = useState<{
    record: Record<string, unknown>;
    lines: Record<string, unknown>[];
  }>();
  const [detailOpen, setDetailOpen] = useState(false);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState("");
  const detailRequest = useRef(0);
  const invalidDates = !!start && !!end && start > end;
  const facility = view?.facility === true;
  const isGeneral = facility && !module;
  const selectedModule = facilityModules.find((item) => item.key === module);
  const summaryModule = facility ? "" : module;
  const available = useMemo(() => (catalog?.reports || []).filter((r) =>
    view ? !view.keys || view.keys.includes(r.key) : (moduleReportKeys[r.module] || []).includes(r.key),
  ), [catalog, view]);
  const reports = available.filter((r) => facility
    ? isGeneral || selectedModule?.reports.includes(r.key)
    : r.module === module);
  const modules = facility
    ? [generalReport, ...facilityModules.filter((m) => available.some((r) => m.reports.includes(r.key)))]
    : catalog?.modules.filter((m) => available.some((r) => r.module === m.key));
  const definition = reports.find((r) => r.key === report);
  const selectedSummary = summary?.reports.find((r) => r.key === report);
  useEffect(() => {
    const timer = window.setTimeout(() => {
      setQuery(search);
      setPage(0);
    }, 300);
    return () => window.clearTimeout(timer);
  }, [search]);
  useEffect(() => {
    let active = true;
    api
      .getOperationalReport("catalog", {})
      .then((data: Catalog) => {
        if (active) {
          setCatalog(data);
          const roles = getUserInfo()?.roles || [];
          const preferred = roles.includes("SUPPLIER") ? "supplier" : roles.includes("ASSEMBLY_MANAGER") ? "assembly" : roles.includes("DISPATCH_MANAGER") ? "dispatch" : roles.includes("GRN") ? "grn" : roles.includes("GATE_SECURITY") ? "gate" : roles.some((role) => role.startsWith("WAREHOUSE")) ? "warehouse" : "";
          const eligible = data.reports.filter((item) => view
            ? !view.keys || view.keys.includes(item.key)
            : (moduleReportKeys[item.module] || []).includes(item.key));
          if (view?.facility) {
            setModule("");
            setReport(eligible.find((item) => item.key === "asns")?.key || eligible[0]?.key || "");
            return;
          }
          const initialModule = eligible.some((item) => item.module === preferred)
            ? preferred
            : view?.keys ? eligible.find((item) => item.key === view.keys?.[0])?.module || eligible[0]?.module || ""
            : data.modules.find((item) => eligible.some((row) => row.module === item.key))?.key || "";
          setModule(initialModule);
          const firstReport = view?.keys?.find((key) =>
            eligible.some((item) => item.module === initialModule && item.key === key),
          );
          setReport(firstReport || eligible.find((item) => item.module === initialModule)?.key || "");
        }
      })
      .catch((e: Error) => {
        if (active) {
          setError(e.message);
          setLoading(false);
        }
      });
    return () => {
      active = false;
    };
  }, [view]);
  useEffect(() => {
    if (!catalog || invalidDates) return;
    let active = true;
    setLoading(true);
    setError("");
    api
      .getOperationalReport("summary", { module: summaryModule, start, end })
      .then((data: Summary) => {
        if (active) setSummary(data);
      })
      .catch((e: Error) => {
        if (active) {
          setSummary(undefined);
          setError(e.message);
        }
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [catalog, summaryModule, start, end, refresh, invalidDates]);
  useEffect(() => {
    if (!report || invalidDates) return;
    let active = true;
    setTableLoading(true);
    setTableError("");
    api
      .getOperationalReport("records", {
        report,
        start,
        end,
        bucket,
        status,
        search: query,
        limit: "25",
        offset: String(page * 25),
      })
      .then((data) => {
        if (active) setRecords(data);
      })
      .catch((e: Error) => {
        if (active) {
          setRecords(undefined);
          setTableError(e.message);
        }
      })
      .finally(() => {
        if (active) setTableLoading(false);
      });
    return () => {
      active = false;
    };
  }, [report, start, end, bucket, status, query, page, refresh, invalidDates]);
  const chooseReport = (key: string) => {
    setReport(key);
    setPage(0);
    setBucket("");
    setStatus("");
    setSearch("");
    setQuery("");
  };
  const chooseModule = (key: string) => {
    setModule(key);
    if (facility) {
      const group = facilityModules.find((item) => item.key === key);
      const first = group?.reports.find((item) => available.some((r) => r.key === item));
      chooseReport(first || (key === "" ? available.find((r) => r.key === "asns")?.key || available[0]?.key : "") || "");
      return;
    }
    chooseReport(available.find((r) => r.module === key)?.key || "");
  };
  const dashboardReports = summary?.reports.filter((item) =>
    reports.some((r) => r.key === item.key),
  ) || [];
  const dashboardCounts = lifecycleCounts(dashboardReports);
  const modulePerformance = facilityModules.filter((group) => modules?.some((item) => item.key === group.key)).map((group) => {
    const rows = dashboardReports.filter((r) => group.reports.includes(r.key));
    return { ...group, total: rows.reduce((sum, row) => sum + row.total, 0), counts: lifecycleCounts(rows) };
  });
  const workload = isGeneral ? modulePerformance : dashboardReports;
  const maxWorkload = Math.max(1, ...workload.map((item) => item.total));
  const reportTotal = dashboardReports.reduce((sum, item) => sum + item.total, 0);
  const dashboardKpis = !summary ? [] : facility ? [
    { title: "Business records", value: reportTotal, help: "Records in the selected period", tone: "text-blue-700" },
    { title: "In progress", value: dashboardCounts.IN_PROGRESS, help: "Records with an active lifecycle status", tone: "text-violet-700" },
    { title: "Completed", value: dashboardCounts.DONE, help: "Records with a completed lifecycle status", tone: "text-emerald-700" },
    { title: "Needs attention", value: dashboardCounts.ATTENTION, help: "Records with an exception status", tone: "text-amber-700" },
    ...(isGeneral ? ["asns", "receipts", "orders", "dispatches"].flatMap((key) =>
      dashboardReports.filter((row) => row.key === key),
    ) : dashboardReports).map((row) => ({
      title: row.label, value: row.total, help: row.date_basis, tone: "text-blue-700",
    })),
  ] : module && !view?.keys ? moduleKpis(module, summary) : [];
  const dashboardLifecycleTotal = DASHBOARD_BUCKETS.reduce((sum, key) => sum + dashboardCounts[key], 0);
  const openDetail = async (row: Row) => {
    const version = ++detailRequest.current;
    setDetailOpen(true);
    setDetail(undefined);
    setDetailError("");
    setDetailLoading(true);
    try {
      const data = await api.getOperationalReport("detail", { report, id: row.id });
      if (version === detailRequest.current) setDetail(data);
    } catch (e) {
      if (version === detailRequest.current)
        setDetailError(e instanceof Error ? e.message : "Unable to load record");
    } finally {
      if (version === detailRequest.current) setDetailLoading(false);
    }
  };
  const exportCsv = async () => {
    setExporting(true);
    try {
      const params = new URLSearchParams(
        Object.entries({ report, start, end, bucket, status, search: query }).filter(([, v]) => v),
      );
      const response = await fetch(BUSINESS_API_URL + "/api/v1/reports/export?" + params, {
        headers: { Authorization: "Bearer " + (getAuthToken() || "") },
      });
      if (!response.ok) {
        const body = await response.json().catch(() => ({}));
        throw new Error(body.detail || "Export failed");
      }
      downloadCsv(await response.blob(), report + "-" + istDateKey() + ".csv");
      toast.success("Filtered report exported");
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "Unable to export report");
    } finally {
      setExporting(false);
    }
  };
  const exportSummary = () => {
    const groups = isGeneral ? modulePerformance : modulePerformance.filter((group) => group.key === module);
    const rows = [
      ["Module", "Workflow", "From", "Through", "Records", "Pending", "In progress", "Done", "Needs attention", "Cancelled", "Other"],
      ...groups.flatMap((group) => dashboardReports.filter((row) => group.reports.includes(row.key)).map((row) => [
        group.label, row.label, start, end, row.total, row.counts.PENDING, row.counts.IN_PROGRESS,
        row.counts.DONE, row.counts.ATTENTION, row.counts.CANCELLED, row.counts.OTHER,
      ])),
    ];
    const csv = rows.map((row) => row.map((cell) => '"' + String(cell).replaceAll('"', '""') + '"').join(",")).join("\r\n");
    downloadCsv(new Blob(["\uFEFF", csv], { type: "text/csv;charset=utf-8" }), `${module || "general-report"}-summary.csv`);
  };
  const columns = definition
    ? Array.from(
        new Set([
          definition.reference,
          ...definition.columns.filter((k) =>
            [
              "asn_number",
              "grn_number",
              "vehicle_number",
              "material_name",
              "location_code",
              "destination_bin_code",
              "batch_number",
              "product_name",
              "customer_name",
              "quantity",
              "requested_quantity",
              "picked_quantity",
              "planned_quantity",
              "completed_quantity",
              "passed_quantity",
              "available_quantity",
              "uom",
            ].includes(k),
          ),
          ...(definition.columns.includes("status") ? ["status"] : []),
          definition.date_field,
        ]),
      ).filter((k) => k !== "id")
    : [];
  const lineColumns = detail
    ? Array.from(new Set(detail.lines.flatMap((row) => Object.keys(row))))
    : [];
  const controls =
    "h-10 rounded-xl border border-slate-200 bg-white px-3 text-sm text-slate-800 shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-200";
  return (
    <AppShell
      title={
        <span className="supplier-page-title inline-flex items-center gap-3">
          <span className="supplier-page-title-icon inline-flex size-11 shrink-0 items-center justify-center rounded-xl border border-white/30 bg-white/15 text-white">
            <BarChart3 className="size-5" aria-hidden="true" />
          </span>
          {view?.title ?? "Reports & Analytics"}
        </span>
      }
      subtitle={view?.description ?? "Operational progress, shipment history, and workflow status."}
      actions={
        <Button
          data-refresh-control="true"
          variant="outline"
          size="icon"
          className="rounded-xl"
          aria-label="Refresh reports"
          title="Refresh reports"
          onClick={() => setRefresh((r) => r + 1)}
          disabled={loading || tableLoading}
        >
          <RefreshCw className={"size-4 " + (loading || tableLoading ? "animate-spin" : "")} />
        </Button>
      }
    >
      <div className="reports-workspace space-y-5 pb-8">
        {view?.pending && <p className="rounded-xl border border-blue-200 bg-blue-50 p-4 text-sm text-slate-700">{view.pending}</p>}
        {children}
        <section
          className="reports-filters rounded-2xl border bg-white p-5 shadow-sm"
          aria-label="Report filters"
        >
          <label className="grid gap-1.5 text-xs font-medium text-muted-foreground">
            Module
            <select
              aria-label="Report module"
              className={controls}
              value={module}
              onChange={(e) => chooseModule(e.target.value)}
            >
              {modules?.map((m) => (
                <option key={m.key} value={m.key}>
                  {m.label}
                </option>
              ))}
            </select>
          </label>
          <label className="grid gap-1.5 text-xs font-medium text-muted-foreground">
            From date
            <input
              aria-label="Report start date"
              className={controls}
              type="date"
              value={start}
              max={end || undefined}
              onChange={(e) => {
                setStart(e.target.value);
                setPage(0);
              }}
            />
          </label>
          <label className="grid gap-1.5 text-xs font-medium text-muted-foreground">
            Through date
            <input
              aria-label="Report end date"
              className={controls}
              type="date"
              value={end}
              min={start || undefined}
              onChange={(e) => {
                setEnd(e.target.value);
                setPage(0);
              }}
            />
          </label>
          {(start || end) && (
            <Button
              variant="ghost"
              onClick={() => {
                setStart("");
                setEnd("");
              }}
            >
              Reset
            </Button>
          )}
          <p className="ml-auto max-w-sm text-xs leading-5 text-muted-foreground">
            Filter records by module and date range. Status reflects the latest saved state.
          </p>
        </section>
        {(error || invalidDates) && (
          <div
            role="alert"
            className="rounded-xl border border-red-200 bg-red-50 p-4 text-sm text-red-800"
          >
            {invalidDates ? "Choose an end date on or after the start date." : error}
          </div>
        )}
        <div className="reports-analytics-content">
          {loading && !error && !invalidDates ? (
            <div className="flex h-40 items-center justify-center gap-3 text-muted-foreground">
              <Loader2 className="size-5 animate-spin" />
              Loading analytics...
            </div>
          ) : (
            summary &&
            !invalidDates && !loading && (
              <>
                {facility && <div className="flex justify-end">
                  <Button variant="outline" onClick={exportSummary} className="rounded-xl">
                    <ArrowDownToLine className="size-4" /> Export summary CSV
                  </Button>
                </div>}
                {dashboardKpis.length > 0 && <section className="reports-kpis grid gap-4 sm:grid-cols-2 xl:grid-cols-4" aria-label="Activity summary">
                  {dashboardKpis.map((k, index) => {
                    const KpiIcon = [Activity, Clock3, RefreshCw, CheckCircle2][index] || Activity;
                    return (
                      <div key={k.title} className="rounded-2xl border bg-white p-5 shadow-sm">
                        <div className="flex items-center justify-between text-sm text-muted-foreground">
                          {k.title}
                          <KpiIcon className={"size-5 " + k.tone} />
                        </div>
                        <p className={"mt-3 text-3xl font-semibold tabular-nums " + k.tone}>
                          {number(k.value)}
                        </p>
                        <p className="mt-2 text-xs text-muted-foreground">{k.help}</p>
                      </div>
                    );
                  })}
                </section>}
                <section className="reports-chart-grid grid gap-5 lg:grid-cols-[1.4fr_1fr]" aria-label="Activity charts">
                  <div className="rounded-2xl border bg-white p-5 shadow-sm">
                    <h3 className="font-semibold">Module workload</h3>
                    <p className="mt-1 text-xs text-muted-foreground">
                      {isGeneral ? "Record volume by business module." : "Record volume by workflow."}
                    </p>
                    <div className="mt-5 space-y-5">
                      {workload.map((item) => {
                        return (
                          <div key={item.key}>
                            <div className="mb-2 flex items-center justify-between gap-4 text-sm">
                              <span className="font-medium text-slate-700">{item.label}</span>
                              <span className="font-semibold tabular-nums text-slate-900">{number(item.total)}</span>
                            </div>
                            <div className="h-2.5 overflow-hidden rounded-full bg-slate-100">
                              <div className="h-full rounded-full bg-blue-700" style={{ width: `${(item.total / maxWorkload) * 100}%` }} />
                            </div>
                          </div>
                        );
                      })}
                      {!dashboardReports.length && <p className="py-16 text-center text-sm text-muted-foreground">No module activity in the selected period.</p>}
                    </div>
                  </div>
                  <div className="rounded-2xl border bg-white p-5 shadow-sm">
                    <h3 className="font-semibold">Lifecycle distribution</h3>
                    <p className="mb-5 mt-1 text-xs text-muted-foreground">
                      Exact module statuses are shown in the record table.
                    </p>
                    <Breakdown counts={dashboardCounts} total={dashboardLifecycleTotal} />
                    <div className="reports-lifecycle-list mt-5">
                      {DASHBOARD_BUCKETS.map((b) => (
                        <div key={b} className="reports-lifecycle-row text-sm">
                          <span className="flex items-center gap-2">
                            <span
                              className="size-2.5 rounded-full"
                              style={{ background: COLORS[b] }}
                            />
                            {label(b)}
                          </span>
                          <span className="reports-lifecycle-values font-medium tabular-nums">
                            <span>{number(dashboardCounts[b])}</span>
                            <span className="ml-3 text-xs text-muted-foreground">
                              {dashboardLifecycleTotal
                                ? Math.round((dashboardCounts[b] / dashboardLifecycleTotal) * 100)
                                : 0}
                              %
                            </span>
                          </span>
                        </div>
                      ))}
                    </div>
                  </div>
                </section>
                {isGeneral && <section className="overflow-x-auto rounded-2xl border bg-white p-5 shadow-sm">
                  <h3 className="mb-3 font-semibold">Module performance</h3>
                  <table className="w-full min-w-[560px] text-left text-sm">
                    <thead className="bg-blue-50"><tr>{["Module", "Records", "Pending", "In progress", "Completed", "Needs attention"].map((heading) =>
                      <th className="p-3" scope="col" key={heading}>{heading}</th>)}</tr></thead>
                    <tbody>{modulePerformance.map((row) => <tr className="border-b" key={row.key}>
                      <th className="p-3" scope="row"><Button variant="link" className="h-auto p-0" onClick={() => chooseModule(row.key)}>{row.label}</Button></th>
                      {[row.total, row.counts.PENDING, row.counts.IN_PROGRESS, row.counts.DONE, row.counts.ATTENTION].map((value, index) =>
                        <td key={index} className="p-3 tabular-nums">{number(value)}</td>)}
                    </tr>)}</tbody>
                  </table>
                </section>}
                <section className="reports-workflows rounded-2xl border bg-white p-5 shadow-sm">
                  <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
                    <h3 className="font-semibold">Workflow performance</h3>
                    <span className="text-xs text-muted-foreground">
                      Select a workflow to view its records
                    </span>
                  </div>
                  <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
                    {dashboardReports.map((r) => (
                      <button
                        key={r.key}
                        type="button"
                        onClick={() => chooseReport(r.key)}
                        className={
                          "rounded-xl border p-4 text-left transition hover:border-blue-300 hover:bg-blue-50/30 " +
                          (report === r.key
                            ? "border-blue-300 bg-blue-50/50 ring-1 ring-blue-100"
                            : "border-slate-200")
                        }
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="text-sm font-medium">{r.label}</span>
                          <ArrowRight className="size-4 text-muted-foreground" />
                        </div>
                        <div className="mb-3 mt-2 flex items-baseline gap-2">
                          <strong className="text-2xl tabular-nums">{number(r.total)}</strong>
                          <span className="text-xs text-muted-foreground">
                            {r.key === "putaways" ? "batch records" : "records"}
                          </span>
                        </div>
                        <Breakdown counts={r.counts} total={r.total} />
                        <p className="mt-2 text-[11px] text-muted-foreground">
                          {r.counts.PENDING} pending / {r.counts.IN_PROGRESS} in progress /{" "}
                          {r.counts.DONE} done
                        </p>
                        {r.open_over_7_days > 0 && (
                          <p className="mt-2 text-xs font-medium text-amber-700">
                            {r.open_over_7_days} open over 7 days
                          </p>
                        )}
                      </button>
                    ))}
                  </div>
                </section>
              </>
            )
          )}
          <section
            className="overflow-hidden rounded-2xl border bg-white shadow-sm"
            aria-label="Detailed report records"
          >
            <div className="space-y-4 border-b p-5">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                  <h3 className="font-semibold">Detailed records</h3>
                  <p className="mt-1 text-xs text-muted-foreground">
                    {definition?.date_basis || "Select a report"}
                    {report === "stock"
                      ? " - Current stock snapshot."
                      : " - Open a record for all fields and line quantities."}
                  </p>
                </div>
                <Button
                  variant="outline"
                  disabled={!records?.total || tableLoading || exporting || invalidDates}
                  onClick={() => void exportCsv()}
                  className="rounded-xl"
                >
                  {exporting ? (
                    <Loader2 className="size-4 animate-spin" />
                  ) : (
                    <ArrowDownToLine className="size-4" />
                  )}
                  Export filtered CSV
                </Button>
              </div>
              <div className="flex flex-wrap gap-3">
                <select
                  aria-label="Report workflow"
                  value={report}
                  onChange={(e) => chooseReport(e.target.value)}
                  className={controls}
                >
                  {reports.map((r) => (
                    <option key={r.key} value={r.key}>
                      {r.label}
                    </option>
                  ))}
                </select>
                <select
                  aria-label="Lifecycle group"
                  value={bucket}
                  onChange={(e) => {
                    setBucket(e.target.value);
                    setPage(0);
                  }}
                  className={controls}
                >
                  <option value="">All lifecycle groups</option>
                  {DASHBOARD_BUCKETS.map((b) => (
                    <option key={b} value={b}>
                      {label(b)}
                    </option>
                  ))}
                </select>
                <select
                  aria-label="Exact workflow status"
                  value={status}
                  onChange={(e) => {
                    setStatus(e.target.value);
                    setPage(0);
                  }}
                  className={controls}
                >
                  <option value="">All exact statuses</option>
                  {selectedSummary?.statuses.map((s) => (
                    <option key={s.status} value={s.status}>
                      {label(s.status)} ({s.count})
                    </option>
                  ))}
                </select>
                <label className="relative min-w-52 flex-1">
                  <Search className="absolute left-3 top-3 size-4 text-muted-foreground" />
                  <input
                    aria-label="Search report records"
                    value={search}
                    maxLength={200}
                    onChange={(e) => setSearch(e.target.value)}
                    className={controls + " w-full pl-9"}
                    placeholder="Search reference, vehicle, material..."
                  />
                </label>
              </div>
            </div>
            {!tableLoading &&
              !tableError &&
              !invalidDates &&
              !!records?.quantity_totals?.length && (
                <div
                  className="flex flex-wrap gap-3 border-b bg-blue-50/30 p-4"
                  aria-label="Filtered quantity totals"
                >
                  {records.quantity_totals.map((row) => (
                    <div
                      key={String(row.uom)}
                      className="rounded-xl border border-blue-100 bg-white p-3 text-xs"
                    >
                      <p className="mb-2 font-semibold text-blue-900">{String(row.uom)} totals</p>
                      <div className="flex flex-wrap gap-x-5 gap-y-2">
                        {Object.entries(row)
                          .filter(([key]) => key !== "uom")
                          .map(([key, value]) => (
                            <span key={key} className="text-muted-foreground">
                              {label(key)}:{" "}
                              <strong className="font-semibold tabular-nums text-slate-800">
                                {number(Number(value))}
                              </strong>
                            </span>
                          ))}
                      </div>
                    </div>
                  ))}
                  <p className="w-full text-[11px] text-muted-foreground">
                    Totals cover all filtered records, not just this page. Different units are kept
                    separate.
                  </p>
                </div>
              )}
            {tableError && (
              <p role="alert" className="bg-red-50 p-4 text-sm text-red-800">
                {tableError}
              </p>
            )}
            {tableLoading ? (
              <div className="flex h-40 items-center justify-center gap-2 text-muted-foreground">
                <Loader2 className="size-5 animate-spin" />
                Loading records...
              </div>
            ) : (
              !tableError &&
              !invalidDates && (
                <>
                  <div className="overflow-x-auto">
                    <table className="w-full min-w-[850px] text-left text-sm">
                      <thead className="border-b bg-slate-50 text-[11px] uppercase tracking-wide text-muted-foreground">
                        <tr>
                          {columns.map((c) => (
                            <th key={c} className="whitespace-nowrap px-4 py-3">
                              {label(c)}
                            </th>
                          ))}
                          <th className="px-4 py-3">Lifecycle</th>
                          <th className="px-4 py-3">Details</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y">
                        {records?.rows.map((row) => (
                          <tr key={row.id} className="hover:bg-slate-50/60">
                            {columns.map((c) => (
                              <td
                                key={c}
                                className={
                                  "max-w-64 px-4 py-3 " +
                                  (c === definition?.reference ? "font-medium text-blue-800" : "")
                                }
                              >
                                {display(row[c], c)}
                              </td>
                            ))}
                            <td className="px-4 py-3">
                              <span
                                className="whitespace-nowrap rounded-full border px-2.5 py-1 text-[11px] font-semibold"
                                style={{
                                  color: COLORS[row.lifecycle],
                                  borderColor: COLORS[row.lifecycle] + "40",
                                  backgroundColor: COLORS[row.lifecycle] + "0d",
                                }}
                              >
                                {label(row.lifecycle)}
                              </span>
                            </td>
                            <td className="px-4 py-3">
                              <Button
                                size="sm"
                                variant="outline"
                                onClick={() => void openDetail(row)}
                              >
                                View details
                              </Button>
                            </td>
                          </tr>
                        ))}
                        {!records?.rows.length && (
                          <tr>
                            <td
                              colSpan={columns.length + 2}
                              className="p-12 text-center text-muted-foreground"
                            >
                              <Filter className="mx-auto mb-3 size-6" />
                              No records match these filters.
                            </td>
                          </tr>
                        )}
                      </tbody>
                    </table>
                  </div>
                  <div className="flex flex-wrap items-center justify-between gap-3 border-t p-4 text-xs text-muted-foreground">
                    <span>
                      {records?.total
                        ? page * 25 +
                          1 +
                          "-" +
                          Math.min((page + 1) * 25, records.total) +
                          " of " +
                          number(records.total) +
                          " records"
                        : "0 records"}{" "}
                      - Quantities retain their source UOM
                    </span>
                    <div className="flex items-center gap-3">
                      <Button
                        size="sm"
                        variant="outline"
                        disabled={page === 0}
                        onClick={() => setPage((p) => p - 1)}
                      >
                        Previous
                      </Button>
                      <span>Page {page + 1}</span>
                      <Button
                        size="sm"
                        variant="outline"
                        disabled={(page + 1) * 25 >= (records?.total || 0)}
                        onClick={() => setPage((p) => p + 1)}
                      >
                        Next
                      </Button>
                    </div>
                  </div>
                </>
              )
            )}
          </section>
          {summary && (
            <p className="text-xs leading-5 text-muted-foreground">
              {summary.note} Unmapped statuses appear under Other. CSV exports contain filtered
              parent records; line details are available through View details.
            </p>
          )}
        </div>
      </div>
      <Dialog
        open={detailOpen}
        onOpenChange={(open) => {
          setDetailOpen(open);
          if (!open) detailRequest.current++;
        }}
      >
        <DialogContent className="report-record-dialog max-h-[90vh] max-w-5xl overflow-y-auto">
          <DialogHeader>
            <DialogTitle>{definition?.label} - Record details</DialogTitle>
            <DialogDescription>
              {detail && definition ? String(detail.record[definition.reference] || definition.label) : "Record details"} - Recorded workflow details and quantities.
            </DialogDescription>
          </DialogHeader>
          {detailLoading ? (
            <Loader2 className="mx-auto my-10 size-6 animate-spin" />
          ) : detailError ? (
            <p role="alert" className="text-destructive">
              {detailError}
            </p>
          ) : (
            detail && (
              <>
                <div className="report-detail-sections">
                  {detailGroups(detail.record).map((group) => (
                    <section key={group.title} className="report-detail-section">
                      <h3>{group.title}</h3>
                      <dl>
                        {group.fields.map(([key, value]) => (
                          <div key={key}>
                            <dt>{label(key).replace(/Asn/g, "ASN").replace(/Grn/g, "GRN").replace(/Uom/g, "UOM")}</dt>
                            <dd>{key === "status" ? <StatusBadge status={String(value)} /> : display(value, key)}</dd>
                          </div>
                        ))}
                      </dl>
                    </section>
                  ))}
                  <details className="report-technical-details">
                    <summary>Record references</summary>
                    <dl>{Object.entries(detail.record).filter(([key, value]) => (key === "id" || key.endsWith("_id")) && value).map(([key, value]) => <div key={key}><dt>{label(key)}</dt><dd>{String(value)}</dd></div>)}</dl>
                  </details>
                </div>
                {detail.lines.length > 0 && (
                  <div className="space-y-3">
                    <h4 className="font-semibold">Material and line details</h4>
                    <div className="overflow-x-auto rounded-xl border">
                      <table className="w-full text-left text-xs">
                        <thead className="bg-slate-50">
                          <tr>
                            {lineColumns.map((c) => (
                              <th key={c} className="whitespace-nowrap p-3">
                                {label(c)}
                              </th>
                            ))}
                          </tr>
                        </thead>
                        <tbody>
                          {detail.lines.map((row, i) => (
                            <tr key={i} className="border-t">
                              {lineColumns.map((c) => (
                                <td key={c} className="p-3">
                                  {display(row[c], c)}
                                </td>
                              ))}
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </div>
                )}
              </>
            )
          )}
        </DialogContent>
      </Dialog>
    </AppShell>
  );
}
