import { Link } from "@tanstack/react-router";
import { useEffect, useState, type FormEvent } from "react";
import { ClipboardCheck, ClipboardList, Clock3, Download, Eye, MoreHorizontal, Plus, Printer, RefreshCw, Search, ShieldCheck } from "lucide-react";
import { toast } from "sonner";
import { AdminTablePagination } from "@/components/admin/admin-table-pagination";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { AppShell } from "@/components/wms/app-shell";
import { api } from "@/lib/api-client";
import { formatIstDateTime } from "@/lib/ist-date-time";
import { permitResponses, permitStatuses, type PermitAction, type PermitDetail, type PermitPage, type PermitResponse, type PermitStatus, type PermitSummary, type PermitTemplate } from "@/lib/hse";

const pageSize = 15;
const demoNotice = "Demonstration only. Provisional checklists are pending client HSE approval. These permits cannot authorize real work.";
const field = "grid gap-1.5 text-sm font-semibold";
const select = "h-10 w-full rounded-lg border border-input bg-background px-3 text-sm";
const actionLabel: Record<PermitAction, string> = {
  edit: "Edit draft", submit: "Submit for approval", approve: "Approve permit", reject: "Reject permit",
  activate: "Activate permit", suspend: "Suspend permit", resume: "Resume permit", close: "Close permit",
};
const tones: Record<PermitStatus, string> = {
  Draft: "border-slate-200 bg-slate-50 text-slate-800",
  "Pending Approval": "border-amber-200 bg-amber-50 text-amber-900",
  Approved: "border-blue-200 bg-blue-50 text-blue-900",
  Active: "border-emerald-200 bg-emerald-50 text-emerald-900",
  Closed: "border-teal-200 bg-teal-50 text-teal-900",
  Rejected: "border-rose-200 bg-rose-50 text-rose-900",
  Suspended: "border-orange-200 bg-orange-50 text-orange-900",
  Expired: "border-slate-300 bg-slate-100 text-slate-800",
};

function StatusBadge({ status }: { status: PermitStatus }) {
  return <Badge variant="outline" className={tones[status]}>{status}</Badge>;
}

function errorText(error: unknown) {
  return error instanceof Error ? error.message : "The request could not be completed.";
}

function localIstInput(value?: string) {
  if (!value) return "";
  const parts = new Intl.DateTimeFormat("sv-SE", {
    timeZone: "Asia/Kolkata", year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit",
  }).format(new Date(value));
  return parts.replace(" ", "T");
}

function printPermit(permit: PermitDetail) {
  const view = window.open("", "_blank");
  if (!view) { toast.error("Allow pop-ups to print the permit."); return; }
  view.opener = null;
  view.document.title = permit.number;
  view.document.body.style.cssText = "font: 14px system-ui; color: #152b49; max-width: 800px; margin: 24px auto; padding: 12px";
  const block = (tag: string, text: string) => {
    const element = view.document.createElement(tag);
    element.textContent = text;
    view.document.body.append(element);
    return element;
  };
  block("h1", `WareHub HSE · ${permit.number}`);
  block("p", demoNotice).style.fontWeight = "bold";
  block("h2", permit.template_name);
  block("p", `Status ${permit.status} · Location ${permit.location}`);
  block("p", `Responsible person ${permit.responsible_person} · Workers ${permit.worker_count}`);
  block("p", `Validity (IST) ${formatIstDateTime(permit.starts_at)} to ${formatIstDateTime(permit.ends_at)}`);
  block("p", `Created by ${permit.created_by} · Approved by ${permit.approved_by || "Awaiting approval"}`);
  block("p", permit.description).style.whiteSpace = "pre-wrap";
  block("h2", "Demonstration checklist");
  const checklist = block("ol", "");
  for (const check of permit.checks) {
    const item = view.document.createElement("li");
    item.textContent = `${check.question} ${permit.responses[check.id] ?? "Unanswered"}`;
    checklist.append(item);
  }
  if (permit.remarks) block("p", `Remarks · ${permit.remarks}`);
  if (permit.decision_note) block("p", `Workflow note · ${permit.decision_note}`);
  if (permit.attachment_name) block("p", `Supporting document · ${permit.attachment_name}`);
  view.focus();
  view.print();
}

