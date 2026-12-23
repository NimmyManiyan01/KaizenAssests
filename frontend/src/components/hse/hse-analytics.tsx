import { useNavigate } from "@tanstack/react-router";
import { useEffect, useState } from "react";
import { Download, RefreshCw } from "lucide-react";
import { toast } from "sonner";
import { AppShell } from "@/components/wms/app-shell";
import { StatCard } from "@/components/wms/primitives";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { api } from "@/lib/api-client";
import { isSafetyEngineer } from "@/lib/auth-utils";
import { hseModules, permitStatuses, type HseModule, type HseRecord, type HseReport, type HseRow } from "@/lib/hse";
import { HseTable, RecordDetails, message, selectClass } from "./hse-register";
import { hseIcon } from "./hse-icons";

const labels = { permits: "Work Permits", ...hseModules };
type ReportModule = keyof typeof labels;
type Filters = { module?: ReportModule; start?: string; end?: string; status?: string; location?: string; plant?: string; area?: string; attention?: string };
type Metric = [label: string, key: string];
const groups: { module: ReportModule; metrics: Metric[] }[] = [
  { module: "permits", metrics: [["Total", "permits"], ["Pending review", "permit-pending"],
    ["Active", "permits:Active"], ["Suspended", "permits:Suspended"], ["Expired", "permits:Expired"],
    ["Closed", "permits:Closed"], ["Expiring soon", "permits:Expiring soon"]] },
  { module: "observations", metrics: [["Total", "observations"], ["Open", "observations:Open"],
    ["In progress", "observations:In Progress"], ["Pending verification", "observations:Pending Verification"],
    ["Overdue", "observations:Overdue"], ["Closed", "observations:Closed"]] },
  { module: "equipment", metrics: [["Registered", "equipment"], ["Active", "equipment:Active"]] },
  { module: "inspections", metrics: [["Valid recorded certifications", "current-inspections:Valid"],
    ["Expiring", "current-inspections:Expiring Soon"], ["Expired", "current-inspections:Expired"],
    ["Failed", "current-inspections:Failed"], ["Pending", "current-inspections:Inspection Pending"]] },
  { module: "incidents", metrics: [["Total", "incidents"], ["Under investigation", "incidents:Under Investigation"],
    ["Corrective action", "incidents:Corrective Action"], ["Closed", "incidents:Closed"]] },
  { module: "near-misses", metrics: [["Total", "near-misses"], ["Open cases", "near-misses-open"],
    ["Overdue", "near-misses:Overdue"], ["Closed", "near-misses:Closed"]] },
  { module: "training", metrics: [["Sessions", "training"], ["Completed", "training:Completed"], ["Upcoming", "training:Upcoming"],
    ["Attendance", "training:Attendance"], ["Distinct participants", "training:Distinct participants"],
    ["Training person-hours", "training:Training person-hours"]] },
  { module: "toolbox", metrics: [["Conducted", "toolbox:Completed"], ["Attendance", "toolbox:Attendance"],
    ["Distinct participants", "toolbox:Distinct participants"]] },
  { module: "hours", metrics: [["Actual person-hours in range", "person-hours"], ["Incident-free person-hours", "incident-free-hours"]] },
  { module: "sops", metrics: [["Published", "sops:Published"], ["Pending review", "sops:Under Review"],
    ["Upcoming reviews", "sops:SOP review approaching"], ["Overdue reviews", "sops:SOP review overdue"]] },
];
const series = [
  { title:"Plant observations and closures", keys:["observations","observation-closures"], labels:["Reported","Closed"] },
  { title:"Incidents and near misses", keys:["incidents","near-misses"], labels:["Incidents and accidents","Near misses"] },
  { title:"Training and toolbox talks", keys:["training","toolbox"], labels:["Training","Toolbox talks"] },
  { title:"Actual person-hours", keys:["person-hours"], labels:["Person-hours"] },
];
const tones = ["bg-primary", "bg-teal-600", "bg-amber-500", "bg-violet-500"];
const statusBars = (data: HseReport, prefix: string) => Object.entries(data.metrics)
  .filter(([key]) => key.startsWith(prefix + ":"))
  .map(([key, value]) => ({ label: key.slice(prefix.length + 1), value: value ?? 0 }));

