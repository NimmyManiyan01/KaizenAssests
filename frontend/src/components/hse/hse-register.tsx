import { useEffect, useState, type FormEvent } from "react";
import { MoreHorizontal, Plus, RefreshCw, ShieldCheck } from "lucide-react";
import { toast } from "sonner";
import { AppShell } from "@/components/wms/app-shell";
import { StatCard } from "@/components/wms/primitives";
import { AdminTablePagination } from "@/components/admin/admin-table-pagination";
import { PackageQrActions } from "@/components/wms/package-qr-actions";
import { FgQrInput } from "@/components/wms/fg-qr-input";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { api } from "@/lib/api-client";
import { formatIstDate, istDateKey, shiftIstDay } from "@/lib/ist-date-time";
import { hseModules, type HseDefinition, type HseModule, type HseRecord, type HseRegisterPage, type HseRow } from "@/lib/hse";

export const selectClass = "h-10 w-full rounded-lg border bg-background px-3 text-sm";
export const message = (error: unknown) => error instanceof Error ? error.message : "Unable to complete the request";
const next: Record<string, Record<string, string>> = {
  observations: {Open:"Assigned", Assigned:"In Progress", "In Progress":"Verification", Verification:"Closed", Closed:"Open"},
  incidents: {Reported:"Investigating", Investigating:"Corrective Action", "Corrective Action":"Closed", Closed:"Investigating"},
  "near-misses": {Reported:"Investigating", Investigating:"Corrective Action", "Corrective Action":"Closed", Closed:"Investigating"},
  sops: {Draft:"Published"},
};
const attachmentLabel: Record<string, string> = { photos:"Photographs", documents:"Supporting documents", closure:"Closure evidence",
  certificate:"Certificate", attendance:"Attendance sheet", sop:"SOP PDF" };

export function HseStatus({ status }: { status: string }) {
  const alert = ["Critical", "Expired", "Failed", "Overdue"].includes(status);
  return <Badge variant={alert ? "destructive" : "outline"}>{status}</Badge>;
}

export function HseTable({ rows, onView, canEdit, onEdit }: {
  rows: HseRow[]; onView: (row: HseRow) => void; canEdit?: boolean; onEdit?: (row: HseRow) => void;
}) {
  if (!rows.length) return <p className="rounded-xl border border-dashed p-8 text-center text-sm text-muted-foreground">No matching HSE records.</p>;
  return <div className="overflow-x-auto rounded-xl border"><table className="w-full min-w-[650px] text-left text-sm">
    <thead className="bg-primary text-primary-foreground"><tr>{["Reference", "Record", "Location / area", "Date", "Status", "Actions"].map(label =>
      <th key={label} scope="col" className="px-4 py-3">{label}</th>)}</tr></thead>
    <tbody className="divide-y">{rows.map(row => <tr key={row.id}>
      <td className="px-4 py-3"><button type="button" onClick={() => onView(row)} className="font-mono text-xs font-semibold text-primary hover:underline">{row.number}</button></td>
      <td className="px-4 py-3 font-medium">{row.title}</td><td className="px-4 py-3">{row.location}</td>
      <td className="px-4 py-3">{formatIstDate(row.event_date)}</td><td className="px-4 py-3"><HseStatus status={row.status} /></td>
      <td className="px-4 py-3"><DropdownMenu><DropdownMenuTrigger asChild>
        <Button size="icon" variant="ghost" aria-label={`Actions for ${row.number}`}><MoreHorizontal /></Button>
      </DropdownMenuTrigger><DropdownMenuContent align="end">
        <DropdownMenuItem onSelect={() => onView(row)}>View Details</DropdownMenuItem>
        {canEdit && !["Closed","Published","Superseded"].includes(row.status) && <DropdownMenuItem onSelect={() => onEdit?.(row)}>Edit</DropdownMenuItem>}
      </DropdownMenuContent></DropdownMenu></td>
    </tr>)}</tbody>
  </table></div>;
}

async function findEquipment() {
  const rows: HseRow[] = [];
  for (let offset = 0; ; offset += 15) {
    const result = await api.getHseRegister("equipment", new URLSearchParams({ offset: String(offset) }));
    rows.push(...result.items);
    if (rows.length >= result.total || !result.items.length) return rows;
  }
}