function PermitForm({ templates, record, close, saved }: {
  templates: PermitTemplate[]; record?: PermitDetail; close: () => void; saved: (record: PermitDetail) => void;
}) {
  const [type, setType] = useState(record?.permit_type ?? "");
  const [responses, setResponses] = useState<Record<string, PermitResponse>>(record?.responses ?? {});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const selected = templates.find((template) => template.code === type);
  const checks = record?.permit_type === type ? record.checks : selected?.checks ?? [];
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError("");
    const fields = new FormData(event.currentTarget);
    const starts = String(fields.get("starts_at"));
    const ends = String(fields.get("ends_at"));
    const file = fields.get("attachment");
    const body = new FormData();
    body.set("permit", JSON.stringify({
      permit_type: type, description: fields.get("description"), location: fields.get("location"),
      responsible_person: fields.get("responsible_person"), worker_count: Number(fields.get("worker_count")),
      starts_at: `${starts}+05:30`, ends_at: `${ends}+05:30`, remarks: fields.get("remarks"), responses,
    }));
    if (file instanceof File && file.size > 0) body.set("attachment", file);
    try { saved(await api.saveHsePermit(body, record?.id)); }
    catch (failure) { setError(errorText(failure)); }
    finally { setBusy(false); }
  }
  return <Dialog open onOpenChange={(open) => { if (!open && !busy) close(); }}>
    <DialogContent className="flex max-h-[90dvh] flex-col overflow-hidden p-0 sm:max-w-3xl">
      <DialogHeader className="border-b px-6 py-5">
        <DialogTitle>{record ? "Edit draft permit" : "Create Permit"}</DialogTitle>
        <DialogDescription>{record?.number ?? "A demonstration permit number is assigned when you save the draft."}</DialogDescription>
      </DialogHeader>
      <form onSubmit={submit} className="flex min-h-0 flex-col">
        <div className="min-h-0 space-y-4 overflow-y-auto px-6 py-5">
          <div className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-950">{demoNotice}</div>
          <label className={field}>Permit type
            <select className={select} aria-label="Permit type" required value={type} onChange={(event) => {
              const next = event.target.value;
              setType(next); setResponses(next === record?.permit_type ? record.responses : {});
            }}>
              <option value="">Select a permit type</option>
              {templates.map((template) => <option key={template.code} value={template.code}>{template.name}</option>)}
            </select>
          </label>
          <label className={field}>Work description
            <Textarea name="description" defaultValue={record?.description} required maxLength={4000} />
          </label>
          <div className="grid gap-4 sm:grid-cols-2">
            <label className={field}>Location<Input name="location" defaultValue={record?.location} required maxLength={180} /></label>
            <label className={field}>Responsible person<Input name="responsible_person" defaultValue={record?.responsible_person} required maxLength={180} /></label>
            <label className={field}>Start date and time (IST)<Input type="datetime-local" name="starts_at" defaultValue={localIstInput(record?.starts_at)} required /></label>
            <label className={field}>End date and time (IST)<Input type="datetime-local" name="ends_at" defaultValue={localIstInput(record?.ends_at)} required /></label>
            <label className={field}>Number of workers<Input type="number" name="worker_count" min={1} max={10000} defaultValue={record?.worker_count ?? 1} required /></label>
            <label className={field}>Supporting document (optional)
              <Input type="file" name="attachment" accept=".pdf,.png,.jpg,.jpeg" />
              <span className="text-xs font-normal text-muted-foreground">{record?.attachment_name ? `Current file · ${record.attachment_name}` : "PDF, PNG, or JPEG up to 2 MB"}</span>
            </label>
          </div>
          {checks.length > 0 && <fieldset className="space-y-2 rounded-xl border p-4">
            <legend className="px-2 font-semibold">Provisional demonstration checklist</legend>
            {checks.map((check) => <label key={check.id} className="grid items-center gap-2 rounded-md bg-muted/40 p-2 text-sm sm:grid-cols-[1fr_135px]">
              <span>{check.question}{check.mandatory && <span className="ml-1 text-xs text-amber-900">Required for approval</span>}</span>
              <select className={select} value={responses[check.id] ?? ""} onChange={(event) => {
                const response = event.target.value as PermitResponse | "";
                setResponses((current) => {
                  const next = { ...current };
                  if (response) next[check.id] = response; else delete next[check.id];
                  return next;
                });
              }}>
                <option value="">Unanswered</option>
                {permitResponses.map((response) => <option key={response}>{response}</option>)}
              </select>
            </label>)}
          </fieldset>}
          <label className={field}>Remarks (optional)<Textarea name="remarks" defaultValue={record?.remarks} maxLength={4000} /></label>
          {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
        </div>
        <DialogFooter className="border-t px-6 py-4">
          <Button type="button" variant="outline" disabled={busy} onClick={close}>Cancel</Button>
          <Button type="submit" disabled={busy || !type}>{busy ? "Saving…" : "Save Draft"}</Button>
        </DialogFooter>
      </form>
    </DialogContent>
  </Dialog>;
}

