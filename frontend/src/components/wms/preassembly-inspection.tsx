import { displayMaterialCode } from "@/lib/material-code-display";
import { formatIstDateTime } from "@/lib/ist-date-time";
import { useEffect, useState, type ChangeEvent } from "react";
import { ClipboardCheck, Paperclip, ScanLine } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { FgQrInput } from "@/components/wms/fg-qr-input";
import { api, type PreassemblyInspection, type PreassemblyResult } from "@/lib/api-client";
import { toast } from "sonner";

const quantities = ["accepted", "damaged", "rejected", "missing"] as const;
const labels = { accepted: "Passed", damaged: "Damaged", rejected: "Rejected", missing: "Missing" };
type Draft = PreassemblyResult & { inspected: boolean };
const blank = (key: string): Draft => ({
  key, scanned_qr: "", accepted: 0, damaged: 0, rejected: 0, missing: 0, remarks: "", inspected: false,
});
const total = (row: Draft) => Math.round(10000 * quantities.reduce((sum, name) => sum + row[name], 0)) / 10000;
const failed = (row: Draft) => Boolean(row.damaged || row.rejected || row.missing);

export function PreassemblyInspectionDialog({ requestId, onClose, onSaved, readOnly = false }: {
  requestId: string;
  onClose: () => void;
  onSaved?: () => void;
  readOnly?: boolean;
}) {
  const [data, setData] = useState<PreassemblyInspection>();
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const [rows, setRows] = useState<Record<string, Draft>>({});
  const [scan, setScan] = useState("");
  const [attempt, setAttempt] = useState<{ signature: string; id: string }>();
  const [photoUrl, setPhotoUrl] = useState("");
  useEffect(() => {
    let active = true;
    void api.getPreassemblyInspection(requestId).then((result) => {
      if (!active) return;
      setData(result);
      setRows(Object.fromEntries(result.components.map((line) => [line.key, blank(line.key)])));
    }).catch((err: Error) => { if (active) setError(err.message); });
    return () => { active = false; };
  }, [requestId]);
  useEffect(() => () => { if (photoUrl) URL.revokeObjectURL(photoUrl); }, [photoUrl]);

  const editable = Boolean(data?.can_inspect) && !readOnly;
  const completed = data?.components.filter((line) => {
    const row = rows[line.key];
    if (!row || !row.inspected || total(row) !== Number(line.issued)) return false;
    if (row.missing < Number(line.issued) && line.issued_qr && row.scanned_qr !== line.issued_qr) return false;
    return (!failed(row) || Boolean(row.remarks.trim())) && (!(row.damaged || row.rejected) || Boolean(row.photo));
  }) ?? [];
  const failures = completed.filter((line) => failed(rows[line.key]!)).length;
  const ready = Boolean(data?.components.length && completed.length === data.components.length);
  const change = (key: string, patch: Partial<Draft>) => setRows((state) => ({
    ...state, [key]: { ...(state[key] ?? blank(key)), ...patch },
  }));

  const verify = () => {
    const line = data?.components.find((item) => item.issued_qr === scan);
    if (!line) {
      toast.error("This QR does not match an issued component on this request.");
      return;
    }
    change(line.key, { scanned_qr: scan });
    setScan("");
    toast.success(`Verified ${line.name}`);
  };

  const attach = (key: string, event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    if (!file) return;
    if (!["image/jpeg", "image/png"].includes(file.type) || file.size > 500_000) {
      event.target.value = "";
      toast.error("Choose a JPEG or PNG photo smaller than 500 KB.");
      return;
    }
    const reader = new FileReader();
    reader.onload = () => change(key, { photo: String(reader.result) });
    reader.onerror = () => toast.error("Could not read the photo.");
    reader.readAsDataURL(file);
  };

  const submit = async (exceptions: boolean) => {
    if (!data || !ready || saving) return;
    const components = data.components.map((line) => {
      const { inspected: _, ...result } = rows[line.key]!;
      return result;
    });
    const signature = JSON.stringify({ exceptions, components });
    const id = attempt?.signature === signature ? attempt.id : crypto.randomUUID();
    setAttempt({ signature, id });
    setSaving(true);
    setError("");
    try {
      const result = await api.confirmAssemblyMaterialReceipt(requestId, { submission_id: id, exceptions, components });
      toast.success(result.message);
      onSaved?.();
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unable to record inspection.");
    } finally {
      setSaving(false);
    }
  };

  function showEvidence(inspectionId: string, index: number) {
    void api.getPreassemblyEvidence(requestId, inspectionId, index)
      .then((photo) => setPhotoUrl(URL.createObjectURL(photo)))
      .catch((err: Error) => toast.error(err.message));
  }

  return (
    <Dialog open onOpenChange={(open) => { if (!open && !saving) onClose(); }}>
      <DialogContent className="w-[calc(100%-2rem)] max-w-6xl gap-0 overflow-hidden p-0">
        <DialogHeader className="border-b px-5 py-4 pr-12">
          <DialogTitle className="flex items-center gap-2"><ClipboardCheck className="size-5 text-primary" />Pre-Assembly Quality Inspection</DialogTitle>
          <DialogDescription>
            {data ? [data.request_number, data.project_unit.project_name, data.project_unit.unit_name || data.project_unit.unit_code].filter(Boolean).join(" · ") : "Review the materials issued for this request."}
          </DialogDescription>
        </DialogHeader>
        <div className="max-h-[64dvh] space-y-4 overflow-y-auto px-5 py-4">
          {error && <p role="alert" className="rounded-lg bg-destructive/10 p-3 text-sm text-destructive">{error}</p>}
          {!data && !error && <p className="text-sm text-muted-foreground">Loading issued components…</p>}
          {data && (
            <>
              <div className="flex flex-wrap items-center gap-2">
                <Badge variant="outline">QC {data.status === "EXCEPTIONS" ? "Exceptions" : data.status === "PASSED" ? "Passed" : "Pending"}</Badge>
                {editable && <span className="text-sm">{completed.length} of {data.components.length} complete · {completed.length - failures} passed · {failures} with exceptions</span>}
              </div>
              {editable && data.components.some((line) => line.issued_qr) && (
                <div className="flex flex-wrap items-end gap-2 rounded-xl border bg-muted/40 p-3">
                  <div className="min-w-0 flex-1">
                    <FgQrInput value={scan} onChange={setScan} disabled={saving} label="Scan or upload an issued Child QR" inputId="preassembly-child-qr" />
                  </div>
                  <Button type="button" variant="outline" onClick={verify} disabled={!scan || saving}><ScanLine className="size-4" /> Verify QR</Button>
                </div>
              )}
              {data.components.length > 0 && (editable || !data.history.length) && (
                <div className="overflow-x-auto rounded-xl border">
                  <table className="w-full min-w-[710px] text-left text-sm">
                    <thead className="bg-muted"><tr><th className="p-3">Issued component</th><th className="p-3">Expected / Issued / Received</th><th className="p-3">Inspection result and evidence</th></tr></thead>
                    <tbody className="divide-y">
                      {data.components.map((line) => {
                        const row = rows[line.key] ?? blank(line.key);
                        const received = Math.round(10000 * (row.accepted + row.damaged + row.rejected)) / 10000;
                        return (
                          <tr key={line.key} className="align-top">
                            <td className="max-w-64 space-y-1 p-3">
                              <p className="font-semibold">{line.name}</p>
                              <p className="text-xs text-muted-foreground">{displayMaterialCode(line.master_code || line.material_code)}</p>
                              {line.parent_qr && <p className="break-all text-xs">Parent QR: {line.parent_qr}</p>}
                              {line.child_qr && <p className="break-all text-xs">Child QR: {line.child_qr}</p>}
                              {editable && row.scanned_qr && <Badge variant="outline">QR verified</Badge>}
                            </td>
                            <td className="p-3 tabular-nums">{line.expected} / {line.issued} / {row.inspected ? received : "—"} {line.uom}</td>
                            <td className="space-y-2 p-3">
                              {editable ? Number(line.issued) === 1 && line.tracking !== "BATCH" ? (
                                <select aria-label={`Result for ${line.name}`} className="h-9 w-full rounded-lg border bg-background px-2"
                                  value={row.inspected ? quantities.find((name) => row[name] === 1) ?? "" : ""}
                                  disabled={saving} onChange={(event) => {
                                    const selected = event.target.value;
                                    change(line.key, { accepted: 0, damaged: 0, rejected: 0, missing: 0, ...(selected ? { [selected]: 1 } : {}), inspected: Boolean(selected) });
                                  }}>
                                  <option value="">Pending</option>
                                  {quantities.map((name) => <option key={name} value={name}>{labels[name]}</option>)}
                                </select>
                              ) : (
                                <div className="grid grid-cols-2 gap-2 lg:grid-cols-4">
                                  {quantities.map((name) => (
                                    <label key={name} className="text-xs font-medium">
                                      {labels[name]}
                                      <Input type="number" min={0} max={Number(line.issued)} step={0.0001}
                                        disabled={saving} value={row[name]} onChange={(event) => change(line.key, { [name]: Number(event.target.value), inspected: true })} />
                                    </label>
                                  ))}
                                </div>
                              ) : <span className="text-muted-foreground">Awaiting inspection</span>}
                              {editable && failed(row) && (
                                <>
                                  <Textarea aria-label={`Remarks for ${line.name}`} placeholder="Describe the exception" maxLength={1000} disabled={saving} value={row.remarks} onChange={(event) => change(line.key, { remarks: event.target.value })} />
                                  <label className="block space-y-1 text-xs">
                                    <span className="flex items-center gap-1"><Paperclip className="size-3" /> Photo {row.damaged || row.rejected ? "(required)" : "(optional)"}</span>
                                    <Input type="file" accept="image/jpeg,image/png" disabled={saving} onChange={(event) => attach(line.key, event)} />
                                    {row.photo && <span>Photo attached</span>}
                                  </label>
                                </>
                              )}
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              )}
              {!data.components.length && <p className="text-sm text-muted-foreground">No physically issued components are available to inspect.</p>}
              {data.history.length > 0 && (
                <section className="space-y-2">
                  <h3 className="font-semibold">Inspection history</h3>
                  {data.history.map((inspection) => (
                    <details key={inspection.id} className="rounded-lg border p-3">
                      <summary className="cursor-pointer text-sm font-semibold">{inspection.status === "PASSED" ? "Passed" : "Exceptions"} · {inspection.inspector} · {formatIstDateTime(inspection.created_at)}</summary>
                      <ul className="mt-2 divide-y">
                        {inspection.results.map((result, index) => (
                          <li key={result.key} className="space-y-1 py-2 text-sm">
                            <p className="font-medium">{result.name} · {displayMaterialCode(result.master_code || result.material_code)}</p>
                            {result.parent_qr && <p className="break-all text-xs">Parent QR: {result.parent_qr}</p>}
                            {result.child_qr && <p className="break-all text-xs">Child QR: {result.child_qr}</p>}
                            <p>{quantities.map((name) => `${labels[name]}: ${result[name]}`).join(" · ")} {result.uom}</p>
                            {result.remarks && <p>{result.remarks}</p>}
                            {result.has_photo && <Button type="button" size="sm" variant="outline" onClick={() => showEvidence(inspection.id, index)}>View photo</Button>}
                          </li>
                        ))}
                      </ul>
                    </details>
                  ))}
                </section>
              )}
              {photoUrl && <div className="rounded-lg border p-3"><Button variant="outline" onClick={() => setPhotoUrl("")}>Close photo</Button><img src={photoUrl} alt="Inspection evidence" className="mt-2 max-h-80 max-w-full object-contain" /></div>}
            </>
          )}
        </div>
        <div className="flex flex-wrap justify-end gap-2 border-t bg-card px-5 py-4">
          <Button variant="outline" disabled={saving} onClick={onClose}>Close</Button>
          {editable && <>
            <Button variant="outline" disabled={!ready || failures === 0 || saving} onClick={() => void submit(true)}>Submit Inspection Exceptions</Button>
            <Button disabled={!ready || failures > 0 || saving} onClick={() => void submit(false)}>Confirm Receipt and Complete QC</Button>
          </>}
        </div>
      </DialogContent>
    </Dialog>
  );
}

export function PreassemblyExceptionsPanel({ refreshKey }: { refreshKey?: number }) {
  const [items, setItems] = useState<Awaited<ReturnType<typeof api.getPreassemblyExceptions>>>();
  const [error, setError] = useState("");
  const [selected, setSelected] = useState<string>();
  useEffect(() => {
    let active = true;
    void api.getPreassemblyExceptions().then((rows) => {
      if (active) { setItems(rows); setError(""); }
    }).catch((err: Error) => { if (active) setError(err.message); });
    return () => { active = false; };
  }, [refreshKey]);
  return (
    <section className="space-y-3 rounded-2xl border bg-card p-4 shadow-soft">
      <h2 className="font-semibold">Pre-assembly QC exceptions</h2>
      {error ? <p role="alert" className="text-sm text-destructive">{error}</p> :
        !items ? <p className="text-sm text-muted-foreground">Loading exceptions…</p> :
        !items.length ? <p className="text-sm text-muted-foreground">No open inspection exceptions.</p> :
        <ul className="divide-y">{items.map((item) => (
          <li key={item.request_id} className="flex flex-wrap items-center justify-between gap-3 py-2">
            <div><p className="font-semibold">{item.request_number}</p><p className="text-sm text-muted-foreground">{[item.project_unit.project_name, item.project_unit.unit_name, item.inspector].filter(Boolean).join(" · ")}</p></div>
            <Button variant="outline" size="sm" onClick={() => setSelected(item.request_id)}>View inspection</Button>
          </li>
        ))}</ul>}
      {selected && <PreassemblyInspectionDialog key={selected} requestId={selected} readOnly onClose={() => setSelected(undefined)} />}
    </section>
  );
}