function RecordForm({ module, spec, record, revision, close, saved }: {
  module: HseModule; spec: HseDefinition; record?: HseRecord; revision?: HseRecord;
  close: () => void; saved: (record: HseRecord) => void;
}) {
  const initial = record ?? revision;
  const [equipment, setEquipment] = useState<HseRow[]>([]);
  const [error, setError] = useState("");
  const [purpose, setPurpose] = useState(spec.files[0] ?? "");
  const [files, setFiles] = useState<File[]>([]);
  const [saving, setSaving] = useState(false);
  useEffect(() => {
    if (module === "inspections") void findEquipment().then(setEquipment).catch(error => setError(message(error)));
  }, [module]);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSaving(true);
    setError("");
    const fields = new FormData(event.currentTarget);
    const data = Object.fromEntries(spec.fields.map(field => [field.key, fields.get(field.key)]));
    const body = new FormData();
    body.append("payload", JSON.stringify({
      title: fields.get("record_title") ?? "", location: fields.get("record_location") ?? "",
      event_date: fields.get("record_date"), status: fields.get("record_status") ?? "",
      related_id: fields.get("record_equipment") || revision?.id || record?.related_id || null, data,
    }));
    body.append("purpose", purpose);
    files.forEach(file => body.append("files", file));
    try {
      saved(await api.saveHseRecord(module, body, record?.id));
      toast.success("HSE record saved");
    } catch (error) {
      setError(message(error));
    } finally {
      setSaving(false);
    }
  }

  return <Dialog open onOpenChange={open => { if (!open && !saving) close(); }}><DialogContent className="flex max-h-[90dvh] max-w-3xl flex-col overflow-hidden">
    <DialogHeader><DialogTitle>{revision ? "New SOP Revision" : record ? "Edit HSE Record" : "Create HSE Record"}</DialogTitle>
      <DialogDescription>{spec.label}. Fields marked * are required.</DialogDescription></DialogHeader>
    <form onSubmit={submit} className="min-h-0 overflow-auto space-y-4 p-1">
      <fieldset disabled={saving} className="grid gap-4 sm:grid-cols-2">
        {spec.title_label && <label className="space-y-1 text-sm">{spec.title_label} *<Input name="record_title" required maxLength={180} defaultValue={initial?.title} /></label>}
        {spec.location_label && <label className="space-y-1 text-sm">{spec.location_label} *<Input name="record_location" required maxLength={180} defaultValue={initial?.location} /></label>}
        <label className="space-y-1 text-sm">{spec.date_label} *<Input name="record_date" type="date" required defaultValue={initial?.event_date ?? istDateKey()} /></label>
        {module === "inspections" && <label className="space-y-1 text-sm">Equipment *
          <select className={selectClass} name="record_equipment" required defaultValue={initial?.related_id ?? ""}>
            <option value="">Select equipment</option>{equipment.map(row => <option key={row.id} value={row.id}>{row.number} · {row.title}</option>)}
          </select></label>}
        {(module === "equipment" || module === "training") && <label className="space-y-1 text-sm">Status
          <select className={selectClass} name="record_status" defaultValue={record?.status}>
            {spec.statuses.map(status => <option key={status}>{status}</option>)}
          </select></label>}
        {spec.fields.map(field => {
          const value = revision && field.key === "version" ? "" : initial?.data[field.key];
          const long = field.kind === "textarea" || field.kind === "people";
          const number = ["positive","count","hours"].includes(field.kind);
          const inputType = number ? "number" : ["date","time"].includes(field.kind) ? field.kind : "text";
          return <label key={field.key} className={`space-y-1 text-sm ${long ? "sm:col-span-2" : ""}`}>
            {field.label}{field.required ? " *" : ""}
            {field.kind === "select" ? <select className={selectClass} name={field.key} required={field.required} defaultValue={value ?? ""}>
              <option value="">Select</option>{field.options.map(option => <option key={option}>{option}</option>)}
            </select> : long ? <Textarea name={field.key} required={field.required} maxLength={4000} defaultValue={value} />
              : <Input name={field.key} required={field.required} defaultValue={value} type={inputType}
                  min={number ? (field.kind === "positive" ? 1 : 0) : undefined}
                  step={number ? field.kind === "hours" ? "0.01" : "1" : undefined} maxLength={180} />}
          </label>;
        })}
        {!!spec.files.length && <div className="space-y-2 rounded-lg border p-3 sm:col-span-2">
          <label className="block space-y-1 text-sm">Attachment category
            <select className={selectClass} value={purpose} onChange={event => { setPurpose(event.target.value); setFiles([]); }}>
              {spec.files.map(file => <option key={file} value={file}>{attachmentLabel[file]}</option>)}
            </select></label>
          <label className="block space-y-1 text-sm">Files (optional, up to 2 MB each)
            <Input key={purpose} type="file" multiple={purpose !== "sop"} accept={purpose === "sop" ? ".pdf" : purpose === "photos" ? ".jpg,.jpeg,.png" : ".jpg,.jpeg,.png,.pdf"}
              onChange={event => setFiles(Array.from(event.target.files ?? []))} /></label>
        </div>}
      </fieldset>
      {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
      <DialogFooter><Button type="button" variant="outline" onClick={close} disabled={saving}>Cancel</Button>
        <Button type="submit" disabled={saving}>{saving ? "Saving…" : "Save Record"}</Button></DialogFooter>
    </form>
  </DialogContent></Dialog>;
}