function PermitDetails({ record, close }: { record: PermitDetail; close: () => void }) {
  async function download() {
    try {
      const url = URL.createObjectURL(await api.downloadHseAttachment(record.id));
      const anchor = document.createElement("a");
      anchor.href = url; anchor.download = record.attachment_name ?? "permit-attachment";
      anchor.click();
      window.setTimeout(() => URL.revokeObjectURL(url), 10_000);
    } catch (error) { toast.error(errorText(error)); }
  }
  return <Dialog open onOpenChange={(open) => { if (!open) close(); }}>
    <DialogContent className="flex max-h-[90dvh] flex-col overflow-hidden p-0 sm:max-w-3xl">
      <DialogHeader className="border-b px-6 py-5">
        <DialogTitle>{record.number}</DialogTitle><DialogDescription>{record.template_name}</DialogDescription>
      </DialogHeader>
      <div className="min-h-0 space-y-4 overflow-y-auto px-6 py-5">
        <p className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-950">{demoNotice}</p>
        <StatusBadge status={record.status} />
        <dl className="grid gap-3 rounded-xl border bg-muted/30 p-4 text-sm sm:grid-cols-2">
          {[
            ["Location", record.location], ["Responsible person", record.responsible_person],
            ["Workers", record.worker_count], ["Created by", record.created_by],
            ["Start (IST)", formatIstDateTime(record.starts_at)], ["End (IST)", formatIstDateTime(record.ends_at)],
            ["Approved by", record.approved_by || "—"],
          ].map(([label, value]) => <div key={label}><dt className="text-xs text-muted-foreground">{label}</dt><dd className="font-semibold">{value}</dd></div>)}
        </dl>
        <section><h3 className="font-semibold">Work description</h3><p className="whitespace-pre-wrap text-sm">{record.description}</p></section>
        <section><h3 className="font-semibold">Checklist responses</h3>
          <ul className="mt-2 divide-y rounded-xl border px-3">
            {record.checks.map((check) => <li className="flex items-start justify-between gap-3 py-2 text-sm" key={check.id}>
              {check.question}<Badge className="shrink-0" variant="secondary">{record.responses[check.id] ?? "Unanswered"}</Badge>
            </li>)}
          </ul>
        </section>
        {record.remarks && <section><h3 className="font-semibold">Remarks</h3><p className="whitespace-pre-wrap text-sm">{record.remarks}</p></section>}
        {record.decision_note && <section><h3 className="font-semibold">Workflow note</h3><p className="whitespace-pre-wrap text-sm">{record.decision_note}</p></section>}
        {record.attachment_name && <Button variant="outline" onClick={() => void download()}><Download /> {record.attachment_name}</Button>}
      </div>
      <DialogFooter className="border-t px-6 py-4">
        <Button variant="outline" onClick={() => printPermit(record)}><Printer /> Print Permit</Button>
        <Button onClick={close}>Close details</Button>
      </DialogFooter>
    </DialogContent>
  </Dialog>;
}

type Transition = { row: PermitSummary; action: Exclude<PermitAction, "edit"> };

