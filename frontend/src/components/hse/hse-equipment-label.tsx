import { useMemo } from "react";
import { BadgeCheck, CalendarClock, CircleHelp, CircleX, Download, Printer, TimerOff, type LucideIcon } from "lucide-react";
import { Button } from "@/components/ui/button";
import { downloadEquipmentLabel, printLabels, renderEquipmentLabel, type EquipmentLabel } from "@/lib/hse-equipment-labels";
import { tpiHeadline, type HseTpi } from "@/lib/hse";
import { formatIstDate } from "@/lib/ist-date-time";

const red = "border-red-700 bg-red-700 text-white";
const amber = "border-amber-400 bg-amber-300 text-amber-950";
const grey = "border-slate-500 bg-slate-600 text-white";
const tpiStyles: Record<HseTpi["status"], { icon: LucideIcon; style: string }> = {
  Valid: { icon: BadgeCheck, style: "border-green-700 bg-green-700 text-white" },
  "Expiring Soon": { icon: CalendarClock, style: amber },
  Expired: { icon: TimerOff, style: red },
  Failed: { icon: CircleX, style: red },
  "Inspection Pending": { icon: CircleHelp, style: grey },
  "Not inspected": { icon: CircleHelp, style: grey },
};

/** Live third-party inspection status, shown first when a label is scanned. */
export function EquipmentTpi({ tpi }: { tpi: HseTpi }) {
  const { icon: Icon, style } = tpiStyles[tpi.status];
  const expiry = tpi.expiry_date && `${tpi.status === "Expired" ? "expired" : "valid until"} ${formatIstDate(tpi.expiry_date)}`;
  // Not a <section>: the shared theme gives bordered sections a white background, which would hide the status colour.
  return <div role="region" aria-label="Inspection status" className={`flex items-center gap-4 rounded-xl border p-4 ${style}`}>
    <Icon aria-hidden="true" className="size-10 shrink-0" />
    <div className="min-w-0"><p className="text-sm font-semibold">Third-party inspection</p>
      <p className="text-2xl font-bold">{tpiHeadline(tpi)}</p>
      <p className="break-words text-sm">{tpi.title ? [tpi.title, expiry].filter(Boolean).join(" · ") : "No completed inspection is recorded."}</p></div>
  </div>;
}

export function EquipmentQrLabel({ record }: { record: EquipmentLabel }) {
  const image = useMemo(() => renderEquipmentLabel(record), [record]);
  return <section className="space-y-3 rounded-xl border bg-card p-4">
    <h3 className="font-semibold">Equipment QR label</h3>
    <img src={image} alt={`QR label ${record.number}`} className="w-full max-w-md rounded-lg border bg-white" />
    <div className="flex flex-wrap gap-2">
      <Button type="button" size="sm" variant="outline" onClick={() => downloadEquipmentLabel(record)}><Download className="size-4" /> Download PNG</Button>
      <Button type="button" size="sm" onClick={() => printLabels([record])}><Printer className="size-4" /> Print label</Button>
    </div>
  </section>;
}