export function RecordDetails({ record, spec, canWrite, saved, close, openRelated, onRevision }: {
  record: HseRecord; spec: HseDefinition; canWrite: boolean; saved: (record: HseRecord) => void; close: () => void;
  openRelated: (row: HseRow) => void; onRevision: () => void;
}) {
  const [preview, setPreview] = useState<{url: string; name: string; media: string} | null>(null);
  const [busy, setBusy] = useState(false);
  const [remarks, setRemarks] = useState("");
  const [confirmation, setConfirmation] = useState(false);
  const [error, setError] = useState("");
  const target = canWrite ? next[record.module]?.[record.status] : undefined;
  useEffect(() => () => { if (preview) URL.revokeObjectURL(preview.url); }, [preview]);
  async function viewFile(file: HseRecord["attachments"][number], download: boolean) {
    try {
      const blob = await api.getHsePrivateFile(`records/${record.id}/files/${file.id}`);
      const url = URL.createObjectURL(blob);
      if (!download) setPreview({ url, name: file.name, media: file.media_type });
      else {
        const link = document.createElement("a"); link.href = url; link.download = file.name; link.click();
        window.setTimeout(() => URL.revokeObjectURL(url), 1000);
      }
    } catch (error) { setError(message(error)); }
  }
  return <Dialog open onOpenChange={open => { if (!open && !busy) close(); }}><DialogContent className="flex max-h-[90dvh] max-w-4xl flex-col overflow-hidden">
    <DialogHeader><DialogTitle>{record.number} · {record.title}</DialogTitle><DialogDescription>{spec.label} · {record.location}</DialogDescription></DialogHeader>
    <div className="min-h-0 overflow-auto space-y-4 pr-1">
      <div className="flex gap-3 text-sm"><HseStatus status={record.status} /><span>{formatIstDate(record.event_date)}</span><span>Recorded by {record.created_by}</span></div>
      {record.sensitive_restricted && <p className="rounded-lg bg-muted p-3 text-sm">Sensitive incident details and evidence are available to Safety Engineers.</p>}
      <dl className="grid gap-3 rounded-xl border bg-muted/20 p-4 sm:grid-cols-2">
        {spec.fields.filter(field => record.data[field.key] !== undefined).map(field =>
          <div key={field.key} className={field.kind === "textarea" ? "sm:col-span-2" : ""}><dt className="text-xs text-muted-foreground">{field.label}</dt>
          <dd className="whitespace-pre-wrap break-words text-sm font-medium">{record.data[field.key]}</dd></div>)}
        {record.data.total_hours !== undefined && <div><dt>Total actual person-hours</dt><dd className="font-semibold">{record.data.total_hours}</dd></div>}
        {record.data.reopen_reason && <div><dt>Reopened because</dt><dd className="whitespace-pre-wrap text-sm">{record.data.reopen_reason}</dd></div>}
        {record.module === "training" && <div><dt>Total participants</dt><dd className="font-semibold">{Number(record.data.employees) + Number(record.data.contractors)}</dd></div>}
      </dl>
      {record.qr && <div className="max-w-sm"><PackageQrActions inline packageNumber={record.qr} reference={record.number} title="Equipment QR" /></div>}
      {record.attachments.map(file => <div key={file.id} className="flex flex-wrap items-center gap-2 rounded-lg border p-3">
        <span className="min-w-0 flex-1 break-all text-sm">{file.name} · {attachmentLabel[file.purpose]}</span>
        <Button size="sm" variant="outline" onClick={() => void viewFile(file, false)}>Preview</Button>
        <Button size="sm" variant="outline" onClick={() => void viewFile(file, true)}>Download</Button>
      </div>)}
      {preview && <section className="space-y-2 rounded-lg border p-3">
        <div className="flex items-center justify-between gap-3"><h3 className="break-all font-semibold">{preview.name}</h3><Button size="sm" variant="outline" onClick={() => setPreview(null)}>Close preview</Button></div>
        {preview.media === "application/pdf" ? <iframe src={preview.url} title={preview.name} referrerPolicy="no-referrer" className="h-80 w-full rounded-lg border bg-white" />
          : <img src={preview.url} alt={preview.name} className="mx-auto max-h-80" />}
      </section>}
      {(record.module === "equipment" || record.module === "sops") && <section className="space-y-2">
        <h3 className="font-semibold">{record.module === "equipment" ? "Inspection history" : "Revision history"}</h3>
        {record.history.length ? record.history.map(item => <button type="button" key={item.id} onClick={() => openRelated(item)} className="flex w-full items-center justify-between rounded-lg border p-3 text-left text-sm hover:bg-muted">
          <span>{item.number} · {item.version || item.title}</span><HseStatus status={item.status} />
        </button>) : <p className="text-sm text-muted-foreground">No history recorded.</p>}
      </section>}
      {confirmation && target && <div className="space-y-2 rounded-lg border p-3">
        <p className="text-sm font-semibold">Change status to {target}?</p>
        <label className="block text-sm">Remarks<Textarea value={remarks} onChange={event => setRemarks(event.target.value)} maxLength={4000} /></label>
        <Button size="sm" disabled={busy} onClick={async () => {
          setBusy(true); setError("");
          try {
            saved(await api.transitionHseRecord(record.id, target, remarks)); setConfirmation(false); setRemarks("");
          } catch (error) { setError(message(error)); }
          finally { setBusy(false); }
        }}>Confirm</Button>
      </div>}
      {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
    </div>
    <DialogFooter>
      {canWrite && record.module === "sops" && record.status !== "Draft" && <Button variant="outline" onClick={onRevision}>New Revision</Button>}
      {target && !confirmation && <Button onClick={() => setConfirmation(true)}>{record.status === "Closed" ? "Reopen" : target === "Published" ? "Publish" : `Move to ${target}`}</Button>}
      <Button variant="outline" onClick={close} disabled={busy}>Close</Button>
    </DialogFooter>
  </DialogContent></Dialog>;
}

export function HseRegister({ module }: { module: HseModule }) {
  const [config, setConfig] = useState<Awaited<ReturnType<typeof api.getHseRegisters>>>();
  const [page, setPage] = useState<HseRegisterPage>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(true);
  const [refresh, setRefresh] = useState(0);
  const [offset, setOffset] = useState(0);
  const [search, setSearch] = useState("");
  const [status, setStatus] = useState("");
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const [qr, setQr] = useState("");
  const [detail, setDetail] = useState<HseRecord>();
  const [form, setForm] = useState<{ record?: HseRecord; revision?: HseRecord }>();
  const spec = config?.modules[module];

  useEffect(() => { void api.getHseRegisters().then(setConfig).catch(error => setError(message(error))); }, []);
  useEffect(() => {
    let active = true;
    setBusy(true); setError("");
    const query = new URLSearchParams({ search, status, offset: String(offset) });
    if (start) query.set("start", start);
    if (end) query.set("end", end);
    void api.getHseRegister(module, query).then(result => { if (active) setPage(result); })
      .catch(error => { if (active) { setPage(undefined); setError(message(error)); } }).finally(() => { if (active) setBusy(false); });
    return () => { active = false; };
  }, [module, search, status, start, end, offset, refresh]);

  const show = async (row: HseRow, edit = false) => {
    try { const result = await api.getHseRecord(row.id); if (edit) setForm({record:result}); else setDetail(result); }
    catch (error) { toast.error(message(error)); }
  };
  function period(days?: number) {
    const today = new Date();
    setOffset(0);
    setEnd(istDateKey(today));
    setStart(days ? istDateKey(shiftIstDay(today, 1 - days)) : module === "hours" ? `${istDateKey(today).slice(0,4)}-01-01` : `${istDateKey(today).slice(0,7)}-01`);
  }
  return <AppShell title={hseModules[module]} subtitle="HSE register" actions={<>
    <Button size="icon" variant="outline" aria-label="Refresh register" onClick={() => setRefresh(value => value + 1)}><RefreshCw className="size-4" /></Button>
    {config?.can_write && <Button onClick={() => setForm({})}><Plus className="size-4" /> Create Record</Button>}
  </>}>
    <div className="space-y-5" aria-busy={busy}>
      {module === "hours" && <p className="rounded-lg border bg-muted p-3 text-sm">Actual person-hours equal regular plus overtime person-hours. Incident-free totals use the configured provisional reset date shown in Reports.</p>}
      {module === "inspections" && <p className="rounded-lg border bg-muted p-3 text-sm">Passed inspections are flagged within 30 days of expiry. Renewals are saved as new records.</p>}
      {module === "inspections" && !!page?.attention?.length && (
        <section className="space-y-2 rounded-xl border bg-card p-4">
          <h2 className="font-semibold">Current inspections requiring attention</h2>
          <ul className="divide-y">{page.attention.map(item => <li key={item.id} className="flex justify-between gap-3 py-2 text-sm">
            <button className="min-w-0 text-left font-medium text-primary hover:underline" onClick={() => void show(item)}>{item.number} · {item.title}</button>
            <HseStatus status={item.status} />
          </li>)}</ul>
        </section>
      )}
      {module === "equipment" && <div className="grid gap-2 rounded-xl border bg-card p-4 sm:grid-cols-[1fr_auto] sm:items-end">
        <FgQrInput value={qr} onChange={setQr} label="Equipment QR" inputId="hse-equipment-qr" />
        <Button disabled={!qr.trim()} onClick={() => { void api.lookupHseEquipment(qr.trim()).then(setDetail).catch(error => toast.error(message(error))); }}>Look up equipment</Button>
      </div>}
      {page && <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <StatCard label="Records" value={String(page.total)} icon={ShieldCheck} layout="horizontal" />
        {Object.entries(page.kpis).map(([label, value]) => <StatCard key={label} label={label} value={String(value)} icon={ShieldCheck}
          tone={["Overdue","Expired","Failed"].includes(label) ? "warning" : "teal"} layout="horizontal" />)}
      </div>}
      <section className="space-y-4 rounded-2xl border bg-card p-5 shadow-soft">
        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
          <label className="text-sm">Search<Input value={search} onChange={event => { setSearch(event.target.value); setOffset(0); }} placeholder="Reference, title or location" /></label>
          <label className="text-sm">Status<select className={selectClass} value={status} onChange={event => { setStatus(event.target.value); setOffset(0); }}>
            <option value="">All statuses</option>{spec?.statuses.map(item => <option key={item}>{item}</option>)}
          </select></label>
          <label className="text-sm">From<Input type="date" value={start} onChange={event => { setStart(event.target.value); setOffset(0); }} /></label>
          <label className="text-sm">To<Input type="date" value={end} onChange={event => { setEnd(event.target.value); setOffset(0); }} /></label>
        </div>
        {(module === "toolbox" || module === "hours") && <div className="flex flex-wrap gap-2">
          <Button variant="outline" size="sm" onClick={() => period(1)}>Today</Button>
          {module === "toolbox" && <Button variant="outline" size="sm" onClick={() => period(7)}>Last 7 days</Button>}
          <Button variant="outline" size="sm" onClick={() => {
            setOffset(0); setStart(`${istDateKey().slice(0,7)}-01`); setEnd(istDateKey());
          }}>This month</Button>
          {module === "hours" && <Button variant="outline" size="sm" onClick={() => period()}>This year</Button>}
          <Button variant="ghost" size="sm" onClick={() => { setStart(""); setEnd(""); setOffset(0); }}>Clear dates</Button>
        </div>}
        {error ? <p role="alert" className="text-sm text-destructive">{error}</p> : busy && !page ? <p role="status">Loading records…</p>
          : <HseTable rows={page?.items ?? []} onView={row => void show(row)} canEdit={config?.can_write} onEdit={row => void show(row, true)} />}
        <AdminTablePagination page={offset / 15 + 1} total={page?.total ?? 0} pageSize={15}
          onPageChange={value => setOffset((value - 1) * 15)} />
      </section>
    </div>
    {detail && config && <RecordDetails key={detail.id} record={detail} spec={config.modules[detail.module as HseModule]} canWrite={config.can_write}
      saved={result => { setDetail(result); setRefresh(value => value + 1); }} close={() => setDetail(undefined)}
      openRelated={row => void show(row)} onRevision={() => { setForm({revision:detail}); setDetail(undefined); }} />}
    {form && spec && <RecordForm module={module} spec={spec} {...form} close={() => setForm(undefined)}
      saved={result => { setForm(undefined); setDetail(result); setRefresh(value => value + 1); }} />}
  </AppShell>;
}
