import { useCallback, useEffect, useRef, useState, type PointerEvent } from "react";
import { PenLine, RefreshCw } from "lucide-react";
import { Button } from "@/components/ui/button";
import { api } from "@/lib/api-client";

const selectClass = "h-10 w-full min-w-0 rounded-lg border border-input bg-background px-3 text-sm";
const text = (error: unknown) => error instanceof Error ? error.message : "The list could not be loaded.";

/** Loads a list through the authenticated client, which renews an expiring session first. */
export function useHseList<T>(load: () => Promise<T>) {
  const loader = useRef(load);
  loader.current = load;
  const [data, setData] = useState<T>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(true);
  const request = useRef(0);
  const reload = useCallback(async () => {
    const id = ++request.current;
    setBusy(true); setError("");
    try { const result = await loader.current(); if (id === request.current) setData(result); }
    catch (failure) { if (id === request.current) setError(text(failure)); }
    finally { if (id === request.current) setBusy(false); }
  }, []);
  useEffect(() => {
    void reload();
    return () => { request.current += 1; };
  }, [reload]);
  return { data, error, busy, reload };
}

export function ListSelect({ label, name, value, onChange, options, list, required, empty, autoFocus, disabled }: {
  label: string; name: string; value: string; onChange: (value: string) => void;
  options: { value: string; label: string }[]; list: { error: string; busy: boolean; reload: () => Promise<void> };
  required?: boolean; empty: string; autoFocus?: boolean; disabled?: boolean;
}) {
  const id = `hse-${name}`;
  // A saved choice stays visible even after it leaves the list.
  const shown = value && !options.some(option => option.value === value) ? [{ value, label: value }, ...options] : options;
  return <div className="grid content-start gap-1.5 text-sm">
    <label className="font-semibold" htmlFor={id}>{label}{required && " *"}</label>
    <div className="flex gap-2">
      <select id={id} name={name} className={selectClass} value={value} required={required} autoFocus={autoFocus}
        disabled={disabled} onChange={event => onChange(event.target.value)}>
        <option value="">{list.busy && !options.length ? "Loading…" : "Select"}</option>
        {shown.map(option => <option key={option.value} value={option.value}>{option.label}</option>)}
      </select>
      <Button type="button" size="icon" variant="outline" aria-label={`Refresh ${label}`} disabled={list.busy}
        onClick={() => void list.reload()}><RefreshCw className={list.busy ? "animate-spin" : ""} /></Button>
    </div>
    {list.error ? <p role="alert" className="text-xs text-destructive">{list.error}{" "}
      <button type="button" className="font-semibold underline" onClick={() => void list.reload()}>Try again</button></p>
      : !list.busy && !options.length && <p className="text-xs text-muted-foreground">{empty}</p>}
  </div>;
}

/** Draw with a finger or mouse, or print the typed name. */
export function SignaturePad({ name, saved, onChange }: { name: string; saved: boolean; onChange: (file?: File) => void }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const drawing = useRef(false);
  const [editing, setEditing] = useState(!saved);
  const point = (event: PointerEvent<HTMLCanvasElement>) => {
    const box = event.currentTarget.getBoundingClientRect();
    return [(event.clientX - box.left) * event.currentTarget.width / box.width,
      (event.clientY - box.top) * event.currentTarget.height / box.height] as const;
  };
  const brush = () => {
    const context = canvas.current!.getContext("2d")!;
    context.strokeStyle = context.fillStyle = "#10213A";
    context.lineWidth = 3;
    context.lineCap = context.lineJoin = "round";
    return context;
  };
  const clear = () => {
    const context = canvas.current?.getContext("2d");
    context?.clearRect(0, 0, 600, 180);
    onChange(undefined);
  };
  const store = () => canvas.current!.toBlob(blob => {
    if (blob) onChange(new File([blob], "signature.png", { type: "image/png" }));
  }, "image/png");
  if (!editing) return <div className="flex items-center justify-between rounded-lg border p-3 text-sm">
    <span>Signature saved</span>
    <Button type="button" size="sm" variant="outline" onClick={() => setEditing(true)}><PenLine /> Sign again</Button>
  </div>;
  return <div className="space-y-2">
    <canvas ref={canvas} width={600} height={180} role="img" aria-label="Signature pad"
      className="h-36 w-full touch-none rounded-lg border bg-white"
      onPointerDown={event => {
        event.currentTarget.setPointerCapture(event.pointerId);
        drawing.current = true;
        const context = brush(); context.beginPath(); context.moveTo(...point(event));
      }}
      onPointerMove={event => {
        if (!drawing.current) return;
        const context = brush(); context.lineTo(...point(event)); context.stroke();
      }}
      onPointerUp={() => { if (drawing.current) { drawing.current = false; store(); } }}
      onPointerCancel={() => { drawing.current = false; }} />
    <div className="flex gap-2">
      <Button type="button" size="sm" variant="outline" disabled={!name.trim()} onClick={() => {
        clear();
        const context = brush();
        context.font = "italic 48px Georgia, serif";
        context.fillText(name.trim(), 24, 105, 550);
        store();
      }}>Print</Button>
      <Button type="button" size="sm" variant="outline" aria-label="Clear and sign again" onClick={clear}><PenLine /> Clear</Button>
    </div>
  </div>;
}

/** Shows a protected permit image without exposing a public link. */
export function PermitImageView({ permitId, image }: { permitId: string; image: { id: string; name: string; purpose: string } }) {
  const [url, setUrl] = useState("");
  const [error, setError] = useState("");
  useEffect(() => {
    let current = true;
    let created = "";
    api.getHsePrivateFile(`permits/${permitId}/images/${image.id}`).then(blob => {
      if (current) setUrl(created = URL.createObjectURL(blob));
    }).catch(failure => { if (current) setError(text(failure)); });
    return () => { current = false; if (created) URL.revokeObjectURL(created); };
  }, [permitId, image.id]);
  const label = image.purpose === "signature" ? "Requester signature" : image.name;
  return <figure className="space-y-1 rounded-lg border bg-white p-2 text-xs text-slate-700">
    {url ? <img src={url} alt={label} className="mx-auto h-32 object-contain" />
      : <p className="grid h-32 place-items-center">{error || "Loading…"}</p>}
    <figcaption className="truncate">{label}</figcaption>
  </figure>;
}