function Chart({ title, points }: { title: string; points: { label: string; value: number; tone?: string }[] }) {
  const max = Math.max(1, ...points.map(item => item.value));
  return <section className="rounded-xl border bg-card p-5 shadow-soft">
    <h2 className="mb-4 font-semibold">{title}</h2>
    {points.length ? <ul className="space-y-2">{points.map(item => <li key={item.label} className="grid grid-cols-[minmax(0,1.3fr)_minmax(0,1fr)_auto] items-center gap-2 text-xs">
      <span>{item.label}</span><span className="h-2 overflow-hidden rounded bg-muted" aria-hidden="true">
        <span className={`block h-full rounded ${item.tone ?? "bg-primary"}`} style={{width:`${item.value / max * 100}%`}} />
      </span><strong className="tabular-nums">{item.value.toLocaleString()}</strong>
    </li>)}</ul> : <p className="text-sm text-muted-foreground">No recorded data in this range.</p>}
  </section>;
}

export function HseAnalytics({ initial = {} }: { initial?: Filters }) {
  const navigate = useNavigate();
  // Work permits are run by the site. Head Admin reports on them; the Safety Engineer does not.
  const [showPermits] = useState(() => !isSafetyEngineer());
  const [config, setConfig] = useState<Awaited<ReturnType<typeof api.getHseRegisters>>>();
  const [module, setModule] = useState<"" | ReportModule>(initial.module === "permits" && !showPermits ? "" : initial.module ?? "");
  const [start, setStart] = useState(initial.start ?? "");
  const [end, setEnd] = useState(initial.end ?? "");
  const [status, setStatus] = useState(initial.status ?? "");
  const [location, setLocation] = useState(initial.location ?? "");
  const [plant, setPlant] = useState(initial.plant ?? "");
  const [area, setArea] = useState(initial.area ?? "");
  const [category, setCategory] = useState("");
  const [company, setCompany] = useState("");
  const [attention, setAttention] = useState(initial.attention ?? "");
  const [offset, setOffset] = useState(0);
  const [data, setData] = useState<HseReport>();
  const [detail, setDetail] = useState<HseRecord>();
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState("");
  const [refresh, setRefresh] = useState(0);
  const [exporting, setExporting] = useState(false);
  const query = new URLSearchParams(Object.fromEntries(Object.entries({
    module, start, end, status, location, plant, area, category, company, attention,
  }).filter(([,value]) => value)));
  const filters = query.toString();

  useEffect(() => { void api.getHseRegisters().then(setConfig).catch(error => toast.error(message(error))); }, []);
  useEffect(() => {
    let current = true;
    setBusy(true); setError("");
    const params = new URLSearchParams(filters);
    params.set("offset", String(offset));
    void api.getHseReport(params).then(result => { if (current) setData(result); })
      .catch(error => { if (current) { setData(undefined); setError(message(error)); } })
      .finally(() => { if (current) setBusy(false); });
    return () => { current = false; };
  }, [filters, offset, refresh]);

  function show(row: HseRow) {
    if (row.module === "permits") void navigate({ to:"/work-permits", search:{ reference:row.number } });
    else void api.getHseRecord(row.id).then(setDetail).catch(error => toast.error(message(error)));
  }
  async function exportReport(format: "pdf" | "xlsx", print = false) {
    const printer = print ? window.open("", "_blank") : null;
    if (print && !printer) { toast.error("Allow pop-ups to open the printable report."); return; }
    setExporting(true);
    try {
      const params = new URLSearchParams(filters); params.set("export", "true"); params.set("format", format);
      const url = URL.createObjectURL(await api.getHsePrivateFile(`reports?${params}`));
      if (printer) {
        printer.opener = null;
        printer.location.href = url;
      } else {
        const link = document.createElement("a"); link.href = url; link.download = `hse-${module || "general"}.${format}`; link.click();
      }
      window.setTimeout(() => URL.revokeObjectURL(url), 60_000);
    } catch (error) { printer?.close(); toast.error(message(error)); }
    finally { setExporting(false); }
  }
  const options = [...new Set([
    ...(module === "permits" ? permitStatuses : module ? config?.modules[module].statuses ?? [] :
      [...showPermits ? permitStatuses : [], ...Object.values(config?.modules ?? {}).flatMap(item => item.statuses)]),
    ...[status].filter(Boolean),
  ])];
  const metricValue = (values: HseReport["metrics"], key: string) => {
    if (key === "permit-pending") return ["Submitted", "Under Review", "Pending Approval"].reduce((sum, state) => sum + (values[`permits:${state}`] ?? 0), 0).toLocaleString();
    if (key === "near-misses-open") return ((values["near-misses"] ?? 0) - (values["near-misses:Closed"] ?? 0)).toLocaleString();
    return values[key] === null ? "N/A" : (values[key] ?? 0).toLocaleString();
  };
  const shownGroups = groups.filter(group => (!module || group.module === module) && (showPermits || group.module !== "permits"));

  return <AppShell title="HSE Reports & Analytics"
    subtitle="Review and export HSE records across the facility."
    actions={<><Button size="icon" variant="outline" aria-label="Refresh HSE data" disabled={busy} onClick={() => setRefresh(value => value + 1)}><RefreshCw className="size-4" /></Button>
      <Button disabled={busy || exporting || !data} onClick={() => void exportReport("pdf")}><Download className="size-4" /> Export PDF</Button>
          <Button disabled={busy || exporting || !data} onClick={() => void exportReport("xlsx")}>Export Excel</Button>
          <Button variant="outline" disabled={busy || exporting || !data} onClick={() => void exportReport("pdf", true)}>Open printable report</Button></>}>
    <div className="space-y-5" aria-busy={busy}>
      <section className="grid gap-3 rounded-xl border bg-card p-4 sm:grid-cols-2 xl:grid-cols-5">
        <label className="text-sm">Report<select aria-label="Report" className={selectClass} value={module} onChange={event => { setModule(event.target.value as typeof module); setStatus(""); setAttention(""); setOffset(0); }}>
          <option value="">General HSE Report — All Modules</option>{Object.entries(labels).filter(([key]) => showPermits || key !== "permits").map(([key,label]) => <option key={key} value={key}>{label}</option>)}
        </select></label>
        <label className="text-sm">Record date from<Input type="date" value={start} onChange={event => {setStart(event.target.value);setOffset(0);}} /></label>
        <label className="text-sm">Record date to<Input type="date" value={end} onChange={event => {setEnd(event.target.value);setOffset(0);}} /></label>
        <label className="text-sm">Status<select className={selectClass} value={status} onChange={event => {setStatus(event.target.value);setOffset(0);}}>
          <option value="">All statuses</option>{options.map(value => <option key={value}>{value}</option>)}
        </select></label>
        <label className="text-sm">Location<Input value={location} onChange={event => {setLocation(event.target.value);setOffset(0);}} placeholder="All locations" /></label>
        <label className="text-sm">Plant<Input value={plant} onChange={event => {setPlant(event.target.value);setOffset(0);}} /></label>
        <label className="text-sm">Area<Input value={area} onChange={event => {setArea(event.target.value);setOffset(0);}} /></label>
          <label className="text-sm">Category<Input value={category} onChange={event => {setCategory(event.target.value);setOffset(0);}} /></label>
          <label className="text-sm">Contractor / company<Input value={company} onChange={event => {setCompany(event.target.value);setOffset(0);}} /></label>
          {attention && <Button variant="outline" onClick={() => { setAttention(""); setOffset(0); }}>Clear attention filter · {attention}</Button>}
      </section>
      {error && <p role="alert" className="rounded-lg border p-3 text-sm text-destructive">{error}</p>}
      {busy && !data && <p role="status" className="text-sm text-muted-foreground">Loading HSE data…</p>}
      {data && <>
        <div className="grid gap-3 lg:grid-cols-2">
          {shownGroups.map(group => {
            return <section className="rounded-xl border bg-card p-4" key={group.module}>
              <h2 className="font-semibold">{labels[group.module]} <span className="text-xs font-normal text-muted-foreground">· Selected period</span></h2>
              <div className="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-3">
                {group.metrics.map(([label, key]) =>
                  <StatCard key={key} label={label} value={metricValue(data.metrics, key)} icon={hseIcon(label)} layout="horizontal" />)}
              </div>
            </section>;
          })}
        </div>
        {(!module || module === "hours") && <p className="rounded-lg border bg-muted p-3 text-sm">
          Incident-free person-hours are unavailable pending client-approved calculation rules.
        </p>}
        <div className="grid gap-4 lg:grid-cols-2">
          {!module && <>
            {showPermits && <Chart title="Work permit status" points={statusBars(data,"permits")} />}
            <Chart title="Current equipment inspection validity" points={statusBars(data,"current-inspections")} />
            {series.map(chart => <Chart key={chart.title} title={chart.title} points={data.trend.slice(-12).flatMap(month =>
              chart.keys.map((key, index) => ({label:`${month.month} · ${chart.labels[index]}`,value:Number(month[key] ?? 0),tone:tones[index]})))} />)}
          </>}
          {module && <>
            <Chart title="Status breakdown" points={statusBars(data,module).filter(item => options.includes(item.label))} />
            <Chart title={module === "hours" ? "Monthly person-hours" : "Monthly records"} points={data.trend.slice(-12).map(month =>
              ({label:month.month,value:Number(month[module === "hours" ? "person-hours" : module] ?? 0)}))} />
          </>}
        </div>
        {(!module || module === "incidents") && <Chart title="Incident classifications" points={statusBars(data, "incident-class")} />}
        {module === "inspections" && <section className="space-y-3 rounded-xl border bg-card p-5">
          {!!data.inspection_reminders?.length && <section className="mb-4 space-y-2">
            <h2 className="font-semibold">Inspection expiry notifications</h2>
            <ul>{data.inspection_reminders.map(row => <li className="text-sm" key={row.id}>{row.message}</li>)}</ul>
          </section>}
          {!!data.overdue_action_reminders?.length && <section className="mb-4 space-y-2">
            <h2 className="font-semibold">Overdue corrective action notifications</h2>
            <ul>{data.overdue_action_reminders.map(row => <li className="text-sm" key={row.id}>{row.message}</li>)}</ul>
          </section>}
          <h2 className="font-semibold">Requires attention</h2>
          {data.attention.length ? <ul className="divide-y">{data.attention.slice(0, 12).map(row =>
            <li key={row.id} className="flex flex-wrap justify-between gap-2 py-3 text-sm"><button onClick={() => show(row)} className="font-medium text-primary hover:underline">{row.number} · {row.title}</button><span>{row.reason}</span></li>)}</ul>
            : <p className="text-sm text-muted-foreground">No alerts in this view.</p>}
        </section>}
        <section className="space-y-3 rounded-xl border bg-card p-5">
          <h2 className="font-semibold">Detailed records</h2>
          <HseTable rows={data.items} onView={show} />
          <nav className="flex justify-end gap-3" aria-label="Report pages">
            <Button size="sm" variant="outline" disabled={busy || !offset} onClick={() => setOffset(value => value - 15)}>Previous</Button>
            <Button size="sm" variant="outline" disabled={busy || offset + 15 >= data.total} onClick={() => setOffset(value => value + 15)}>Next</Button>
          </nav>
        </section>
      </>}
    </div>
    {detail && config && <RecordDetails key={detail.id} spec={config.modules[detail.module as HseModule]} record={detail}
      canWrite={false} saved={setDetail} close={() => setDetail(undefined)} openRelated={show} onRevision={() => undefined} />}
  </AppShell>;
}