function TransitionDialog({ selection, close, saved }: { selection: Transition; close: () => void; saved: (record: PermitDetail) => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const { action, row } = selection;
  const needsReason = action === "reject" || action === "suspend";
  return <Dialog open onOpenChange={(open) => { if (!open && !busy) close(); }}>
    <DialogContent>
      <DialogHeader><DialogTitle>{actionLabel[action]}</DialogTitle><DialogDescription>{row.number} · Demonstration only</DialogDescription></DialogHeader>
      <form className="space-y-4" onSubmit={async (event) => {
        event.preventDefault();
        const note = String(new FormData(event.currentTarget).get("note") ?? "");
        setBusy(true); setError("");
        try { saved(await api.transitionHsePermit(row.id, action, note)); }
        catch (failure) { setError(errorText(failure)); }
        finally { setBusy(false); }
      }}>
        <label className={field}>{needsReason ? "Reason (required)" : "Workflow note (optional)"}
          <Textarea name="note" required={needsReason} maxLength={2000} />
        </label>
        {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
        <DialogFooter><Button type="button" variant="outline" onClick={close} disabled={busy}>Cancel</Button>
          <Button disabled={busy} type="submit">{actionLabel[action]}</Button></DialogFooter>
      </form>
    </DialogContent>
  </Dialog>;
}

export function HseWorkspace({ permitsPage, reference }: { permitsPage: boolean; reference?: string }) {
  const [result, setResult] = useState<PermitPage>();
  const [templates, setTemplates] = useState<PermitTemplate[]>([]);
  const [search, setSearch] = useState(reference ?? "");
  const [status, setStatus] = useState("");
  const [type, setType] = useState("");
  const [page, setPage] = useState(1);
  const [refresh, setRefresh] = useState(0);
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState("");
  const [templateError, setTemplateError] = useState("");
  const [form, setForm] = useState<{ record?: PermitDetail }>();
  const [detail, setDetail] = useState<PermitDetail>();
  const [transition, setTransition] = useState<Transition>();

  useEffect(() => {
    let current = true;
    setTemplateError("");
    api.getHseTemplates().then((data) => { if (current) setTemplates(data); })
      .catch((failure) => { if (current) setTemplateError(errorText(failure)); });
    return () => { current = false; };
  }, [refresh]);

  useEffect(() => {
    const controller = new AbortController();
    setBusy(true);
    setError("");
    const query = new URLSearchParams();
    if (permitsPage) {
      query.set("offset", String((page - 1) * pageSize));
      if (search.trim()) query.set("search", search.trim());
      if (status) query.set("status", status);
      if (type) query.set("permit_type", type);
    }
    const timer = window.setTimeout(() => {
      api.getHsePermits(query, controller.signal).then((data) => {
        if (!controller.signal.aborted) {
          setResult(data);
          if (permitsPage && page > 1 && !data.items.length) setPage(Math.max(1, Math.ceil(data.total / pageSize)));
        }
      }).catch((failure) => { if (!controller.signal.aborted) setError(errorText(failure)); })
        .finally(() => { if (!controller.signal.aborted) setBusy(false); });
    }, permitsPage && search ? 200 : 0);
    return () => { window.clearTimeout(timer); controller.abort(); };
  }, [permitsPage, page, search, status, type, refresh]);

  useEffect(() => {
    const timer = window.setInterval(() => setRefresh((value) => value + 1), 60_000);
    return () => window.clearInterval(timer);
  }, []);

  async function show(id: string, edit = false) {
    try {
      const record = await api.getHsePermit(id);
      if (edit) setForm({ record }); else setDetail(record);
    } catch (failure) { toast.error(errorText(failure)); }
  }
  function saved(record: PermitDetail) {
    setForm(undefined); setTransition(undefined); setDetail(record);
    setRefresh((value) => value + 1);
    toast.success(`Permit saved · ${record.status}`);
  }
  const count = (state: PermitStatus) => result?.counts[state] ?? 0;
  const total = permitStatuses.reduce((sum, state) => sum + count(state), 0);
  const rows = permitsPage ? result?.items : result?.items.slice(0, 5);

  return <AppShell title={permitsPage ? "Work Permits" : "HSE Dashboard"}
    subtitle={permitsPage ? "Register, review, and track demonstration work permits." : "Monitor work permit approvals, active permits, and validity."}
    actions={<div className="flex gap-2">
      <Button size="icon" variant="outline" aria-label="Refresh HSE" onClick={() => setRefresh((value) => value + 1)}><RefreshCw className={busy ? "animate-spin" : ""} /></Button>
      {result?.can_write && <Button onClick={() => setForm({})} disabled={!templates.length}><Plus /> Create Permit</Button>}
    </div>}>
    <div className="space-y-5">
      <div className="flex items-start gap-2 rounded-xl border border-amber-200 bg-amber-50 p-3 text-sm text-amber-950">
        <ShieldCheck className="mt-0.5 size-5 shrink-0" />
        <span>{demoNotice}{result && !result.can_write && " Head Admin monitoring is read-only."}</span>
      </div>
      {templateError && <p role="alert" className="text-sm text-destructive">{templateError}</p>}
      {!permitsPage && result && <div className="space-y-5">
        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
          {[
            { label: "Total permits", value: total, Icon: ClipboardList, color: "bg-blue-100 text-blue-800" },
            { label: "Pending approval", value: count("Pending Approval"), Icon: Clock3, color: "bg-amber-100 text-amber-900" },
            { label: "Active permits", value: count("Active"), Icon: ShieldCheck, color: "bg-emerald-100 text-emerald-900" },
            { label: "Closed permits", value: count("Closed"), Icon: ClipboardCheck, color: "bg-teal-100 text-teal-900" },
          ].map(({ label, value, Icon, color }) => <Card className="flex items-center gap-4 p-5" key={label}>
            <span className={`rounded-xl p-3 ${color}`}><Icon className="size-5" /></span>
            <div><p className="text-sm font-semibold">{label}</p><p className="text-3xl font-bold tabular-nums">{value}</p></div>
          </Card>)}
        </div>
        <Card className="p-5">
          <h2 className="mb-4 font-semibold">Permits by status</h2>
          <ul className="grid gap-x-8 gap-y-3 sm:grid-cols-2">
            {permitStatuses.map((state) => <li key={state} className="space-y-1">
              <div className="flex justify-between gap-2 text-sm"><span>{state}</span><span className="font-semibold">{count(state)}</span></div>
              <div className="h-2 overflow-hidden rounded-full bg-muted" aria-hidden="true">
                <div className="h-full rounded-full bg-primary" style={{ width: `${total ? count(state) / total * 100 : 0}%` }} />
              </div>
            </li>)}
          </ul>
        </Card>
      </div>}
      <Card className="overflow-hidden">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b bg-muted/30 p-4">
          <h2 className="font-semibold">{permitsPage ? "Permit register" : "Recent permits"}</h2>
          {permitsPage ? <div className="flex flex-wrap gap-2">
            <div className="relative"><Search aria-hidden="true" className="absolute left-3 top-3 size-4 text-muted-foreground" />
              <Input className="pl-8" placeholder="Search permits" aria-label="Search permits" maxLength={180}
                value={search} onChange={(event) => { setSearch(event.target.value); setPage(1); }} />
            </div>
            <select className={`${select} w-auto`} aria-label="Permit status" value={status} onChange={(event) => { setStatus(event.target.value); setPage(1); }}>
              <option value="">All statuses</option>
              {permitStatuses.map((state) => <option key={state}>{state}</option>)}
            </select>
            <select className={`${select} w-auto`} aria-label="Permit type filter" value={type} onChange={(event) => { setType(event.target.value); setPage(1); }}>
              <option value="">All permit types</option>
              {templates.map((template) => <option value={template.code} key={template.code}>{template.name}</option>)}
            </select>
          </div> : <Button variant="outline" asChild><Link to="/hse" search={{ tab: "permits" }}>View Work Permits</Link></Button>}
        </div>
        {error ? <p className="p-5 text-sm text-destructive" role="alert">{error}</p>
          : busy && !result ? <p className="p-5 text-sm" role="status">Loading permits…</p>
          : !rows?.length ? <p className="p-5 text-sm text-muted-foreground">{search || status || type ? "No permits match these filters." : "No work permits recorded yet."}</p>
          : <div className="overflow-x-auto"><table className="w-full min-w-[700px] text-left text-sm" aria-busy={busy}>
            <thead className="bg-primary text-primary-foreground"><tr>
              {["Permit number", "Permit type", "Location", "Valid until (IST)", "Status", "Actions"].map((label) =>
                <th className="p-3 font-semibold" key={label}>{label}</th>)}
            </tr></thead>
            <tbody className="divide-y">
              {rows.map((row) => <tr key={row.id} className="hover:bg-muted/30">
                <td className="p-3"><button type="button" className="text-left font-semibold text-primary hover:underline" onClick={() => void show(row.id)}>{row.number}</button></td>
                <td className="p-3">{row.template_name}</td><td className="p-3">{row.location}</td>
                <td className="p-3">{formatIstDateTime(row.ends_at)}</td><td className="p-3"><StatusBadge status={row.status} /></td>
                <td className="p-3"><DropdownMenu>
                  <DropdownMenuTrigger asChild><Button variant="outline" size="icon" aria-label={`Actions for ${row.number}`}><MoreHorizontal /></Button></DropdownMenuTrigger>
                  <DropdownMenuContent align="end">
                    <DropdownMenuItem onSelect={() => void show(row.id)}><Eye /> View details</DropdownMenuItem>
                    {row.actions.map((action) => <DropdownMenuItem key={action} onSelect={() => {
                      if (action === "edit") void show(row.id, true); else setTransition({ row, action });
                    }}>{actionLabel[action]}</DropdownMenuItem>)}
                  </DropdownMenuContent>
                </DropdownMenu></td>
              </tr>)}
            </tbody>
          </table></div>}
        {permitsPage && (result?.total ?? 0) > pageSize && <AdminTablePagination page={page} pageSize={pageSize} total={result!.total} itemLabel="permits" onPageChange={setPage} />}
      </Card>
    </div>
    {form && <PermitForm templates={templates} record={form.record} close={() => setForm(undefined)} saved={saved} />}
    {detail && <PermitDetails record={detail} close={() => setDetail(undefined)} />}
    {transition && <TransitionDialog selection={transition} close={() => setTransition(undefined)} saved={saved} />}
  </AppShell>;
}
