import { useEffect, useRef, useState, type FormEvent } from "react";
import { Download, Eye, Info, Loader2, MoreHorizontal, Pencil, Plus, Printer, QrCode, RefreshCw, Upload } from "lucide-react";
import { toast } from "sonner";
import { AdminTablePagination } from "@/components/admin/admin-table-pagination";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import { api } from "@/lib/api-client";
import { downloadLabelFile, labelDocument, renderChildLabel } from "@/lib/material-package-labels";
import { canonicalMaterialCode, displayMaterialCode } from "@/lib/material-code-display";
import { packageUnits, type ChildLabel, type MaterialPosition, type MaterialTemplate, type MaterialType, type PackageDetail, type PackagePage, type TrackingMode } from "@/lib/material-packages";

const PAGE_SIZE = 15;
const MAX_IMAGE_SIZE = 5 * 1024 * 1024;
const labelNames = { DG: "DG Sets", AE: "Acoustic Enclosures" };
const selectClass = "h-10 rounded-md border bg-background px-3 text-sm";
const errorText = (error: unknown) => error instanceof Error ? error.message : "The request could not be completed.";

type Draft = {
  key: string;
  component_id?: number;
  name: string;
  quantity: string;
  uom: string;
  tracking: TrackingMode;
};

function PackageRegistration({ onClose, onRegistered }: {
  onClose: () => void;
  onRegistered: (record: PackageDetail) => void;
}) {
  const [templates, setTemplates] = useState<MaterialTemplate[]>([]);
  const [type, setType] = useState<MaterialType | "">("");
  const [additional, setAdditional] = useState<Draft[]>([]);
  const [file, setFile] = useState<File>();
  const [preview, setPreview] = useState("");
  const [parent, setParent] = useState("");
  const [validating, setValidating] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [fileError, setFileError] = useState("");
  const uploadAttempt = useRef(0);
  const pendingSave = useRef(false);
  const selectedTemplate = templates.find(({ code }) => code === type);

  useEffect(() => {
    let active = true;
    api.getMaterialPackageTemplates().then((rows) => { if (active) setTemplates(rows); })
      .catch((error) => { if (active) setError(errorText(error)); });
    return () => { active = false; uploadAttempt.current += 1; };
  }, []);

  useEffect(() => {
    if (!file) { setPreview(""); return; }
    const url = URL.createObjectURL(file);
    setPreview(url);
    return () => URL.revokeObjectURL(url);
  }, [file]);

  function chooseType(value: MaterialType | "") {
    setType(value);
    setAdditional([]);
  }

  async function chooseFile(files: FileList | null) {
    if (pendingSave.current || !files?.length) return;
    const attempt = ++uploadAttempt.current;
    setParent("");
    setFile(undefined);
    setFileError("");
    setValidating(false);
    const image = files.item(0);
    if (!image || files.length !== 1 || !/\.(png|jpe?g)$/i.test(image.name) || image.size > MAX_IMAGE_SIZE) {
      setFileError("Choose one PNG, JPG or JPEG image up to 5 MB.");
      return;
    }
    setFile(image);
    setValidating(true);
    try {
      const result = await api.validateMaterialParent(image);
      if (attempt === uploadAttempt.current) setParent(result.payload);
    } catch (error) {
      if (attempt === uploadAttempt.current) setFileError(errorText(error));
    } finally {
      if (attempt === uploadAttempt.current) setValidating(false);
    }
  }

  function updateDraft(key: string, updates: Partial<Draft>) {
    setAdditional((rows) => rows.map((row) => row.key === key ? { ...row, ...updates } : row));
  }

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!type || !file || !parent || pendingSave.current) return;
    const description = String(new FormData(event.currentTarget).get("description") ?? "");
    const additional_components = additional.map(({ name, quantity, uom, tracking }) => ({ name, quantity, uom, tracking }));
    pendingSave.current = true;
    setSaving(true);
    setError("");
    try {
      onRegistered(await api.registerMaterialPackage(file, { type, additional_components, description }));
    } catch (error) {
      setError(errorText(error));
    } finally {
      pendingSave.current = false;
      setSaving(false);
    }
  }

  return <Dialog open onOpenChange={(open) => { if (!open && !pendingSave.current) onClose(); }}>
    <DialogContent className="flex max-h-[88vh] flex-col overflow-hidden border-slate-300 bg-slate-50 p-0 shadow-2xl sm:max-w-4xl">
      <DialogHeader className="shrink-0 border-b border-slate-200 bg-white px-6 py-5 pr-14">
        <DialogTitle className="text-2xl font-bold tracking-tight text-slate-950">Add Material</DialogTitle>
        <DialogDescription className="mt-1 text-sm leading-5 text-slate-700">Register a physical DG or AE package and generate its child labels.</DialogDescription>
      </DialogHeader>
      <form className="min-h-0 flex-1 overflow-y-auto" onSubmit={(event) => void save(event)}>
        <fieldset className="grid gap-5 px-6 py-5" disabled={saving}>
          <div className="grid items-start gap-4 sm:grid-cols-[1.1fr_1fr_1fr]">
            <label className="grid min-w-0 gap-2 text-sm font-semibold text-slate-900">Master material type
              <select className={`${selectClass} border-slate-300 bg-white font-medium text-slate-900 outline-none transition focus:border-blue-700 focus:ring-2 focus:ring-blue-700/20`} required value={type} onChange={(event) => chooseType(event.target.value as MaterialType | "")}>
                <option value="">Select DG or AE</option>
                {templates.map((template) => <option key={template.code} value={template.code}>{template.name} ({template.code})</option>)}
              </select>
            </label>
            <label className="grid min-w-0 gap-2 text-sm font-semibold text-slate-900">Material name<Input readOnly value={selectedTemplate?.name ?? ""} className="border-slate-300 bg-slate-100 font-semibold text-slate-900" /></label>
            <label className="grid min-w-0 gap-2 text-sm font-semibold text-slate-900">Next master code<Input readOnly value={displayMaterialCode(selectedTemplate?.next_code ?? "")} className="border-slate-300 bg-slate-100 font-mono font-semibold text-slate-900" /></label>
            {type && <p className="-mt-2 text-xs leading-4 text-slate-600 sm:col-span-3">Final code is assigned when the material is saved.</p>}
          </div>
          <div className="grid gap-4 rounded-xl border border-dashed border-blue-300 bg-white p-4 sm:grid-cols-[minmax(0,1fr)_auto]"
            onDragOver={(event) => event.preventDefault()}
            onDrop={(event) => { event.preventDefault(); void chooseFile(event.dataTransfer.files); }}>
            <div className="min-w-0 space-y-2">
              <label className="grid gap-2 text-sm font-semibold text-slate-900"><span className="flex items-center gap-2"><Upload className="size-4 text-blue-700" /> Original Parent QR image <span className="text-xs font-semibold uppercase tracking-wide text-blue-800">Required</span></span>
                <Input type="file" accept=".png,.jpg,.jpeg,image/png,image/jpeg" className="h-auto min-h-11 cursor-pointer border-slate-300 bg-white py-2 text-sm text-slate-800 file:mr-3 file:rounded-md file:border-0 file:bg-blue-800 file:px-3 file:py-1.5 file:font-semibold file:text-white hover:file:bg-blue-900" onChange={(event) => {
                  void chooseFile(event.currentTarget.files);
                  event.currentTarget.value = "";
                }} />
              </label>
              <p className="text-xs leading-5 text-slate-600">{file ? file.name : "Choose or drop a PNG, JPG or JPEG image (up to 5 MB)."}</p>
              {validating && <p role="status" className="text-sm font-medium text-blue-800">Reading QR image…</p>}
              {fileError && <p role="alert" className="text-sm font-medium text-red-700">{fileError}</p>}
              {parent && <p className="flex min-w-0 flex-wrap items-center gap-2 break-all text-sm text-slate-900"><Badge className="shrink-0 border border-emerald-300 bg-emerald-50 text-emerald-800">QR verified</Badge> {parent}</p>}
            </div>
            {preview && <img className="size-28 justify-self-start rounded-lg border border-slate-300 bg-white p-1 object-contain sm:justify-self-end" src={preview} alt="Uploaded Parent QR preview" />}
          </div>
          {selectedTemplate && <section className="space-y-4 rounded-xl border border-blue-200 bg-white p-4 shadow-sm sm:p-5">
            <details className="group">
              <summary className="flex cursor-pointer list-none items-center justify-between gap-3 text-sm font-bold text-slate-900 marker:hidden">
                <span>Standard sub-materials <span className="ml-1 rounded-full bg-blue-100 px-2 py-0.5 text-xs font-bold text-blue-900">{selectedTemplate.components.length}</span></span>
                <span className="text-xs font-semibold text-blue-800 group-open:hidden">Show list</span><span className="hidden text-xs font-semibold text-blue-800 group-open:inline">Hide list</span>
              </summary>
              {selectedTemplate.provisional && <p role="note" className="mt-3 flex items-start gap-2 rounded-md border-l-4 border-amber-500 bg-amber-50 px-3 py-2 text-xs font-medium leading-5 text-amber-950">
                <Info className="mt-0.5 size-4 shrink-0" /><span><strong>Provisional testing defaults:</strong> 1 PCS per component. Client BOM confirmation is pending.</span>
              </p>}
              <ul className="mt-3 grid min-w-0 grid-cols-1 gap-2 sm:grid-cols-2 sm:auto-rows-fr">
                {selectedTemplate.components.map((component) => <li key={component.component_id} className="flex h-full min-h-14 min-w-0 items-center gap-3 rounded-lg border border-slate-200 bg-slate-50 px-3 py-2.5">
                  <span className="min-w-0 flex-1 break-words text-sm font-semibold leading-5 text-slate-900">{component.name}</span>
                  <span className="flex shrink-0 flex-col items-end gap-1">
                    <span className="rounded-md bg-white px-2 py-1 text-xs font-bold text-slate-800 ring-1 ring-slate-300">{component.quantity} {component.uom}</span>
                    <span className="text-[10px] font-semibold uppercase tracking-wide text-slate-600">{component.tracking === "INDIVIDUAL" ? "Individual" : "Batch"}</span>
                  </span>
                </li>)}
              </ul>
            </details>
            <div className="space-y-3 border-t border-slate-200 pt-4">
              <h3 className="text-sm font-bold text-slate-900">Additional sub-materials <span className="font-normal text-slate-600">(optional)</span></h3>
              {additional.map((row) => <div className="grid items-end gap-3 rounded-lg border border-slate-200 bg-slate-50 p-3 sm:grid-cols-2 lg:grid-cols-[minmax(0,1.6fr)_minmax(90px,.55fr)_minmax(115px,.7fr)_minmax(145px,.9fr)_auto]" key={row.key}>
                <label className="grid min-w-0 gap-1.5 text-xs font-semibold text-slate-700">Component name<Input aria-label="Additional sub-material name" placeholder="Enter component" required maxLength={256}
                  value={row.name} onChange={(event) => updateDraft(row.key, { name: event.target.value })} /></label>
                <label className="grid gap-1.5 text-xs font-semibold text-slate-700">Quantity<Input aria-label={`Quantity for ${row.name || "additional component"}`} placeholder="Qty" type="number" min={row.tracking === "INDIVIDUAL" ? 1 : 0.0001}
                  step={row.tracking === "INDIVIDUAL" ? 1 : 0.0001} required value={row.quantity}
                  onChange={(event) => updateDraft(row.key, { quantity: event.target.value })} />
                </label>
                <label className="grid gap-1.5 text-xs font-semibold text-slate-700">Unit<select aria-label={`Unit for ${row.name || "additional component"}`} className={`${selectClass} border-slate-300 bg-white text-slate-900`} value={row.uom}
                  onChange={(event) => updateDraft(row.key, { uom: event.target.value })}>
                  {packageUnits.filter((unit) => row.tracking !== "INDIVIDUAL" || ["PCS", "SET", "BOX", "BUNDLE"].includes(unit))
                    .map((unit) => <option key={unit}>{unit}</option>)}
                </select></label>
                <label className="grid gap-1.5 text-xs font-semibold text-slate-700">Tracking<select aria-label={`Tracking for ${row.name || "additional component"}`} className={`${selectClass} border-slate-300 bg-white text-slate-900`} value={row.tracking}
                  onChange={(event) => {
                    const tracking = event.target.value as TrackingMode;
                    updateDraft(row.key, { tracking, uom: tracking === "INDIVIDUAL" && !["PCS", "SET", "BOX", "BUNDLE"].includes(row.uom) ? "PCS" : row.uom });
                  }}>
                  <option value="BATCH">Quantity batch</option><option value="INDIVIDUAL">Individual items</option>
                </select></label>
                <Button type="button" size="sm" variant="outline" className="border-slate-300 text-slate-700 hover:border-red-300 hover:bg-red-50 hover:text-red-800" onClick={() => setAdditional((rows) => rows.filter(({ key }) => key !== row.key))}>Remove</Button>
              </div>)}
              <Button type="button" variant="outline" className="border-blue-300 font-semibold text-blue-900 hover:bg-blue-50" disabled={additional.length >= 100} onClick={() => setAdditional((rows) => [...rows, {
                key: crypto.randomUUID(), name: "", quantity: "", uom: "PCS", tracking: "BATCH",
              }])}><Plus className="size-4" /> Add additional sub-material</Button>
            </div>
          </section>}
          <label className="grid gap-2 text-sm font-semibold text-slate-900">Notes <span className="font-normal text-slate-600">(optional)</span><Input name="description" maxLength={2000} className="border-slate-300 bg-white text-slate-900" /></label>
        </fieldset>
        {error && <p role="alert" className="mx-6 mb-3 rounded-lg border border-red-300 bg-red-50 px-3 py-2 text-sm font-medium text-red-800">{error}</p>}
        <DialogFooter className="sticky bottom-0 z-10 border-t border-slate-200 bg-white/95 px-6 py-4 backdrop-blur">
          <Button type="button" variant="outline" className="border-slate-300 font-semibold text-slate-800" disabled={saving} onClick={onClose}>Cancel</Button>
          <Button type="submit" className="bg-blue-800 font-semibold text-white shadow-sm hover:bg-blue-900" disabled={saving || validating || !parent || !type}>
            {saving ? <Loader2 className="size-4 animate-spin" /> : <QrCode className="size-4" />} Save Material &amp; Generate QRs
          </Button>
        </DialogFooter>
      </form>
    </DialogContent>
  </Dialog>;
}

