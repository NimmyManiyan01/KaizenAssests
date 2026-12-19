import { displayMaterialCode } from "@/lib/material-code-display";
import { useId, useState, type ReactNode } from "react";
import type {
  AssemblyFinishedGoodsSection,
  AssemblyFinishedGoodsTraceability,
  AssemblyFinishedGoodsTraceabilityMaterial,
} from "@/lib/api-client";
import { formatIstDateTime } from "@/lib/ist-date-time";
import { hasOriginalMaterialQr } from "@/lib/original-material-qr";
import { PackageQrActions } from "./package-qr-actions";
import { Button } from "@/components/ui/button";
import { FgQrInput } from "./fg-qr-input";

type MatchedQr =
  | { type: "finished" }
  | { type: "child"; materials: AssemblyFinishedGoodsTraceabilityMaterial[] }
  | { type: "section"; section: AssemblyFinishedGoodsSection };

function GenealogyFields({ fields }: { fields: [string, ReactNode][] }) {
  return (
    <dl className="grid grid-cols-2 gap-3 text-xs sm:grid-cols-3">
      {fields.map(([label, value]) => (
        <div key={label} className="min-w-0">
          <dt className="text-muted-foreground">{label}</dt>
          <dd className="break-words font-medium">{value || "Unavailable"}</dd>
        </div>
      ))}
    </dl>
  );
}

export function FinishedGoodsMainQrs({ data }: { data: AssemblyFinishedGoodsTraceability }) {
  const fg = data.finished_goods;
  const inputId = useId();
  const [scan, setScan] = useState("");
  const [match, setMatch] = useState<MatchedQr | null>(null);
  const [missing, setMissing] = useState(false);

  const lookup = () => {
    const matches = (payload: string | null | undefined) => !!payload && (payload === scan || payload === scan.trim());
    const children = data.consumed_materials.filter((item) => hasOriginalMaterialQr(item) && matches(item.original_qr_payload));
    const section = fg.sections?.find((item) => matches(item.qr_identity));
    const result: MatchedQr | null = children.length ? { type: "child", materials: children }
      : section ? { type: "section", section }
      : matches(fg.qr_identity) ? { type: "finished" } : null;
    setMatch(result);
    setMissing(!result);
  };
  return (
    <section className="space-y-3" aria-label="Finished Goods QR and genealogy">
      <div className="max-w-sm">
        <PackageQrActions inline title="Main Finished Goods QR"
          reference={fg.main_fg_id || fg.fg_batch_number || undefined} packageNumber={fg.qr_identity} />
      </div>
      <div className="space-y-3 rounded-xl border bg-muted/20 p-4">
        <div className="grid items-end gap-2 sm:grid-cols-[minmax(0,1fr)_auto]">
          <FgQrInput value={scan} inputId={inputId} label="Look up QR genealogy" onChange={(value) => {
            setScan(value);
            setMatch(null);
            setMissing(false);
          }} />
          <Button type="button" className="h-11" onClick={lookup} disabled={!scan.trim()}>Show genealogy</Button>
        </div>
        {missing && <p role="alert" className="text-sm text-destructive">This QR is not linked to the selected finished good.</p>}
        {match?.type === "child" && match.materials.map((material) => (
          <div key={`${material.original_qr_identity}-${material.grn_batch_id ?? material.component_putaway_id}`} className="space-y-2">
            <h4 className="text-sm font-semibold">{displayMaterialCode(material.material_name)} · {material.original_qr_identity}</h4>
            <MaterialGenealogy material={material} data={data} />
          </div>
        ))}
        {match?.type === "section" && <SectionGenealogy section={match.section} data={data} />}
        {match?.type === "finished" && <SubMaterialGenealogy data={data} />}
      </div>
    </section>
  );
}

