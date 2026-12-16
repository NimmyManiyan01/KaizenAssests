import { Link, useNavigate } from "@tanstack/react-router";
import { useEffect, useState } from "react";
import { BarChart3, Download, RefreshCw, ShieldCheck } from "lucide-react";
import { toast } from "sonner";
import { AppShell } from "@/components/wms/app-shell";
import { StatCard } from "@/components/wms/primitives";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { api } from "@/lib/api-client";
import { hseModules, permitStatuses, type HseModule, type HseRecord, type HseReport, type HseRow } from "@/lib/hse";
import { HseTable, RecordDetails, message, selectClass } from "./hse-register";

const labels = { permits: "Work Permits", ...hseModules };
const dashboardMetrics: [string, string][] = [
  ["Incident-free person-hours", "incident-free-hours"], ["Actual person-hours", "person-hours"],
  ["Active work permits", "permits:Active"], ["Pending permit approvals", "permits:Pending Approval"], ["Expired permits", "permits:Expired"],
  ["Open plant observations", "open-observations"], ["Overdue observations", "observations:Overdue"], ["Closed observations", "observations:Closed"],
  ["Equipment records", "equipment"], ["Valid inspections", "current-inspections:Valid"], ["Expiring inspections", "current-inspections:Expiring Soon"],
  ["Expired inspections", "current-inspections:Expired"], ["Incidents and accidents", "incidents"], ["Near misses", "near-misses"],
  ["HSE training sessions", "training"], ["Employee training attendances", "employee-attendance"],
  ["Toolbox talks", "toolbox"], ["SOP records", "sops"],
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

export function HseAnalytics({ dashboard = false }: { dashboard?: boolean }) {
  const navigate = useNavigate();
  const [config, setConfig] = useState<Awaited<ReturnType<typeof api.getHseRegisters>>>();
  const [module, setModule] = useState<"" | HseModule | "permits">("");
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const [status, setStatus] = useState("");
  const [location, setLocation] = useState("");
  const [offset, setOffset] = useState(0);
  const [data, setData] = useState<HseReport>();
  const [detail, setDetail] = useState<HseRecord>();
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState("");
  const [refresh, setRefresh] = useState(0);
  const [exporting, setExporting] = useState(false);
  const query = new URLSearchParams(Object.fromEntries(Object.entries({ module, start, end, status, location }).filter(([,value]) => value)));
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
    if (row.module === "permits") void navigate({ to:"/hse", search:{ tab:"permits", reference:row.number } });
    else void api.getHseRecord(row.id).then(setDetail).catch(error => toast.error(message(error)));
  }
  async function exportReport() {
    setExporting(true);
    try {
      const params = new URLSearchParams(filters); params.set("export", "true");
      const url = URL.createObjectURL(await api.getHsePrivateFile(`reports?${params}`));
      const link = document.createElement("a"); link.href = url; link.download = `hse-${module || "general"}.csv`; link.click();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (error) { toast.error(message(error)); }
    finally { setExporting(false); }
  }
  const options = module === "permits" ? permitStatuses : module ? config?.modules[module].statuses ?? [] :
    [...new Set([...permitStatuses, ...Object.values(config?.modules ?? {}).flatMap(item => item.statuses)])];
  const metrics: [string, string][] = module && data ? [
    ["Records", String(data.total)], ...statusBars(data, module).map((item): [string, string] => [item.label, String(item.value)]),
  ] : dashboardMetrics.map(([label, key]) => {
    const value = key === "open-observations" ? (data?.metrics.observations ?? 0) - (data?.metrics["observations:Closed"] ?? 0) : data?.metrics[key];
    return [label, value == null && key === "incident-free-hours" ? "Unavailable" : (value ?? 0).toLocaleString()];
  });
  if (module === "hours" && data) {
    metrics.push(
      ["Actual person-hours", String(data.metrics["person-hours"] ?? 0)],
      ["Incident-free person-hours", data.metrics["incident-free-hours"] == null ? "Unavailable" : String(data.metrics["incident-free-hours"])],
    );
  }

  return <AppShell title={dashboard ? "HSE Dashboard" : "HSE Reports & Analytics"}
    subtitle={dashboard ? "Monitor permits, observations, inspections and site safety records." : "Review and export HSE records across the facility."}
    actions={<><Button size="icon" variant="outline" aria-label="Refresh HSE data" disabled={busy} onClick={() => setRefresh(value => value + 1)}><RefreshCw className="size-4" /></Button>
      {dashboard ? <Button asChild><Link to="/hse" search={{tab:"permits"}}>Work Permits</Link></Button> :
        <Button disabled={busy || exporting || !data} onClick={() => void exportReport()}><Download className="size-4" /> Export CSV</Button>}</>}>
    <div className="space-y-5" aria-busy={busy}>
      {!dashboard && <section className="grid gap-3 rounded-xl border bg-card p-4 sm:grid-cols-2 xl:grid-cols-5">
        <label className="text-sm">Report<select aria-label="Report" className={selectClass} value={module} onChange={event => { setModule(event.target.value as typeof module); setStatus(""); setOffset(0); }}>
          <option value="">General HSE Report — All Modules</option>{Object.entries(labels).map(([key,label]) => <option key={key} value={key}>{label}</option>)}
        </select></label>
        <label className="text-sm">From<Input type="date" value={start} onChange={event => {setStart(event.target.value);setOffset(0);}} /></label>
        <label className="text-sm">To<Input type="date" value={end} onChange={event => {setEnd(event.target.value);setOffset(0);}} /></label>
        <label className="text-sm">Status<select className={selectClass} value={status} onChange={event => {setStatus(event.target.value);setOffset(0);}}>
          <option value="">All statuses</option>{options.map(value => <option key={value}>{value}</option>)}
        </select></label>
        <label className="text-sm">Location<Input value={location} onChange={event => {setLocation(event.target.value);setOffset(0);}} placeholder="All locations" /></label>
      </section>}
      {error && <p role="alert" className="rounded-lg border p-3 text-sm text-destructive">{error}</p>}
      {busy && !data && <p role="status" className="text-sm text-muted-foreground">Loading HSE data…</p>}
      {data && <>
        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
          {metrics.map(([label,value], i) => <StatCard key={label} label={label} value={value} icon={i % 2 ? BarChart3 : ShieldCheck}
            tone={i % 4 === 0 ? "teal" : i % 4 === 1 ? "primary" : i % 4 === 2 ? "success" : "warning"} layout="horizontal" />)}
        </div>
        {(!module || module === "hours") && <p className="rounded-lg border bg-muted p-3 text-sm">
          {data.incident_free_from ? `Provisional incident-free hours count recorded person-hours from ${data.incident_free_from}.`
            : "Incident-free hours are unavailable until a reset date is configured. Actual person-hours are reported separately."}
        </p>}
        <div className="grid gap-4 lg:grid-cols-2">
          {!module && <>
            <Chart title="Work permit status" points={statusBars(data,"permits")} />
            <Chart title="Current equipment inspection validity" points={statusBars(data,"current-inspections")} />
            {series.map(chart => <Chart key={chart.title} title={chart.title} points={data.trend.slice(-12).flatMap(month =>
              chart.keys.map((key, index) => ({label:`${month.month} · ${chart.labels[index]}`,value:Number(month[key] ?? 0),tone:tones[index]})))} />)}
          </>}
          {module && <>
            <Chart title="Status breakdown" points={statusBars(data,module)} />
            <Chart title={module === "hours" ? "Monthly person-hours" : "Monthly records"} points={data.trend.slice(-12).map(month =>
              ({label:month.month,value:Number(month[module === "hours" ? "person-hours" : module] ?? 0)}))} />
          </>}
        </div>
        {(dashboard || module === "inspections") && <section className="space-y-3 rounded-xl border bg-card p-5">
          <h2 className="font-semibold">Requires attention</h2>
          {data.attention.length ? <ul className="divide-y">{data.attention.map(row =>
            <li key={row.id} className="flex flex-wrap justify-between gap-2 py-3 text-sm"><button onClick={() => show(row)} className="font-medium text-primary hover:underline">{row.number} · {row.title}</button><span>{row.reason}</span></li>)}</ul>
            : <p className="text-sm text-muted-foreground">No alerts in this view.</p>}
        </section>}
        <section className="space-y-3 rounded-xl border bg-card p-5">
          <h2 className="font-semibold">{dashboard ? "Recent activity" : "Detailed records"}</h2>
          <HseTable rows={dashboard ? data.recent : data.items} onView={show} />
          {!dashboard && <nav className="flex justify-end gap-3" aria-label="Report pages">
            <Button size="sm" variant="outline" disabled={busy || !offset} onClick={() => setOffset(value => value - 15)}>Previous</Button>
            <Button size="sm" variant="outline" disabled={busy || offset + 15 >= data.total} onClick={() => setOffset(value => value + 15)}>Next</Button>
          </nav>}
        </section>
      </>}
    </div>
    {detail && config && <RecordDetails key={detail.id} spec={config.modules[detail.module as HseModule]} record={detail}
      canWrite={false} saved={setDetail} close={() => setDetail(undefined)} openRelated={show} onRevision={() => undefined} />}
  </AppShell>;
}