function ParentImage({ id }: { id: string }) {
  const [image, setImage] = useState("");
  const [error, setError] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    let url: string | undefined;
    api.getMaterialPackageImage(id, controller.signal).then((blob) => {
      if (controller.signal.aborted) return;
      url = URL.createObjectURL(blob);
      setImage(url);
    }).catch((error) => { if (!controller.signal.aborted) setError(errorText(error)); });
    return () => { controller.abort(); if (url) URL.revokeObjectURL(url); };
  }, [id]);
  return error ? <p role="alert" className="text-sm text-destructive">{error}</p>
    : image ? <img className="max-h-48 max-w-full rounded-lg border object-contain" src={image} alt="Original supplier Parent QR" />
    : <p role="status" className="text-sm">Loading original QR image…</p>;
}

function ChildPreview({ code, child }: { code: string; child: ChildLabel }) {
  const [src, setSrc] = useState("");
  useEffect(() => {
    let active = true;
    renderChildLabel(code, child).then((url) => { if (active) setSrc(url); })
      .catch((error) => { if (active) toast.error(errorText(error)); });
    return () => { active = false; };
  }, [code, child]);
  return src ? <img className="w-full max-w-64 rounded-lg border" src={src} alt={`QR label for ${child.name}`} /> : null;
}

type DetailSelection = { record: PackageDetail; section: "details" | "parent" | "children" | "edit"; matched?: string };

