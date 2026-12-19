import { Link } from "@tanstack/react-router";
import { useEffect, useRef, useState } from "react";
import { ArrowDown, ArrowUp, Camera, ChevronDown, ClipboardCheck, ClipboardList, Clock3, Download, Eye, MoreHorizontal, Plus, Printer, RefreshCw, Search, ShieldCheck, UserPlus } from "lucide-react";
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
import { PermitImageView } from "./hse-fields";
import { PermitForm, type PermitFormStart } from "./hse-permit-form";
import { workflowPermitStatuses, type PermitAction, type PermitAnswer, type PermitDetail, type PermitPage, type PermitResponse, type PermitStatus, type PermitSummary, type PermitTemplate } from "@/lib/hse";

const pageSize = 15;
const demoNotice = "Demonstration only. This checklist is pending HSE approval, so the permit cannot authorize real work.";
const field = "grid gap-1.5 text-sm font-semibold";
const select = "h-10 w-full rounded-lg border border-input bg-background px-3 text-sm";
const actionLabel: Record<PermitAction, string> = {
  edit: "Edit draft", submit: "Submit for approval", review: "Start authorized review", approve: "Approve permit", authorize: "Authorize issue", reject: "Reject permit",
  activate: "Activate permit", suspend: "Suspend permit", resume: "Resume permit", close: "Close permit",
  return: "Return for correction", completion_review: "Send to completion review", cancel: "Cancel permit",
};
const tones: Record<PermitStatus, string> = {
  Draft: "border-slate-200 bg-slate-50 text-slate-800",
  Submitted: "border-amber-200 bg-amber-50 text-amber-900",
  "Pending Approval": "border-amber-200 bg-amber-50 text-amber-900",
  "Under Review": "border-amber-200 bg-amber-50 text-amber-900",
  Approved: "border-blue-200 bg-blue-50 text-blue-900",
  "Authorized Issue": "border-blue-200 bg-blue-50 text-blue-900",
  Active: "border-emerald-200 bg-emerald-50 text-emerald-900",
  "Completion Review": "border-teal-200 bg-teal-50 text-teal-900",
  Closed: "border-teal-200 bg-teal-50 text-teal-900",
  "Returned for Correction": "border-orange-200 bg-orange-50 text-orange-900",
  Rejected: "border-rose-200 bg-rose-50 text-rose-900",
  Suspended: "border-orange-200 bg-orange-50 text-orange-900",
  Expired: "border-slate-300 bg-slate-100 text-slate-800",
  Cancelled: "border-slate-300 bg-slate-100 text-slate-800",
};

function StatusBadge({ status }: { status: PermitStatus }) {
  return <Badge variant="outline" className={tones[status]}>{status}</Badge>;
}

function answerValue(response: PermitAnswer | PermitResponse | undefined) {
  return typeof response === "string" ? response : response?.answer;
}

function answerNotes(response: PermitAnswer | PermitResponse | undefined) {
  if (!response || typeof response === "string") return [];
  return [response.na_justification && `Not applicable because: ${response.na_justification}`, response.remarks, response.evidence]
    .filter((note): note is string => Boolean(note));
}

function permitFacts(permit: PermitDetail): [string, string][] {
  const facts: [string, string | number | null | undefined][] = [
    ["To Action / Attention Of", permit.actioner_name],
    ["Requester", [permit.requester_name, permit.requester_designation].filter(Boolean).join(", ")],
    ["Contractor / company", permit.contractor_company], ["Responsible supervisor", permit.supervisor_name],
    ["Responsible person", permit.responsible_person], ["Workers", permit.worker_count],
    ["Plant", permit.plant], ["Area", permit.area], ["Zone", permit.zone], ["Location", permit.location],
    ["Start (IST)", formatIstDateTime(permit.starts_at)], ["End (IST)", formatIstDateTime(permit.ends_at)],
    ["Project / unit reference", permit.project_reference],
    ["Risk assessment / RAMS-AI reference", permit.risk_assessment_reference],
    ["High Risk Activity", permit.high_risk_activity], ["Additional controls", permit.additional_controls],
    ["Associated equipment", permit.associated_equipment], ["Required PPE", permit.required_ppe],
    ...(permit.field_values ?? []).map(({ label, value }): [string, string] => [label, value]),
    ["Created by", permit.created_by],
    ["Requester sign-off", permit.requester_declaration && permit.requester_signed_at
      ? `${permit.requester_signed_by} · ${formatIstDateTime(permit.requester_signed_at)}` : "Not signed"],
    ["Approved by", permit.approved_by || "Awaiting approval"],
  ];
  return facts.filter(([, value]) => value !== null && value !== undefined && value !== "")
    .map(([label, value]) => [label, String(value)]);
}

