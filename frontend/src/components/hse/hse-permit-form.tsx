import { useEffect, useRef, useState, type FormEvent } from "react";
import { Camera, Minus, Plus, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { api } from "@/lib/api-client";
import { preparePhoto, readHsePreferences } from "@/lib/hse-preferences";
import { maxPermitHours, maxPermitImages, permitResponses, permitWindowError, shiftPermitTime, type PermitAnswer, type PermitDetail, type PermitResponse, type PermitTemplate } from "@/lib/hse";
import { ListSelect, PermitImageView, SignaturePad, useHseList } from "./hse-fields";

const field = "grid content-start gap-1.5 text-sm font-semibold";
const errorText = (error: unknown) => error instanceof Error ? error.message : "The request could not be completed.";

export function localIstInput(value?: string | Date) {
  if (!value) return "";
  return new Intl.DateTimeFormat("sv-SE", {
    timeZone: "Asia/Kolkata", year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit",
  }).format(new Date(value)).replace(" ", "T");
}

function savedAnswers(record?: PermitDetail): Record<string, PermitAnswer> {
  return Object.fromEntries(Object.entries(record?.responses ?? {}).map(([id, response]) =>
    [id, typeof response === "string" ? { answer: response } : response]));
}

export type PermitFormStart = { record?: PermitDetail; type?: string; photo?: File; assign?: boolean };

export function PermitForm({ templates, record: initial, type: initialType, photo, assign, close, saved }: PermitFormStart & {
  templates: PermitTemplate[]; close: () => void; saved: (record: PermitDetail) => void;
}) {
  // Once the first save succeeds, a retry edits that permit and never creates a second one.
  const [record, setRecord] = useState(initial);
  const [type, setType] = useState(initial?.permit_type ?? initialType ?? "");
  const [answers, setAnswers] = useState(() => savedAnswers(initial));
  const [fieldValues, setFieldValues] = useState<Record<string, string>>(() =>
    Object.fromEntries((initial?.field_values ?? []).map(({ id, value }) => [id, value])));
  const [actioner, setActioner] = useState(initial?.actioner_id ?? "");
  const [contractor, setContractor] = useState(initial?.contractor_company ?? "");
  const [site, setSite] = useState(() => initial ? initial.plant ?? "" : readHsePreferences().site);
  const [zone, setZone] = useState(initial?.zone ?? "");
  const [area, setArea] = useState(initial?.area ?? "");
  const [activity, setActivity] = useState(initial?.high_risk_activity ?? "");
  const [earliest] = useState(() => localIstInput(new Date()));
  const [starts, setStarts] = useState(() => localIstInput(initial?.starts_at) || earliest);
  const [ends, setEnds] = useState(() => localIstInput(initial?.ends_at));
  const [workers, setWorkers] = useState(initial?.worker_count ?? 1);
  const [requester, setRequester] = useState(initial?.requester_name ?? "");
  const [photos, setPhotos] = useState<File[]>([]);
  const [signature, setSignature] = useState<File>();
  const [showImages, setShowImages] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const camera = useRef<HTMLInputElement>(null);
  const master = useHseList(api.getHseMasterData);
  const actioners = useHseList(api.getHseActioners);

  const selected = templates.find(template => template.code === type);
  const sameType = record?.permit_type === type;
  const checks = sameType ? record.checks : selected?.checks ?? [];
  const schema = selected?.field_schema;
  const specific = schema?.fields ?? [];
  const storedImages = record?.images ?? [];
  const storedPhotos = storedImages.filter(image => image.purpose === "site");
  const storedSignature = storedImages.some(image => image.purpose === "signature");
  const supervisorLabel = schema?.supervisor_label ?? "Name of Competent Supervisor";
  const names = (kind: "site" | "contractor" | "zone" | "high_risk_activity") =>
    (master.data?.[kind] ?? []).map(({ name }) => ({ value: name, label: name }));

  async function addPhotos(files: File[]) {
    setError("");
    try {
      const prepared = await Promise.all(files.map(preparePhoto));
      if (storedPhotos.length + photos.length + prepared.length > maxPermitImages) throw new Error(`Add up to ${maxPermitImages} photos.`);
      setPhotos(current => [...current, ...prepared]);
    } catch (failure) { setError(errorText(failure)); }
  }
  useEffect(() => {
    if (photo) void preparePhoto(photo).then(file => setPhotos([file])).catch(failure => setError(errorText(failure)));
  }, [photo]);

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const submitting = ((event.nativeEvent as SubmitEvent).submitter as HTMLButtonElement | null)?.value !== "draft";
    const fields = new FormData(event.currentTarget);
    const value = (name: string) => String(fields.get(name) ?? "").trim();
    const problem = !type ? "Select a permit type."
      : !value("description") || !value("location") ? "Enter the work location and description before saving."
      : permitWindowError(starts, ends)
      ?? (submitting && !storedPhotos.length && !photos.length ? "Upload an image of the work area." : undefined)
      ?? (submitting && !storedSignature && !signature ? "Sign the permit before submitting." : undefined);
    if (problem) { setError(problem); return; }
    const body = new FormData();
    const supervisor = value("supervisor_name");
    body.set("permit", JSON.stringify({
      permit_type: type, description: value("description"), location: value("location"), work_location: value("location"),
      responsible_person: supervisor || requester.trim() || "Not recorded", supervisor_name: supervisor,
      worker_count: workers, starts_at: `${starts}:00+05:30`, ends_at: `${ends}:00+05:30`, remarks: value("remarks"),
      responses: answers, actioner_id: actioner || null, contractor_company: contractor, plant: site, zone, area,
      high_risk_activity: activity, associated_equipment: value("associated_equipment"), required_ppe: value("required_ppe"),
      additional_controls: value("additional_controls"), requester_name: requester.trim(),
      requester_designation: value("requester_designation"), project_reference: value("project_reference"),
      risk_assessment_reference: value("risk_assessment_reference"),
      requester_declaration: fields.get("requester_declaration") === "on",
      field_values: Object.fromEntries(specific.map(({ id }) => [id, fieldValues[id] ?? ""])),
    }));
    const file = fields.get("attachment");
    if (file instanceof File && file.size > 0) body.set("attachment", file);
    photos.forEach(item => body.append("images", item));
    if (signature) body.set("signature", signature);
    setBusy(true); setError("");
    try {
      const stored = await api.saveHsePermit(body, record?.id);
      setRecord(stored); setPhotos([]); setSignature(undefined);
      saved(submitting ? await api.transitionHsePermit(stored.id, "submit", "") : stored);
    } catch (failure) { setError(errorText(failure)); }
    finally { setBusy(false); }
  }

  return <Dialog open onOpenChange={open => { if (!open && !busy) close(); }}>
    <DialogContent className="flex max-h-[94dvh] flex-col overflow-hidden p-0 sm:max-w-3xl">
      <DialogHeader className="border-b px-6 py-5">
        <DialogTitle>{selected?.name ?? "Create Permit"}</DialogTitle>
        <DialogDescription>{schema?.scope ? `(${schema.scope})` : record?.number ?? "Select a permit type to start."}</DialogDescription>
      </DialogHeader>
      <form onSubmit={save} className="flex min-h-0 flex-col">
        <div className="min-h-0 flex-1 overflow-y-auto px-6 py-5"><fieldset disabled={busy} className="min-w-0 space-y-5">
          {selected?.demo_only && <p className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-950">
            This checklist is awaiting HSE approval. Its permits are demonstration only and cannot authorize work.</p>}
          <label className={field}>Permit type *
            <select className="h-10 w-full rounded-lg border border-input bg-background px-3 text-sm" aria-label="Permit type" required value={type}
              onChange={event => {
                const next = event.target.value;
                const back = next === record?.permit_type;
                setType(next); setAnswers(back ? savedAnswers(record) : {});
                setFieldValues(back ? Object.fromEntries((record?.field_values ?? []).map(({ id, value }) => [id, value])) : {});
              }}>
              <option value="">Select a permit type</option>
              {templates.map(template => <option key={template.code} value={template.code}>{template.name}</option>)}
            </select>
          </label>

          <ListSelect label="To Action / Attention Of" name="actioner" required autoFocus={assign} value={actioner} onChange={setActioner}
            list={actioners} options={[
              ...(record?.actioner_id && record.actioner_name && !actioners.data?.some(item => item.id === record.actioner_id)
                ? [{ value: record.actioner_id, label: record.actioner_name }] : []),
              ...(actioners.data ?? []).map(item => ({ value: item.id, label: `${item.name} · ${item.reference}` }))]}
            empty="No other permit approver is set up. Ask your administrator to assign one." />

          <div className="grid gap-4 sm:grid-cols-2">
            <ListSelect label="Issued to (Contractor Name)" name="contractor" required value={contractor} onChange={setContractor}
              list={master} options={names("contractor")} empty="No contractors yet. Add them in HSE Settings." />
            <label className={field}>Work Location *<Input name="location" defaultValue={record?.location} required maxLength={180} /></label>
            <ListSelect label="Zone" name="zone" required value={zone} onChange={next => { setZone(next); setArea(""); }}
              list={master} options={names("zone")} empty="No zones yet. Add them in HSE Settings." />
            <ListSelect label="Area" name="area" required value={area} onChange={setArea} list={master}
              options={(master.data?.area ?? []).filter(item => item.parent === zone).map(({ name }) => ({ value: name, label: name }))}
              empty={zone ? "No areas in this zone yet. Add them in HSE Settings." : "Select a zone first."} />
          </div>

          <p className="text-sm font-bold">Permits are only permitted to be live for no longer than {maxPermitHours} hours and will be subject to rejection</p>
          <div className="grid gap-4 sm:grid-cols-2">
            <label className={field}>Starts at (IST) *<Input type="datetime-local" required min={earliest} value={starts}
              onChange={event => {
                setStarts(event.target.value);
                if (permitWindowError(event.target.value, ends)) setEnds("");
              }} /></label>
            <label className={field}>Expires at (IST) *<Input type="datetime-local" required min={starts}
              max={starts && shiftPermitTime(starts, maxPermitHours)} value={ends} onChange={event => setEnds(event.target.value)} /></label>
            <label className={field}>Equipment used *<Input name="associated_equipment" required maxLength={4000}
              placeholder="Name or HSE tracking ID, separated by commas" defaultValue={record?.associated_equipment ?? ""} /></label>
            <ListSelect label="High Risk Activity" name="high_risk_activity" value={activity} onChange={setActivity}
              list={master} options={names("high_risk_activity")} empty="No activities yet. Add them in HSE Settings." />
            <div className={field}><label htmlFor="hse-workers">No. of workers *</label>
              <div className="flex gap-2">
                <Button type="button" size="icon" variant="outline" aria-label="Fewer workers" disabled={workers <= 1} onClick={() => setWorkers(value => value - 1)}><Minus /></Button>
                <Input id="hse-workers" type="number" min={1} max={10000} required className="text-center" value={workers || ""}
                  onChange={event => setWorkers(Number(event.target.value))} />
                <Button type="button" size="icon" variant="outline" aria-label="More workers" onClick={() => setWorkers(value => value + 1)}><Plus /></Button>
              </div></div>
            <label className={field}>Job specific PPE required *<Input name="required_ppe" required maxLength={4000} defaultValue={record?.required_ppe ?? ""} /></label>
          </div>
          <label className={field}>Description of works to be done *
            <Textarea name="description" defaultValue={record?.description} required maxLength={4000} /></label>

          {specific.map(({ id, label, kind, required }) => {
            const props = { maxLength: 500, required, value: fieldValues[id] ?? "",
              onChange: (event: { target: { value: string } }) => setFieldValues(current => ({ ...current, [id]: event.target.value })) };
            return <label className={field} key={id}>{label}{required && " *"}
              {kind === "textarea" ? <Textarea {...props} /> : <Input {...props} type={kind === "number" ? "number" : "text"}
                min={kind === "number" ? 0 : undefined} step={kind === "number" ? "any" : undefined} />}</label>;
          })}

          {checks.length > 0 && <section className="space-y-3">
            <h3 className="font-bold">HSE Precaution need to ensure before signing the permit</h3>
            <ol className="space-y-3">{checks.map((check, index) => {
              const answer = answers[check.id];
              const note = (change: Partial<PermitAnswer>) => setAnswers(current => ({ ...current, [check.id]: { ...current[check.id]!, ...change } }));
              return <li key={check.id}><fieldset className="rounded-lg border p-3 text-sm">
                <legend className="sr-only">{check.question}</legend>
                <p className="font-medium" aria-hidden="true">{index + 1}. {check.question}{(check.mandatory || check.required) && " *"}</p>
                <div className="mt-2 flex gap-6">{permitResponses.map(response => <label key={response} className="flex min-h-8 items-center gap-2">
                  <input type="radio" className="size-4 accent-primary" name={`check-${check.id}`} value={response}
                    required={check.mandatory || check.required} checked={answer?.answer === response}
                    onChange={() => setAnswers(current => ({ ...current, [check.id]: { ...current[check.id], answer: response as PermitResponse } }))} />
                  {response}</label>)}</div>
                {check.mandatory && answer && answer.answer !== "Yes" &&
                  <p className="mt-2 text-xs font-semibold text-destructive">This control must be in place before the permit can be submitted.</p>}
                {answer?.answer === "N/A" && <Input className="mt-2" required placeholder="Why is this not applicable?" aria-label={`Reason item ${index + 1} is not applicable`}
                  value={answer.na_justification ?? ""} onChange={event => note({ na_justification: event.target.value })} />}
                {answer?.answer === "No" && <Input className="mt-2" placeholder="Remarks" aria-label={`Remarks for item ${index + 1}`}
                  value={answer.remarks ?? ""} onChange={event => note({ remarks: event.target.value })} />}
              </fieldset></li>;
            })}</ol>
          </section>}

          <label className={field}>Additional controls<Textarea name="additional_controls" defaultValue={record?.additional_controls ?? ""} maxLength={4000} /></label>
          <label className="flex items-start gap-2 text-sm"><input type="checkbox" className="mt-0.5 size-4 accent-primary" name="requester_declaration"
            defaultChecked={record?.requester_declaration} required />
            <span>I understand the hazard involved and have taken all necessary precaution/controls as mentioned above *</span></label>

          <section className="space-y-2 text-sm"><h3 className="font-semibold">Please upload an image *</h3>
            <input ref={camera} type="file" className="hidden" accept="image/*" capture="environment" aria-label="Permit photo" onChange={event => {
              void addPhotos(Array.from(event.target.files ?? []));
              event.target.value = "";
            }} />
            <Button type="button" variant="outline" onClick={() => camera.current?.click()}><Camera /> Take or choose photo</Button>
            <p className="text-xs text-muted-foreground">{storedPhotos.length + photos.length} of {maxPermitImages} photos</p>
            {photos.map((item, index) => <div key={item.name + index} className="flex items-center justify-between rounded-lg border px-3 py-2">
              <span className="min-w-0 truncate">{item.name}</span>
              <Button type="button" size="icon" variant="ghost" aria-label={`Remove ${item.name}`}
                onClick={() => setPhotos(current => current.filter((_, position) => position !== index))}><X /></Button>
            </div>)}
          </section>

          <label className={field}>{supervisorLabel} *
            <Input name="supervisor_name" defaultValue={record?.supervisor_name ?? ""} required maxLength={180} /></label>
          <section className="space-y-3 rounded-xl border p-4"><h3 className="font-bold">PTW Signature</h3>
            <label className={field}>Requester Name *<Input value={requester} required maxLength={180} onChange={event => setRequester(event.target.value)} /></label>
            <SignaturePad key={String(storedSignature)} name={requester} saved={storedSignature} onChange={setSignature} />
            <label className={field}>Requester Title *<Input name="requester_designation" defaultValue={record?.requester_designation ?? ""} required maxLength={180} /></label>
          </section>

          <details className="rounded-xl border p-4"><summary className="cursor-pointer text-sm font-semibold">More details (optional)</summary>
            <div className="mt-4 grid gap-4 sm:grid-cols-2">
              <ListSelect label="Site" name="site" value={site} onChange={setSite} list={master} options={names("site")} empty="No sites yet. Add them in HSE Settings." />
              <label className={field}>Project / unit reference<Input name="project_reference" maxLength={120} defaultValue={record?.project_reference ?? ""} /></label>
              <label className={field}>Risk assessment / RAMS reference<Input name="risk_assessment_reference" maxLength={180} defaultValue={record?.risk_assessment_reference ?? ""} /></label>
              <label className={field}>Supporting document<Input type="file" name="attachment" accept=".pdf,.png,.jpg,.jpeg" />
                <span className="text-xs font-normal text-muted-foreground">{record?.attachment_name ? `Current file · ${record.attachment_name}` : "PDF, PNG, or JPEG up to 2 MB"}</span></label>
              <label className={`${field} sm:col-span-2`}>Remarks<Textarea name="remarks" defaultValue={record?.remarks} maxLength={4000} /></label>
            </div>
          </details>
          {showImages && <section aria-label="Document images" className="space-y-2">
            {storedImages.length ? <div className="grid grid-cols-2 gap-3 sm:grid-cols-3">
              {storedImages.map(image => <PermitImageView key={image.id} permitId={record!.id} image={image} />)}</div>
              : <p className="text-sm text-muted-foreground">No images saved yet. Photos above are saved with the permit.</p>}
          </section>}
        </fieldset></div>
        <div className="shrink-0 space-y-3 border-t px-6 py-4">
          {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
          <div className="flex flex-wrap justify-end gap-2">
            <Button type="submit" variant="ghost" value="draft" formNoValidate disabled={busy || !type}>Save Draft</Button>
            <Button type="button" variant="outline" aria-expanded={showImages} onClick={() => setShowImages(shown => !shown)}>DOCUMENT IMAGES</Button>
            <Button type="submit" value="submit" disabled={busy || !type}>{busy ? "Saving…" : "SUBMIT"}</Button>
          </div>
        </div>
      </form>
    </DialogContent>
  </Dialog>;
}