function WarehouseLocations({ position, compact = false }: { position?: MaterialPosition; compact?: boolean }) {
  const locations = position?.locations ?? [];
  if (!locations.length) return <span className="text-sm text-muted-foreground">No confirmed storage location</span>;
  const visible = compact ? locations.slice(0, 1) : locations;
  return <ul className="space-y-1 text-sm">
    {visible.map((location) => <li key={location} className="break-words">{location}</li>)}
    {locations.length > visible.length && (
      <li className="text-xs text-muted-foreground">+{locations.length - visible.length} more</li>
    )}
  </ul>;
}

function PackageDetails({ selection, onClose, onEdited }: {
  selection: DetailSelection; onClose: () => void; onEdited: (record: PackageDetail) => void;
}) {
  const { record, section, matched } = selection;
  const [materialCode, setMaterialCode] = useState(displayMaterialCode(record.code));
  const [materialType, setMaterialType] = useState<MaterialType>(record.type);
  const [materialStatus, setMaterialStatus] = useState(record.status);
  const [materialName, setMaterialName] = useState(record.name);
  const [notes, setNotes] = useState(record.description ?? "");
  const [saving, setSaving] = useState(false);
  const [labelPage, setLabelPage] = useState(1);
  const [preview, setPreview] = useState<ChildLabel>();
  const exporting = useRef(false);
  const [busy, setBusy] = useState(false);
  const labels = matched ? record.children.filter((child) => child.payload === matched) : record.children;
  const position = matched ? labels[0]?.position : record.position;

  async function exportLabels(selected: ChildLabel[], print: boolean) {
    if (exporting.current) return;
    const popup = print ? window.open("", "_blank") : null;
    if (print && !popup) { toast.error("Allow pop-ups to print labels."); return; }
    if (popup) popup.opener = null;
    exporting.current = true;
    setBusy(true);
    try {
      const urls = [];
      for (const child of selected) urls.push(await renderChildLabel(record.code, child));
      if (popup) {
        popup.document.open();
        popup.document.write(labelDocument(urls));
        popup.document.close();
        await Promise.all(Array.from(popup.document.images, (image) => image.decode()));
        popup.focus();
        popup.print();
      } else if (selected.length === 1 && selected[0] && urls[0]) {
        downloadLabelFile(urls[0], selected[0].payload + ".png");
      } else {
        const file = URL.createObjectURL(new Blob([labelDocument(urls)], { type: "text/html" }));
        downloadLabelFile(file, record.code + "-child-labels.html");
        window.setTimeout(() => URL.revokeObjectURL(file), 30_000);
      }
    } catch (error) {
      popup?.close();
      toast.error(errorText(error));
    } finally {
      setBusy(false);
      exporting.current = false;
    }
  }

  return <Dialog open onOpenChange={(open) => { if (!open && !saving) onClose(); }}>
    <DialogContent className="flex max-h-[88vh] flex-col overflow-hidden border-slate-300 bg-slate-50 p-0 shadow-2xl sm:max-w-3xl">
      <DialogHeader className="shrink-0 border-b border-slate-200 bg-white px-6 py-5 pr-14"><DialogTitle>{section === "edit" ? "Edit Material" : displayMaterialCode(record.code) + " · " + record.name}</DialogTitle>
        <DialogDescription>{section === "edit" ? "Review package details and update the material name or notes." : "Registered material and its permanent QR identities."}</DialogDescription>
      </DialogHeader>
      {section === "edit" ? <form className="min-h-0 flex-1 overflow-y-auto" onSubmit={async (event) => {
        event.preventDefault();
        if (saving) return;
        setSaving(true);
        try { onEdited(await api.editMaterialPackage(record.id, {
          material_code: displayMaterialCode(materialCode) === displayMaterialCode(record.code)
            ? record.code
            : canonicalMaterialCode(materialCode),
          type: materialType, status: materialStatus,
          material_name: materialName, description: notes,
        })); }
        catch (error) { toast.error(errorText(error)); }
        finally { setSaving(false); }
      }}>
        <fieldset className="grid gap-4 px-6 py-5" disabled={saving}>
          <div className="grid gap-2 rounded-lg border border-blue-200 bg-blue-50 p-3 sm:grid-cols-[1fr_auto] sm:items-center">
            <p className="text-sm font-medium leading-5 text-blue-950">Edit the master code, type, status, name, or notes. Existing Parent and Child QR payloads remain unchanged.</p>
            <Badge className="w-fit border border-blue-200 bg-white text-blue-900">Editable details</Badge>
          </div>
          <div className="grid gap-2 sm:grid-cols-3">
            <label className="grid min-w-0 gap-1.5 text-xs font-semibold text-slate-700">Master material code
              <Input required minLength={5} maxLength={32} pattern="(DG|AE)-[0-9]{2,}" value={materialCode} onChange={(event) => setMaterialCode(event.target.value.toUpperCase())}
                className="h-10 border-slate-300 bg-white font-mono font-semibold text-slate-900 focus-visible:border-blue-700 focus-visible:ring-blue-700/20" />
            </label>
            <label className="grid min-w-0 gap-1.5 text-xs font-semibold text-slate-700">Material type
              <select className={`${selectClass} border-slate-300 bg-white font-semibold text-slate-900`} value={materialType} onChange={(event) => {
                const next = event.target.value as MaterialType;
                setMaterialType(next);
                setMaterialCode((current) => current.replace(/^(DG|AE)-/, `${next}-`));
              }}>
                <option value="DG">DG Set (DG)</option><option value="AE">Acoustic Enclosure (AE)</option>
              </select>
            </label>
            <label className="grid min-w-0 gap-1.5 text-xs font-semibold text-slate-700">Status
              <select className={`${selectClass} border-slate-300 bg-white font-semibold text-slate-900`} value={materialStatus} onChange={(event) => setMaterialStatus(event.target.value as PackageDetail["status"])}>
                <option value="Active">Active</option><option value="Inactive">Inactive</option>
              </select>
            </label>
          </div>
          <section className="grid gap-3 rounded-xl border border-blue-200 bg-white p-4 shadow-sm">
            <h3 className="text-sm font-bold text-slate-900">Editable material details</h3>
            <label className="grid gap-1.5 text-sm font-semibold text-slate-900">Material name
              <Input required maxLength={256} autoComplete="off" value={materialName} onChange={(event) => setMaterialName(event.target.value)} className="h-11 border-slate-300 bg-white text-slate-900 focus-visible:border-blue-700 focus-visible:ring-blue-700/20" />
            </label>
            <label className="grid gap-1.5 text-sm font-semibold text-slate-900">Notes <span className="font-normal text-slate-600">(optional)</span>
              <textarea value={notes} onChange={(event) => setNotes(event.target.value)} maxLength={2000} rows={3} placeholder="Add or update package notes"
                className="w-full resize-y rounded-md border border-slate-300 bg-white px-3 py-2 text-sm font-normal text-slate-900 outline-none transition placeholder:text-slate-500 focus:border-blue-700 focus:ring-2 focus:ring-blue-700/20" />
            </label>
          </section>
          <section className="grid gap-2 rounded-lg border border-slate-200 bg-white p-3">
            <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-600">Original Parent QR · fixed</h3>
            <p className="break-all font-mono text-sm font-semibold text-slate-900">{record.parent_qr}</p>
          </section>
          <details className="rounded-lg border border-slate-200 bg-white p-3">
            <summary className="cursor-pointer text-sm font-semibold text-slate-800">View generated sub-materials ({record.children.length}) · QR identities fixed</summary>
            <ul className="mt-3 grid gap-2 sm:grid-cols-2">
              {record.children.map((child) => <li key={child.payload} className="grid min-w-0 gap-1 rounded-lg border border-slate-200 bg-slate-50 px-3 py-2.5">
                <span className="break-words text-sm font-semibold text-slate-900">{child.name}</span>
                <span className="text-xs font-medium text-slate-700">{child.quantity} {child.uom} · {child.tracking === "INDIVIDUAL" ? "Individual" : "Batch"}</span>
                <span className="break-all font-mono text-[11px] text-slate-600">{child.payload}</span>
              </li>)}
            </ul>
          </details>
        </fieldset>
        <DialogFooter className="sticky bottom-0 z-10 border-t border-slate-200 bg-white/95 px-6 py-4 backdrop-blur">
          <Button type="button" variant="outline" className="border-slate-300 font-semibold text-slate-800" disabled={saving} onClick={onClose}>Cancel</Button>
          <Button type="submit" className="bg-blue-800 font-semibold text-white hover:bg-blue-900" disabled={saving || !materialName.trim() || !/^(DG|AE)-\d{2,}$/.test(materialCode) || !materialCode.startsWith(`${materialType}-`)}>
            {saving ? <Loader2 className="size-4 animate-spin" /> : null} Save changes
          </Button>
        </DialogFooter>
      </form> : <div className="min-h-0 flex-1 space-y-5 overflow-y-auto px-6 py-5">
        <div className="flex flex-wrap items-center gap-2 text-sm"><Badge variant="outline">{record.status}</Badge>
          {record.description && <span className="min-w-0 flex-1 text-slate-700">{record.description}</span>}
        </div>
        {section === "details" && position && (
          <section className="grid gap-4 rounded-xl border border-blue-200 bg-blue-50 p-4 sm:grid-cols-2">
            <div className="space-y-1">
              <h3 className="text-xs font-semibold text-slate-600">Current stage</h3>
              <p className="font-semibold text-slate-900">{position.stage}</p>
              {position.stages && <p className="text-xs text-slate-600">{position.stages.join(" / ")}</p>}
              {position.reference && <p className="text-xs text-slate-600">{position.reference}</p>}
            </div>
            <div className="space-y-1">
              <h3 className="text-xs font-semibold text-slate-600">Warehouse locations</h3>
              <WarehouseLocations position={position} />
            </div>
          </section>
        )}
        <section className="grid gap-3 rounded-xl border border-slate-200 bg-white p-4 sm:grid-cols-[minmax(0,1fr)_auto] sm:items-center">
          <div className="min-w-0 space-y-2">
            <h3 className="font-semibold text-slate-900">Original Parent QR</h3>
            <p className="break-all font-mono text-sm text-slate-700">{record.parent_qr}</p>
          </div>
          <ParentImage id={record.id} />
        </section>
        {section !== "parent" && <section className="space-y-3">
          <div className="sticky top-0 z-10 -mx-1 flex flex-wrap items-center justify-between gap-2 bg-slate-50/95 p-1 backdrop-blur">
            <h3 className="font-semibold text-slate-900">{matched ? "Matched Child QR" : `Sub-material QRs (${record.children.length})`}</h3>
            <div className="flex flex-wrap gap-2 sm:justify-end">
              <Button variant="outline" size="sm" disabled={busy} onClick={() => void exportLabels(record.children, false)}><Download /> Download All Child QR Labels</Button>
              <Button variant="outline" size="sm" disabled={busy} onClick={() => void exportLabels(record.children, true)}><Printer /> Print All Child QR Labels</Button>
            </div>
          </div>
          <div className="space-y-2">
          {labels.slice((labelPage - 1) * 10, labelPage * 10).map((child) => <div key={child.payload} className="grid min-w-0 gap-3 rounded-lg border border-slate-200 bg-white p-3 sm:grid-cols-[minmax(0,1fr)_auto] sm:items-center">
              <div className="min-w-0"><div className="break-words font-semibold text-slate-900">{child.name}</div><p className="mt-1 break-all font-mono text-xs text-slate-600">{child.payload} · {child.quantity} {child.uom}</p></div>
              <div className="flex flex-wrap gap-1 sm:justify-end">
                <Button variant="ghost" size="sm" onClick={() => setPreview(preview?.payload === child.payload ? undefined : child)}><QrCode /> {preview?.payload === child.payload ? "Hide QR" : "View QR"}</Button>
                <Button variant="ghost" size="sm" disabled={busy} onClick={() => void exportLabels([child], false)}><Download /> Download QR</Button>
                <Button variant="ghost" size="sm" disabled={busy} onClick={() => void exportLabels([child], true)}><Printer /> Print QR</Button>
              </div>
              {section === "details" && child.position && (
                <div className="space-y-1 border-t pt-2 sm:col-span-2">
                  <Badge variant="secondary">{child.position.stage}</Badge>
                  {child.position.stages && <p className="text-xs text-muted-foreground">{child.position.stages.join(" / ")}</p>}
                  <WarehouseLocations position={child.position} />
                </div>
              )}
            {preview?.payload === child.payload && <ChildPreview code={record.code} child={child} />}
          </div>)}
          </div>
          {labels.length > 10 && <AdminTablePagination page={labelPage} total={labels.length} itemLabel="labels" onPageChange={setLabelPage} />}
        </section>}
      </div>}
    </DialogContent>
  </Dialog>;
}

