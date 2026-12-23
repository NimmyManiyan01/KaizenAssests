import { Link, useNavigate } from "@tanstack/react-router";
import { useEffect, useState, type ReactNode } from "react";
import { AlertOctagon, AlertTriangle, ArrowRight, BadgeCheck, Bell, CheckCircle2, ClipboardList, Clock3, Eye, GraduationCap, RefreshCw, ShieldAlert, Siren, Timer, Users, type LucideIcon } from "lucide-react";
import { Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { AppShell } from "@/components/wms/app-shell";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { api } from "@/lib/api-client";
import { isSafetyEngineer } from "@/lib/auth-utils";
import { formatIstDate, istDateKey, shiftIstDay } from "@/lib/ist-date-time";
import { hseModules, type HseAlert, type HseAlertLevel, type HseModule, type HseReport, type HseRow, type PermitStatus } from "@/lib/hse";
import { HseTable, message } from "./hse-register";

type Metrics = HseReport["metrics"];
type ReportModule = HseModule | "permits";
type MonthRow = Record<string, string | number>;
const labels: Record<ReportModule, string> = { permits: "Work Permits", ...hseModules };

const levels: Record<HseAlertLevel, { label: string; icon: LucideIcon; badge: string; edge: string }> = {
  critical: { label: "Critical", icon: AlertOctagon, edge: "border-l-destructive!",
    badge: "border-red-300 bg-red-50 text-red-900 dark:border-red-800 dark:bg-red-950 dark:text-red-100" },
  warning: { label: "Warning", icon: AlertTriangle, edge: "border-l-amber-500!",
    badge: "border-amber-300 bg-amber-50 text-amber-900 dark:border-amber-800 dark:bg-amber-950 dark:text-amber-100" },
  review: { label: "For review", icon: Clock3, edge: "border-l-blue-500!",
    badge: "border-blue-300 bg-blue-50 text-blue-900 dark:border-blue-800 dark:bg-blue-950 dark:text-blue-100" },
};
const periods = { "30": "Last 30 days", "180": "Last 6 months", year: "This year", all: "All dates" } as const;
type Period = keyof typeof periods;

const count = (metrics: Metrics, ...keys: string[]) => keys.reduce((sum, key) => sum + (metrics[key] ?? 0), 0);
const pendingPermits = ["permits:Submitted", "permits:Under Review", "permits:Pending Approval"];

/** One line per module describing the work still in hand. */
const moduleSummary: Record<ReportModule, (metrics: Metrics) => string> = {
  permits: m => `${count(m, ...pendingPermits)} for review · ${count(m, "permits:Active")} active`,
  observations: m => `${count(m, "observations") - count(m, "observations:Closed")} open · ${count(m, "observations:Pending Verification")} to verify`,
  equipment: m => `${count(m, "equipment:Active")} active`,
  inspections: m => `${count(m, "current-inspections:Valid")} valid · ${count(m, "current-inspections:Expiring Soon")} expiring`,
  incidents: m => `${count(m, "incidents") - count(m, "incidents:Closed")} open · ${count(m, "incidents:Under Investigation")} under investigation`,
  "near-misses": m => `${count(m, "near-misses") - count(m, "near-misses:Closed")} open`,
  training: m => `${count(m, "training:Completed")} completed · ${count(m, "training:Upcoming")} upcoming`,
  toolbox: m => `${count(m, "toolbox:Completed")} conducted`,
  hours: m => `${count(m, "person-hours").toLocaleString()} person-hours recorded`,
  sops: m => `${count(m, "sops:Published")} published · ${count(m, "sops:Under Review")} in review`,
};

function periodStart(period: Period) {
  if (period === "all") return "";
  if (period === "year") return `${istDateKey().slice(0, 4)}-01-01`;
  return istDateKey(shiftIstDay(new Date(), 1 - Number(period)));
}

/** Months without records still appear, so a gap never looks like continuity. */
function monthlyRows(trend: HseReport["trend"], start: string): MonthRow[] {
  const current = istDateKey().slice(0, 7);
  const byMonth = new Map(trend.map(row => [row.month, row]));
  const rows: MonthRow[] = [];
  const first = (start || trend[0]?.month || current).slice(0, 7);
  const date = new Date(`${first}-01T00:00:00Z`);
  for (let key = first; key <= current; key = date.toISOString().slice(0, 7)) {
    rows.push({ ...byMonth.get(key), month: date.toLocaleString("en-IN", { month: "short", year: "2-digit", timeZone: "UTC" }) });
    date.setUTCMonth(date.getUTCMonth() + 1);
  }
  return rows.slice(-12);
}

function Panel({ title, note, action, children }: { title: string; note?: string; action?: ReactNode; children: ReactNode }) {
  return <Card className="min-w-0 p-5">
    <div className="mb-4 flex flex-wrap items-start justify-between gap-2">
      <div><h2 className="font-semibold">{title}</h2>{note && <p className="text-xs text-muted-foreground">{note}</p>}</div>{action}
    </div>
    {children}
  </Card>;
}

function MonthlyChart({ title, note, rows, series }: {
  title: string; note: string; rows: MonthRow[]; series: [key: string, label: string][];
}) {
  const [table, setTable] = useState(false);
  const value = (row: MonthRow, key: string) => Number(row[key] ?? 0);
  const empty = rows.every(row => series.every(([key]) => !value(row, key)));
  return <Panel title={title} note={note} action={!empty &&
    <Button size="sm" variant="ghost" onClick={() => setTable(shown => !shown)}>{table ? "Show chart" : "Show table"}</Button>}>
    {empty ? <p className="flex h-56 items-center justify-center text-sm text-muted-foreground">No records in this period.</p>
      : table ? <div className="max-h-56 overflow-auto"><table className="w-full text-left text-sm">
        <thead><tr><th scope="col" className="px-3 py-2">Month</th>{series.map(([key, label]) => <th scope="col" className="px-3 py-2" key={key}>{label}</th>)}</tr></thead>
        <tbody className="divide-y">{rows.map(row => <tr key={row.month}><td className="px-3 py-2">{row.month}</td>
          {series.map(([key]) => <td className="px-3 py-2 tabular-nums" key={key}>{value(row, key).toLocaleString()}</td>)}</tr>)}</tbody>
      </table></div>
      : <div className="h-56 text-xs [--series-1:#257de0] [--series-2:#f47230] dark:[--series-1:#338ced] dark:[--series-2:#e76624]">
        <ResponsiveContainer width="100%" height="100%">
          <BarChart data={rows} barGap={2} margin={{ top: 4, right: 4, bottom: 0, left: 0 }}>
            <CartesianGrid vertical={false} stroke="var(--border)" />
            <XAxis dataKey="month" tickLine={false} axisLine={{ stroke: "var(--border)" }} tick={{ fill: "var(--muted-foreground)" }} />
            <YAxis width={44} allowDecimals={false} tickLine={false} axisLine={false} tick={{ fill: "var(--muted-foreground)" }}
              tickFormatter={(tick: number) => tick.toLocaleString()} />
            <Tooltip cursor={{ fill: "var(--muted)", opacity: 0.6 }} formatter={(amount: number) => amount.toLocaleString()}
              contentStyle={{ background: "var(--card)", border: "1px solid var(--border)", borderRadius: 8 }}
              itemStyle={{ color: "var(--foreground)" }} labelStyle={{ color: "var(--foreground)", fontWeight: 600 }} />
            {series.length > 1 && <Legend iconType="circle" iconSize={8} formatter={label => <span className="text-foreground">{label}</span>} />}
            {series.map(([key, label], index) => <Bar key={key} dataKey={(row: MonthRow) => value(row, key)} name={label}
              fill={`var(--series-${index + 1})`} maxBarSize={24} radius={[4, 4, 0, 0]} isAnimationActive={false} />)}
          </BarChart>
        </ResponsiveContainer>
      </div>}
  </Panel>;
}

export function HseDashboard() {
  const navigate = useNavigate();
  const [period, setPeriod] = useState<Period>("180");
  const [location, setLocation] = useState("");
  const [plant, setPlant] = useState("");
  const [area, setArea] = useState("");
  const [level, setLevel] = useState<"" | HseAlertLevel>("");
  const [showAll, setShowAll] = useState(false);
  const [data, setData] = useState<HseReport>();
  const [updated, setUpdated] = useState<Date>();
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState("");
  const [refresh, setRefresh] = useState(0);
  const start = periodStart(period);

  useEffect(() => {
    let current = true;
    setBusy(true);
    const query = new URLSearchParams({ snapshot: "true" });
    for (const [key, value] of Object.entries({ start, location, plant, area })) if (value.trim()) query.set(key, value.trim());
    const timer = window.setTimeout(() => {
      void api.getHseReport(query)
        .then(result => { if (current) { setData(result); setUpdated(new Date()); setError(""); } })
        .catch(failure => { if (current) setError(message(failure)); })
        .finally(() => { if (current) setBusy(false); });
    }, location || plant || area ? 250 : 0);
    return () => { current = false; window.clearTimeout(timer); };
  }, [start, location, plant, area, refresh]);
  useEffect(() => {
    const timer = window.setInterval(() => setRefresh(value => value + 1), 60_000);
    return () => window.clearInterval(timer);
  }, []);

  const now = data?.snapshot?.metrics ?? {};
  const alerts: HseAlert[] = data?.snapshot?.attention ?? [];
  const totals = data?.snapshot?.alert_counts ?? { critical: 0, warning: 0, review: 0 };
  const totalAlerts = totals.critical + totals.warning + totals.review;
  const matching = alerts.filter(alert => !level || alert.level === level);
  const matchingTotal = level ? totals[level] : totalAlerts;
  const shown = showAll ? matching : matching.slice(0, 6);
  const rows = monthlyRows(data?.trend ?? [], start);
  const today = istDateKey();
  const open = (row: HseRow) => void navigate({ to: "/hse", search: { tab: row.module, reference: row.number } });
  const report = (extra: { module?: ReportModule; status?: string; attention?: string }) =>
    ({ tab: "reports" as const, location: location || undefined, plant: plant || undefined, area: area || undefined, ...extra });
  const notices = [...(data?.permit_notices ?? []), ...(data?.overdue_action_reminders ?? []), ...(data?.inspection_reminders ?? [])].slice(0, 5);
  const overdue = count(now, "observations:Overdue", "incidents:Overdue", "near-misses:Overdue");
  // Work permits are run by the site. Head Admin follows them here; the Safety Engineer does not.
  const showPermits = !isSafetyEngineer();
  const modules = (Object.keys(labels) as ReportModule[]).filter(module => showPermits || module !== "permits");
  const unsafeCertificates = count(now, "current-inspections:Expired", "current-inspections:Failed");

  const kpis: { label: string; value: number; note: string; icon: LucideIcon; alert?: boolean; search: ReturnType<typeof report> }[] = [
    ...!showPermits ? [] : [{ label: "Permits awaiting review", value: count(now, ...pendingPermits), icon: ClipboardList,
      note: `${count(now, "permits:Active")} active · ${count(now, "permits:Expiring soon")} expiring soon`,
      search: report({ module: "permits", status: "Pending review" }) }],
    { label: "Open incidents", value: count(now, "incidents") - count(now, "incidents:Closed"), icon: Siren,
      note: `${count(now, "incidents:Under Investigation")} under investigation`, search: report({ module: "incidents" }) },
    { label: "Overdue actions", value: overdue, icon: Timer, alert: overdue > 0,
      note: `${count(now, "observations:Pending Verification", "incidents:Pending Verification", "near-misses:Pending Verification")} awaiting verification`,
      search: report({ attention: "Closure overdue" }) },
    { label: "Certificates at risk", value: count(now, "current-inspections:Expiring Soon") + unsafeCertificates, icon: ShieldAlert,
      alert: unsafeCertificates > 0, note: `${unsafeCertificates} expired or failed · ${count(now, "current-inspections:Valid")} valid`,
      search: report({ module: "inspections" }) },
    { label: "Person-hours this month", value: count(now, "person-hours:month"), icon: Clock3,
      note: `${count(now, "person-hours").toLocaleString()} in total`, search: report({ module: "hours" }) },
    { label: "Near misses", value: count(now, "near-misses"), icon: AlertTriangle,
      note: `${count(now, "near-misses") - count(now, "near-misses:Closed")} open · ${count(now, "near-misses:Closed")} closed`, search: report({ module: "near-misses" }) },
    { label: "Trainings completed", value: count(now, "training:Completed"), icon: GraduationCap,
      note: `${count(now, "training:Attendance")} attended · ${count(now, "training:Upcoming")} upcoming`, search: report({ module: "training" }) },
    { label: "Toolbox talks", value: count(now, "toolbox:Completed"), icon: Users,
      note: `${count(now, "toolbox:Attendance")} attended`, search: report({ module: "toolbox" }) },
    { label: "Observations", value: count(now, "observations"), icon: Eye, alert: count(now, "observations:Overdue") > 0,
      note: `${count(now, "observations:Closed")} closed · ${count(now, "observations:Overdue")} overdue`, search: report({ module: "observations" }) },
  ];
  const permitTypes = Object.entries(data?.snapshot?.permits_by_type ?? {});
  const typeColumns: [string, PermitStatus[]][] = [["Open", ["Draft", "Returned for Correction", "Submitted", "Under Review", "Pending Approval", "Approved", "Authorized Issue"]],
    ["Active", ["Active", "Suspended", "Completion Review"]], ["Closed", ["Closed"]], ["Expired", ["Expired"]], ["Rejected or cancelled", ["Rejected", "Cancelled"]]];
  const stages: [string, string[]][] = [["Draft or returned", ["permits:Draft", "permits:Returned for Correction"]], ["Awaiting review", pendingPermits],
    ["Approved", ["permits:Approved", "permits:Authorized Issue"]], ["Active", ["permits:Active"]], ["Suspended", ["permits:Suspended"]],
    ["Completion review", ["permits:Completion Review"]], ["Closed", ["permits:Closed"]], ["Expired", ["permits:Expired"]],
    ["Rejected or cancelled", ["permits:Rejected", "permits:Cancelled"]]];
  const largestStage = Math.max(1, ...stages.map(([, keys]) => count(now, ...keys)));

  return <AppShell title="HSE Dashboard" subtitle="Live safety status, alerts and trends."
    actions={<>
      <Button size="icon" variant="outline" aria-label="Refresh HSE data" disabled={busy} onClick={() => setRefresh(value => value + 1)}>
        <RefreshCw className={`size-4 ${busy ? "animate-spin" : ""}`} /></Button>
      <Button asChild><Link to="/hse" search={{ tab: "reports" }}>Open reports</Link></Button>
    </>}>
    <div className="space-y-5" aria-busy={busy}>
      <section aria-label="Dashboard filters" className="flex flex-wrap items-end gap-3 rounded-xl border bg-card p-4">
        <label className="grid gap-1 text-sm">Trend period<select value={period} onChange={event => setPeriod(event.target.value as Period)}
          className="h-10 w-48 rounded-lg border bg-background px-3 text-sm">
          {Object.entries(periods).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></label>
        {([["Location", location, setLocation], ["Plant", plant, setPlant], ["Area", area, setArea]] as const).map(([label, value, change]) =>
          <label className="min-w-36 flex-1 text-sm" key={label}>{label}
            <Input className="mt-1" value={value} placeholder="All" onChange={event => change(event.target.value)} /></label>)}
        <p className="pb-2 text-xs text-muted-foreground">{updated
          ? `Updated ${updated.toLocaleTimeString("en-IN", { timeZone: "Asia/Kolkata", hour: "2-digit", minute: "2-digit" })} IST ` : "Loading…"}</p>
      </section>
      {error && <p role="alert" className="rounded-lg border border-destructive bg-card p-3 text-sm text-destructive">
        {data ? `Showing the last loaded data. ${error}` : error}</p>}
      {data && <>
        <section aria-label="Safety status" className={`flex flex-wrap items-center gap-4 rounded-xl border border-l-4 bg-card p-5 ${
          totals.critical ? "border-l-destructive!" : totalAlerts ? "border-l-amber-500!" : "border-l-success!"}`}>
          <span aria-hidden="true" className={`rounded-xl p-3 ${totals.critical ? "bg-destructive text-destructive-foreground" : "bg-primary-soft text-primary"}`}>
            {totals.critical ? <Siren className="size-6" /> : totalAlerts ? <Bell className="size-6" /> : <CheckCircle2 className="size-6" />}</span>
          <div className="min-w-0 flex-1 basis-52">
            <p className="text-lg font-semibold">{totals.critical ? `${totals.critical} critical ${totals.critical === 1 ? "alert needs" : "alerts need"} action now`
              : totalAlerts ? "No critical alerts" : "No open alerts"}</p>
            <p className="text-sm text-muted-foreground">{totalAlerts
              ? `${totals.warning} ${totals.warning === 1 ? "warning" : "warnings"} · ${totals.review} for review` : "Nothing recorded currently needs attention."}</p>
          </div>
          {totalAlerts > 0 && <Button asChild variant={totals.critical ? "destructive" : "outline"}>
            <a href="#hse-alerts" onClick={event => {
              event.preventDefault();
              setLevel(totals.critical ? "critical" : "");
              document.getElementById("hse-alerts")?.scrollIntoView({ behavior: "smooth" });
            }}>{totals.critical ? "View critical alerts" : "View alerts"}</a></Button>}
        </section>

        <section aria-label="Key figures" className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-5">
          {kpis.map(({ label, value, note, icon: Icon, alert, search }) => <Link key={label} to="/hse" search={search}
            className={`rounded-xl border bg-card p-4 shadow-sm transition-shadow hover:shadow-md ${alert ? "border-destructive!" : ""}`}>
            <div className="flex items-start justify-between gap-2"><p className="text-sm font-medium text-muted-foreground">{label}</p>
              <Icon aria-hidden="true" className={`size-5 shrink-0 ${alert ? "text-destructive" : "text-primary"}`} /></div>
            <p className="mt-2 text-3xl font-bold">{value.toLocaleString()}</p>
            <p className="mt-1 text-xs text-muted-foreground">{note}</p>
          </Link>)}
        </section>

        <div className="grid items-start gap-5 xl:grid-cols-3">
          <div id="hse-alerts" className="min-w-0 scroll-mt-20 xl:col-span-2"><Panel title="Alert centre" note="Most urgent first, across all dates"
            action={<div className="flex flex-wrap gap-1" role="group" aria-label="Filter alerts">
              {(["", "critical", "warning", "review"] as const).map(key => <Button key={key} size="sm" variant={level === key ? "default" : "outline"}
                aria-pressed={level === key} onClick={() => { setLevel(key); setShowAll(false); }}>
                {key ? levels[key].label : "All"} {key ? totals[key] : totalAlerts}</Button>)}
            </div>}>
            {shown.length ? <ul className="space-y-2">{shown.map(alert => {
              const { icon: Icon, label, badge, edge } = levels[alert.level];
              return <li key={alert.id}><button type="button" onClick={() => open(alert)}
                className={`flex w-full flex-wrap items-center gap-3 rounded-lg border border-l-4 p-3 text-left text-sm hover:bg-muted ${edge}`}>
                <span className={`inline-flex w-28 shrink-0 items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs font-semibold ${badge}`}>
                  <Icon aria-hidden="true" className="size-3.5" />{label}</span>
                <span className="min-w-0 flex-1 basis-52"><span className="block font-semibold">{alert.title}</span>
                  <span className="block break-words text-xs text-muted-foreground">{alert.reason} · {labels[alert.module]} · {alert.location}</span></span>
                {alert.due && <span className="shrink-0 text-xs">{alert.due < today ? "Was due" : "Due"} {formatIstDate(alert.due)}</span>}
                <ArrowRight aria-hidden="true" className="size-4 shrink-0 text-muted-foreground" />
              </button></li>;
            })}</ul> : <p className="flex items-center gap-2 rounded-lg border border-dashed p-6 text-sm text-muted-foreground">
              <CheckCircle2 aria-hidden="true" className="size-5 text-success" /> No alerts in this view.</p>}
            {matching.length > 6 && <Button className="mt-3" size="sm" variant="ghost" onClick={() => setShowAll(value => !value)}>
              {showAll ? "Show fewer" : `Show ${matching.length} alerts`}</Button>}
            {showAll && matchingTotal > matching.length && <p className="mt-2 text-xs text-muted-foreground">
              Showing the {matching.length} most urgent of {matchingTotal}. Use reports for the full list.</p>}
          </Panel></div>
          <div className="space-y-5">
            {isSafetyEngineer() && <Panel title="Go to register"><div className="grid gap-2">
              {([["incidents", "Incidents and accidents"], ["near-misses", "Near misses"], ["observations", "Plant observations"]] as const).map(([tab, label]) =>
                <Button key={tab} asChild variant="outline" className="justify-between"><Link to="/hse" search={{ tab }}>{label} <ArrowRight className="size-4" /></Link></Button>)}
            </div></Panel>}
            <Panel title="Notifications" note="Latest automatic reminders">
              {notices.length ? <ul className="divide-y">{notices.map(notice => <li key={notice.id} className="flex gap-2 py-2 text-sm">
                <Bell aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-primary" /><span className="min-w-0 break-words">
                  {notice.link ? <a className="hover:underline" href={notice.link}>{notice.message}</a> : notice.message}</span></li>)}</ul>
                : <p className="text-sm text-muted-foreground">No reminders sent yet.</p>}
            </Panel>
          </div>
        </div>

        <div className="grid gap-5 lg:grid-cols-2">
          <MonthlyChart title="Incidents and near misses" note={periods[period]} rows={rows} series={[["incidents", "Incidents and accidents"], ["near-misses", "Near misses"]]} />
          <MonthlyChart title="Observations reported and closed" note={periods[period]} rows={rows} series={[["observations", "Reported"], ["observation-closures", "Closed"]]} />
          <MonthlyChart title="Person-hours worked" note={periods[period]} rows={rows} series={[["person-hours", "Person-hours"]]} />
          {showPermits && <Panel title="Work permits by stage" note="Current status">
            <ul className="space-y-2.5 [--series-1:#257de0] dark:[--series-1:#338ced]">{stages.map(([label, keys]) => {
              const value = count(now, ...keys);
              return <li key={label} className="grid grid-cols-[9.5rem_1fr_2.5rem] items-center gap-3 text-sm"><span>{label}</span>
                <span className="h-3" aria-hidden="true"><span className="block h-full rounded-r bg-[var(--series-1)]" style={{ width: `${value / largestStage * 100}%` }} /></span>
                <strong className="text-right tabular-nums">{value.toLocaleString()}</strong></li>;
            })}</ul>
          </Panel>}
        </div>

        {showPermits && <Panel title="Work permit status by type" note="Current status across all dates">
          {permitTypes.length ? <div className="overflow-x-auto"><table className="w-full min-w-[560px] text-left text-sm">
            <thead><tr><th scope="col" className="px-3 py-2.5">Permit type</th>{typeColumns.map(([label]) => <th scope="col" className="px-3 py-2.5" key={label}>{label}</th>)}</tr></thead>
            <tbody className="divide-y">{permitTypes.map(([name, statuses]) => <tr key={name}><td className="px-3 py-2.5 font-semibold">{name}</td>
              {typeColumns.map(([label, states]) => <td className="px-3 py-2.5 tabular-nums" key={label}>{states.reduce((sum, state) => sum + (statuses[state] ?? 0), 0)}</td>)}</tr>)}</tbody>
          </table></div> : <p className="text-sm text-muted-foreground">No work permits recorded yet.</p>}
        </Panel>}

        <Panel title="Module overview" note="Current status across all dates">
          <div className="overflow-x-auto"><table className="w-full min-w-[640px] text-left text-sm">
            <thead><tr>{["Module", "Records", "Current work", "Alerts", "Status"].map(label => <th scope="col" className="px-3 py-2.5" key={label}>{label}</th>)}</tr></thead>
            <tbody className="divide-y">{modules.map(module => {
              const counts = data.snapshot?.alerts_by_module?.[module];
              const worst = (["critical", "warning", "review"] as const).find(key => counts?.[key]);
              // Table rows keep a light background in both themes, so the badge does too.
              const Icon = worst ? levels[worst].icon : BadgeCheck;
              return <tr key={module}>
                <td className="px-3 py-2.5"><Link className="font-semibold text-primary hover:underline" to="/hse" search={{ tab: module }}>{labels[module]}</Link></td>
                <td className="px-3 py-2.5 tabular-nums">{count(now, module).toLocaleString()}</td>
                <td className="px-3 py-2.5">{moduleSummary[module](now)}</td>
                <td className="px-3 py-2.5 tabular-nums">{counts ? counts.critical + counts.warning + counts.review : 0}</td>
                <td className="px-3 py-2.5">{worst || count(now, module) ? <span className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs font-semibold ${worst ? levels[worst].badge.replace(/ dark:\S+/g, "") : ""}`}>
                  <Icon aria-hidden="true" className="size-3.5" />{worst ? levels[worst].label : "No alerts"}</span> : <span className="text-muted-foreground">No records</span>}</td>
              </tr>;
            })}</tbody>
          </table></div>
        </Panel>

        <Panel title="Recent activity" note={periods[period]}><HseTable rows={data.recent} onView={open} /></Panel>
      </>}
    </div>
  </AppShell>;
}