export function MaterialGenealogy({
  material,
  data,
}: {
  material: AssemblyFinishedGoodsTraceabilityMaterial;
  data: AssemblyFinishedGoodsTraceability;
}) {
  const source = material.genealogy;
  const events = data.consumption_events.filter((event) => material.consumption_event_ids.includes(event.consumption_event_id));
  return (
    <div className="space-y-3">
      <GenealogyFields fields={[
        ["Parent Material", displayMaterialCode(source?.source_package_code)],
        ["Supplier", material.supplier.supplier_name],
        ["ASN", source?.asn_number],
        ["GRN", material.grn_reference.grn_number],
        ["Putaway Location", source?.putaway_location],
        ["Putaway Confirmed", source?.putaway_at && formatIstDateTime(source.putaway_at)],
        ["Assembly Order", data.assembly.assembly_order_number],
        ["Assembly Unit", data.assembly.assembly_unit_code],
        ["Finished Good", data.finished_goods.main_fg_id || data.finished_goods.fg_batch_number],
        ["FG Dispatch Status", data.finished_goods.dispatch_status?.replaceAll("_", " ")],
      ]} />
      {events.length > 0 && (
        <ul className="space-y-1 text-xs text-muted-foreground" aria-label="Verified consumption events">
          {events.map((event) => (
            <li key={event.consumption_event_id}>
              {event.quantity_consumed} {event.uom} consumed · {formatIstDateTime(event.consumed_at)} · {event.recorded_by}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

export function SubMaterialGenealogy({ data }: { data: AssemblyFinishedGoodsTraceability }) {
  const materials = data.consumed_materials;
  if (!materials.length) {
    return <p className="text-sm text-muted-foreground">No verified sub-material genealogy is available.</p>;
  }
  return (
    <div className="space-y-2">
      {materials.map((material) => (
        <SubMaterialEntry key={`${material.original_qr_identity}-${material.grn_batch_id ?? material.component_putaway_id}`}
          material={material} data={data} />
      ))}
    </div>
  );
}

function SubMaterialEntry({ material, data }: {
  material: AssemblyFinishedGoodsTraceabilityMaterial;
  data: AssemblyFinishedGoodsTraceability;
}) {
  const [open, setOpen] = useState(false);
  return (
    <details onToggle={(event) => setOpen(event.currentTarget.open)} className="rounded-lg border bg-background p-3">
      <summary className="cursor-pointer text-sm font-semibold">
        {displayMaterialCode(material.material_name)} <span className="break-all font-mono text-xs text-muted-foreground">{material.original_qr_identity}</span>
      </summary>
      {open && (
        <div className="mt-3 space-y-3">
          <MaterialGenealogy material={material} data={data} />
          <PackageQrActions packageNumber={hasOriginalMaterialQr(material) ? material.original_qr_payload : null}
            reference={material.material_code} title="Original Sub-material QR" buttonLabel="View Child QR" />
        </div>
      )}
    </details>
  );
}

export function SectionGenealogy({ section, data }: {
  section: AssemblyFinishedGoodsSection;
  data: AssemblyFinishedGoodsTraceability;
}) {
  return (
    <div className="space-y-4">
      <GenealogyFields fields={[
        ["Finished Good", data.finished_goods.main_fg_id || data.finished_goods.fg_batch_number],
        ["Assembly Order", data.assembly.assembly_order_number],
        ["Transport Section", section.sub_id],
        ["Section Status", section.status.replaceAll("_", " ")],
        ["Pickup Request", section.dispatch?.request_number],
        ["Vehicle", section.dispatch?.vehicle_number],
        ["Gate Pass", section.dispatch?.gate_pass_number],
        ["Loaded", section.loaded_at && formatIstDateTime(section.loaded_at)],
        ["Dispatched", section.dispatched_at && formatIstDateTime(section.dispatched_at)],
        ["Gate Exit", section.dispatch?.exited_at && formatIstDateTime(section.dispatch.exited_at)],
      ]} />
      <p className="text-xs text-muted-foreground">Sub-materials are recorded against the assembly order for this finished good.</p>
      <SubMaterialGenealogy data={data} />
    </div>
  );
}