function errorText(error: unknown) {
  return error instanceof Error ? error.message : "The request could not be completed.";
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
  if (permit.demo_only) block("p", demoNotice).style.fontWeight = "bold";
  block("h2", permit.template_name);
  block("p", `Status: ${permit.status}`);
  const facts = block("table", "");
  facts.style.cssText = "width: 100%; border-collapse: collapse";
  for (const [label, value] of permitFacts(permit)) {
    const row = view.document.createElement("tr");
    for (const text of [label, value]) {
      const cell = view.document.createElement("td");
      cell.textContent = text;
      cell.style.cssText = "border: 1px solid #c8d3e0; padding: 5px 8px; vertical-align: top";
      row.append(cell);
    }
    facts.append(row);
  }
  block("h2", "Work description");
  block("p", permit.description).style.whiteSpace = "pre-wrap";
  block("h2", "HSE precautions checklist");
  const checklist = block("ol", "");
  for (const check of permit.checks) {
    const item = view.document.createElement("li");
    item.textContent = `${check.question} ${answerValue(permit.responses[check.id]) ?? "Unanswered"}`;
    for (const note of answerNotes(permit.responses[check.id])) {
      const line = view.document.createElement("div");
      line.textContent = note;
      item.append(line);
    }
    checklist.append(item);
  }
  if (permit.remarks) block("p", `Remarks · ${permit.remarks}`);
  if (permit.decision_note) block("p", `Workflow note · ${permit.decision_note}`);
  if (permit.attachment_name) block("p", `Supporting document · ${permit.attachment_name}`);
  view.focus();
  view.print();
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
        {record.demo_only && <p className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-950">{demoNotice}</p>}
        <StatusBadge status={record.status} />
        {["Submitted", "Under Review", "Pending Approval"].includes(record.status) && !record.actions.length &&
          <p className="text-sm text-muted-foreground">Awaiting another Safety Engineer with permit approval authority.</p>}
        <dl className="grid gap-3 rounded-xl border bg-muted/30 p-4 text-sm sm:grid-cols-2">
          {permitFacts(record).map(([label, value]) => <div key={label}><dt className="text-xs text-muted-foreground">{label}</dt><dd className="whitespace-pre-wrap break-words font-semibold">{value}</dd></div>)}
        </dl>
        <section><h3 className="font-semibold">Work description</h3><p className="whitespace-pre-wrap text-sm">{record.description}</p></section>
        {!!record.equipment_certifications?.length && <section><h3 className="font-semibold">Equipment certification</h3>
          {record.equipment_certifications.map(item => <p className="text-sm" key={item.number}>
            {item.number} · {item.name} · {item.status} · {item.inspections.map(inspection =>
              [`${inspection.title}: ${inspection.status}`, inspection.certificate_number, inspection.expiry_date && `Expires ${inspection.expiry_date}`].filter(Boolean).join(" · ")
            ).join(", ") || "Inspection Pending"}
          </p>)}
        </section>}
        {!!record.applicable_sops?.length && <section><h3 className="font-semibold">Applicable published SOP revisions</h3>
          <ul>{record.applicable_sops.map(sop => <li key={sop.id}><Link className="text-primary underline"
            to="/hse" search={{ tab: "sops", reference: sop.number }}>{sop.number} · {sop.title} · Revision {sop.revision}</Link></li>)}</ul>
        </section>}
        <section><h3 className="font-semibold">Checklist responses</h3>
          <ul className="mt-2 divide-y rounded-xl border px-3">
            {record.checks.map((check) => <li className="flex items-start justify-between gap-3 py-2 text-sm" key={check.id}>
              <span>{check.question}{answerNotes(record.responses[check.id]).map((note) =>
                <span className="block text-muted-foreground" key={note}>{note}</span>)}</span><Badge className="shrink-0" variant="secondary">{answerValue(record.responses[check.id]) ?? "Unanswered"}</Badge>
            </li>)}
          </ul>
        </section>
        {!!record.images?.length && <section><h3 className="mb-2 font-semibold">Document images and signature</h3>
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-3">{record.images.map(image => <PermitImageView key={image.id} permitId={record.id} image={image} />)}</div>
        </section>}
        {record.remarks && <section><h3 className="font-semibold">Remarks</h3><p className="whitespace-pre-wrap text-sm">{record.remarks}</p></section>}
        {record.decision_note && <section><h3 className="font-semibold">Workflow note</h3><p className="whitespace-pre-wrap text-sm">{record.decision_note}</p></section>}
        {record.history && <section><h3 className="font-semibold">Approval and status history</h3><ul className="mt-2 divide-y rounded-xl border px-3">{record.history.map((event) => <li className="py-2 text-sm" key={`${event.created_at}-${event.action}`}><span className="font-semibold">{event.from_status || "Created"} → {event.to_status}</span><span className="ml-2 text-muted-foreground">{event.action} by {event.actor}</span>{event.note && <p className="text-muted-foreground">{event.note}</p>}</li>)}</ul></section>}
        {record.attachment_name && <Button variant="outline" onClick={() => void download()}><Download /> {record.attachment_name}</Button>}
      </div>
      <DialogFooter className="border-t px-6 py-4">
        <Button variant="outline" onClick={() => printPermit(record)}><Printer /> Print Permit</Button>
        <Button onClick={close}>Close details</Button>
      </DialogFooter>
    </DialogContent>
  </Dialog>;
}

/** The permit types, laid out as in the reference template. */
function PermitTypeList({ templates, search, canWrite, start }: {
  templates: PermitTemplate[]; search: string; canWrite: boolean; start: (form: PermitFormStart) => void;
}) {
  const [open, setOpen] = useState(true);
  const camera = useRef<HTMLInputElement>(null);
  const photoType = useRef("");
  const shown = templates.filter(({ name }) => name.toLowerCase().includes(search.trim().toLowerCase()));
  if (search && !shown.length) return null;
  return <section aria-label="Permit types">
    <input ref={camera} type="file" className="hidden" accept="image/*" capture="environment" aria-label="Photo for a new permit"
      onChange={event => {
        const photo = event.target.files?.[0];
        event.target.value = "";
        if (photo) start({ type: photoType.current, photo });
      }} />
    <button type="button" aria-expanded={open} onClick={() => setOpen(value => !value)}
      className={`flex w-full items-center gap-3 rounded-lg border px-4 py-3 text-sm font-bold ${open ? "bg-primary text-primary-foreground" : "bg-card"}`}>
      PERMITS <span className={`rounded-full px-2 py-0.5 text-xs ${open ? "bg-white text-primary" : "bg-primary text-primary-foreground"}`}>{shown.length}</span>
      <ChevronDown aria-hidden="true" className={`ml-auto size-5 ${open ? "rotate-180" : ""}`} />
    </button>
    {open && <ul className="mt-2 space-y-2">{shown.map(({ code, name }) =>
      <li key={code} className="flex items-center gap-1 rounded-lg border border-l-4 border-l-slate-800! bg-card pr-2">
        <button type="button" disabled={!canWrite} className="min-h-14 min-w-0 flex-1 px-4 text-left text-sm font-semibold"
          onClick={() => start({ type: code })}>{name}</button>
        {canWrite && <>
          <Button size="icon" variant="ghost" aria-label={`Assign ${name}`} onClick={() => start({ type: code, assign: true })}><UserPlus /></Button>
          <Button size="icon" variant="ghost" aria-label={`Photo for ${name}`} onClick={() => { photoType.current = code; camera.current?.click(); }}><Camera /></Button>
        </>}
      </li>)}</ul>}
  </section>;
}

type Transition = { row: PermitSummary; action: Exclude<PermitAction, "edit"> };

function TransitionDialog({ selection, close, saved }: { selection: Transition; close: () => void; saved: (record: PermitDetail) => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const { action, row } = selection;
  const needsReason = ["reject", "suspend", "return", "cancel"].includes(action);
  return <Dialog open onOpenChange={(open) => { if (!open && !busy) close(); }}>
    <DialogContent>
      <DialogHeader><DialogTitle>{actionLabel[action]}</DialogTitle><DialogDescription>{row.number}{row.demo_only && " · Demonstration only"}</DialogDescription></DialogHeader>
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
  const [form, setForm] = useState<PermitFormStart>();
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
  const total = workflowPermitStatuses.reduce((sum, state) => sum + count(state), 0);
  const rows = permitsPage ? result?.items : result?.items.slice(0, 5);

  return <AppShell title={permitsPage ? "Work Permits" : "HSE Dashboard"}
    subtitle={permitsPage ? "Register, review, and track work permits." : "Monitor work permit approvals, active permits, and validity."}
    actions={<div className="flex gap-2">
      <Button size="icon" variant="outline" aria-label="Refresh HSE" onClick={() => setRefresh((value) => value + 1)}><RefreshCw className={busy ? "animate-spin" : ""} /></Button>
      {result?.can_write && <Button onClick={() => setForm({})} disabled={!templates.length}><Plus /> Create Permit</Button>}
    </div>}>
    <div className="space-y-5">
      {permitsPage && <div className="relative"><Search aria-hidden="true" className="absolute left-3 top-3 size-4 text-muted-foreground" />
        <Input className="pl-9" placeholder="Search permits" aria-label="Search permits" maxLength={180}
          value={search} onChange={(event) => { setSearch(event.target.value); setPage(1); }} />
      </div>}
      {(templates.some((template) => template.demo_only) || result && !result.can_write) &&
        <div className="flex items-start gap-2 rounded-xl border border-amber-200 bg-amber-50 p-3 text-sm text-amber-950">
          <ShieldCheck className="mt-0.5 size-5 shrink-0" />
          <span>{templates.some((template) => template.demo_only) && "Some permit checklists are pending HSE approval. Their permits are demonstration only and cannot authorize work."}
            {result && !result.can_write && " Head Admin monitoring is read-only."}</span>
        </div>}
      {permitsPage && <PermitTypeList templates={templates} search={search} canWrite={Boolean(result?.can_write)} start={setForm} />}
      {templateError && <p role="alert" className="text-sm text-destructive">{templateError}</p>}
      {!permitsPage && result && <div className="space-y-5">
        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
          {[
            { label: "Total permits", value: total, Icon: ClipboardList, color: "bg-blue-100 text-blue-800" },
            { label: "Pending review", value: count("Submitted") + count("Under Review") + count("Pending Approval"), Icon: Clock3, color: "bg-amber-100 text-amber-900" },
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
            {workflowPermitStatuses.map((state) => <li key={state} className="space-y-1">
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
            <select className={`${select} w-auto`} aria-label="Permit status" value={status} onChange={(event) => { setStatus(event.target.value); setPage(1); }}>
              <option value="">All statuses</option>
              {workflowPermitStatuses.map((state) => <option key={state}>{state}</option>)}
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
    {permitsPage && <div className="fixed bottom-6 right-4 z-30 flex flex-col gap-2 md:hidden">
      <Button size="icon" variant="outline" aria-label="Scroll up" className="rounded-full bg-card shadow" onClick={() => window.scrollBy({ top: -400, behavior: "smooth" })}><ArrowUp /></Button>
      <Button size="icon" variant="outline" aria-label="Scroll down" className="rounded-full bg-card shadow" onClick={() => window.scrollBy({ top: 400, behavior: "smooth" })}><ArrowDown /></Button>
    </div>}
    {form && <PermitForm templates={templates} {...form} close={() => setForm(undefined)} saved={saved} />}
    {detail && <PermitDetails record={detail} close={() => setDetail(undefined)} />}
    {transition && <TransitionDialog selection={transition} close={() => setTransition(undefined)} saved={saved} />}
  </AppShell>;
}