export function MaterialPackagesPanel() {
  const [data, setData] = useState<PackagePage>();
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState("");
  const [search, setSearch] = useState("");
  const [type, setType] = useState("");
  const [status, setStatus] = useState("");
  const [page, setPage] = useState(1);
  const [refresh, setRefresh] = useState(0);
  const [add, setAdd] = useState(false);
  const [selection, setSelection] = useState<DetailSelection>();

  useEffect(() => {
    const controller = new AbortController();
    setBusy(true);
    setError("");
    const query = new URLSearchParams({ offset: String((page - 1) * PAGE_SIZE) });
    if (search) query.set("search", search);
    if (type) query.set("type", type);
    if (status) query.set("status", status);
    const timeout = window.setTimeout(() => {
      api.getMaterialPackages(query, controller.signal).then((result) => {
        if (controller.signal.aborted) return;
        setData(result);
        if (page > 1 && !result.items.length) setPage(Math.max(1, Math.ceil(result.total / PAGE_SIZE)));
      }).catch((error) => { if (!controller.signal.aborted) setError(errorText(error)); })
        .finally(() => { if (!controller.signal.aborted) setBusy(false); });
    }, search ? 250 : 0);
    return () => { window.clearTimeout(timeout); controller.abort(); };
  }, [refresh, page, search, type, status]);

  async function openDetails(id: string, section: DetailSelection["section"]) {
    try {
      const record = await api.getMaterialPackage(id);
      const matched = section === "details" ? record.children.find((child) => child.payload === search)?.payload : undefined;
      setSelection({ record, section, matched });
    }
    catch (error) { toast.error(errorText(error)); }
  }

  return <section className="space-y-4">
    {data && <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
      {(["DG", "AE"] as const).map((key) => <Card key={key} className="overflow-hidden border-slate-200 bg-white shadow-sm">
        <CardHeader className={`border-b p-4 pb-3 ${key === "DG" ? "bg-blue-50" : "bg-indigo-50"}`}>
          <CardTitle className="flex min-h-10 items-center justify-between gap-2 text-sm font-bold text-slate-900">
            {labelNames[key]}<Badge variant="outline" className={`${key === "DG" ? "border-blue-200 text-blue-800" : "border-indigo-200 text-indigo-800"}`}>{key}</Badge>
          </CardTitle>
        </CardHeader>
        <CardContent className="grid grid-cols-3 divide-x divide-slate-200 px-2 py-4 text-center sm:px-3">
          <div className="px-1"><strong className="block text-xl font-bold tabular-nums text-slate-950">{data.targets[key] ?? 0}</strong><span className="mt-1 block text-xs font-medium text-slate-600">Planned</span></div>
          <div className="px-1"><strong className="block text-xl font-bold tabular-nums text-emerald-700">{data.registered[key] ?? 0}</strong><span className="mt-1 block text-xs font-medium text-slate-600">Registered</span></div>
          <div className="px-1"><strong className="block text-xl font-bold tabular-nums text-amber-700">{Math.max(0, (data.targets[key] ?? 0) - (data.registered[key] ?? 0))}</strong><span className="mt-1 block text-xs font-medium text-slate-600">Pending</span></div>
        </CardContent>
      </Card>)}
      {[
        { title: "Registered master materials", count: (data.registered.DG ?? 0) + (data.registered.AE ?? 0) },
        { title: "Generated Child QRs", count: data.child_count },
      ].map(({ title, count }) => <Card key={title} className="flex min-h-[148px] flex-col justify-between border-slate-200 bg-white shadow-sm">
        <CardHeader className="p-4 pb-2"><CardTitle className="text-sm font-semibold text-slate-700">{title}</CardTitle></CardHeader>
        <CardContent className="flex items-end justify-between px-4 pb-4">
          <span className="text-3xl font-bold tabular-nums text-slate-950">{count}</span>
          <span className="rounded-full bg-blue-50 px-2.5 py-1 text-xs font-semibold text-blue-800">All packages</span>
        </CardContent>
      </Card>)}
    </div>}
    <Card className="shadow-sm">
      <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-3 border-b border-slate-200 p-4 sm:p-5">
        <div className="min-w-0">
          <CardTitle className="flex items-center gap-2 text-base font-bold text-slate-900"><QrCode className="size-4 text-blue-700" /> DG &amp; AE Packages</CardTitle>
          <p className="mt-1 text-sm text-slate-600">Find a package or sub-material by name, code, or QR.</p>
        </div>
        <div className="flex shrink-0 gap-2">
          <Button size="icon" variant="outline" className="border-slate-300 bg-white text-slate-700 hover:bg-slate-100" aria-label="Refresh packages" onClick={() => setRefresh((value) => value + 1)}><RefreshCw /></Button>
          {data?.can_write && <Button className="bg-blue-800 font-semibold text-white hover:bg-blue-900" onClick={() => setAdd(true)}><Plus /> Add Material</Button>}
        </div>
      </CardHeader>
      <CardContent className="space-y-4 px-4 pb-4">
        <div className="flex flex-wrap gap-2">
          <Input className="min-w-48 flex-1" aria-label="Search packages and sub-materials" placeholder="Search by code, name, or QR" maxLength={8192}
            value={search} onChange={(event) => { setSearch(event.target.value); setPage(1); }} />
          <select className={selectClass} aria-label="Package type" value={type} onChange={(event) => { setType(event.target.value); setPage(1); }}>
            <option value="">All types</option><option value="DG">DG Set</option><option value="AE">Acoustic Enclosure</option>
          </select>
          <select className={selectClass} aria-label="Package status" value={status} onChange={(event) => { setStatus(event.target.value); setPage(1); }}>
            <option value="">All statuses</option><option>Active</option><option>Inactive</option>
          </select>
        </div>
        {error ? <p role="alert" className="text-sm text-destructive">{error}</p> : busy ? <p role="status" className="text-sm">Loading registered packages…</p>
          : !data?.items.length ? <p className="rounded-lg border border-dashed p-4 text-sm text-muted-foreground">No registered packages match these filters.</p>
          : <div className="overflow-x-auto"><table className="w-full text-left text-sm">
            <thead className="bg-blue-50"><tr>{["Master code", "Material", "Current stage", "Warehouse location", "Status", "Actions"].map((heading) =>
              <th key={heading} className={`p-3 ${heading === "Actions" ? "text-right" : ""}`}>{heading}</th>)}</tr></thead>
            <tbody>{data.items.map((item) => <tr className="border-b" key={item.id}>
              <td className="p-3">
                <button className="font-mono font-semibold text-primary hover:underline focus-visible:underline"
                  type="button" onClick={() => void openDetails(item.id, "details")}>{displayMaterialCode(item.code)}</button>
              </td>
              <td className="p-3">{item.name}</td>
              <td className="p-3">
                <Badge variant="secondary" className="whitespace-normal">{item.position?.stage ?? "Stage unavailable"}</Badge>
                {item.position?.stages && <p className="mt-1 text-xs text-slate-600">{item.position.stages.join(" / ")}</p>}
                {item.position?.reference && <p className="mt-1 text-xs text-muted-foreground">{item.position.reference}</p>}
              </td>
              <td className="min-w-40 p-3"><WarehouseLocations position={item.position} compact /></td>
              <td className="p-3"><Badge variant="outline">{item.status}</Badge></td>
              <td className="p-3 text-right"><DropdownMenu>
                <DropdownMenuTrigger asChild><Button size="icon" variant="outline" aria-label={`Actions for ${displayMaterialCode(item.code)}`}><MoreHorizontal /></Button></DropdownMenuTrigger>
                <DropdownMenuContent align="end">
                  <DropdownMenuItem onSelect={() => void openDetails(item.id, "details")}><Eye /> View Material Details</DropdownMenuItem>
                  {data.can_write && <DropdownMenuItem onSelect={() => void openDetails(item.id, "edit")}><Pencil /> Edit Material</DropdownMenuItem>}
                  <DropdownMenuItem onSelect={() => void openDetails(item.id, "parent")}><QrCode /> View Original Parent QR</DropdownMenuItem>
                  <DropdownMenuItem onSelect={() => void openDetails(item.id, "children")}><QrCode /> View Sub-material QRs</DropdownMenuItem>
                </DropdownMenuContent>
              </DropdownMenu></td>
            </tr>)}</tbody>
          </table></div>}
        {(data?.total ?? 0) > PAGE_SIZE && <AdminTablePagination page={page} pageSize={PAGE_SIZE} total={data!.total} itemLabel="packages" onPageChange={setPage} />}
      </CardContent>
    </Card>
    {add && <PackageRegistration onClose={() => setAdd(false)} onRegistered={(record) => {
      setAdd(false);
      setRefresh((value) => value + 1);
      setSelection({ record, section: "details" });
      toast.success(`${displayMaterialCode(record.code)} registered`);
    }} />}
    {selection && <PackageDetails key={selection.record.id + selection.section} selection={selection} onClose={() => setSelection(undefined)}
      onEdited={(record) => { setSelection({ record, section: "details" }); setRefresh((value) => value + 1); toast.success("Material details updated"); }} />}
  </section>;
}
