import { useEffect, useId, useState, type ReactNode } from "react";
import QRCode from "qrcode";
import { api, type AssemblyFinishedGoodsSection } from "@/lib/api-client";
import { Button } from "@/components/ui/button";
import { FgQrInput } from "./fg-qr-input";
import { formatIstDate } from "@/lib/ist-date-time";
import { toast } from "sonner";
import {
  CheckCircle2,
  ChevronDown,
  Download,
  Printer,
  QrCode,
  RefreshCw,
  ShieldCheck,
  Truck,
  X,
} from "lucide-react";

const EMPTY_SECTIONS: AssemblyFinishedGoodsSection[] = [];

export function FgSections({
  sections = EMPTY_SECTIONS,
  showVerification = true,
  renderGenealogy,
}: {
  sections?: AssemblyFinishedGoodsSection[];
  showVerification?: boolean;
  renderGenealogy?: (section: AssemblyFinishedGoodsSection) => ReactNode;
}) {
  const [images, setImages] = useState<Record<string, string>>({});
  const [scan, setScan] = useState("");
  const [genealogySectionId, setGenealogySectionId] = useState<string | null>(null);
  const scanInputId = useId();
  const genealogyId = useId();
  useEffect(() => {
    let active = true;
    Promise.all(sections.map(async (s) => [s.sub_id, await QRCode.toDataURL(s.qr_identity)])).then(
      (rows) => {
        if (active) setImages(Object.fromEntries(rows));
      },
    );
    return () => {
      active = false;
    };
  }, [sections]);
  if (!sections.length) return null;
  const totalCount = sections.length;
  const genealogySection = sections.find((section) => section.sub_id === genealogySectionId);
  const dispatchedCount = sections.filter((section) => section.status === "DISPATCHED").length;
  const sectionStatus =
    totalCount > 0 && dispatchedCount === totalCount
      ? "FULLY DISPATCHED"
      : dispatchedCount
        ? "PARTIALLY DISPATCHED"
        : "READY";
  return (
    <section className="overflow-hidden rounded-2xl border border-border/70 bg-card">
      <div className="flex flex-col gap-3 border-b bg-muted/20 px-5 py-4 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h3 className="flex items-center gap-2 font-semibold">
            <QrCode className="size-4 text-primary" />
            FG transport sections
          </h3>
          <p className="mt-1 text-xs text-muted-foreground">
            Verify and manage the unique QR label for each transport section.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <span className="inline-flex rounded-full border border-emerald-200 bg-emerald-50 px-2.5 py-1 text-[11px] font-semibold text-emerald-700">
            {sectionStatus}
          </span>
          <span className="text-xs font-medium tabular-nums text-muted-foreground">
            {dispatchedCount}/{totalCount} dispatched
          </span>
        </div>
      </div>

      <div className="space-y-5 p-5">
        {showVerification && <div className="rounded-xl border border-border/70 bg-muted/10 p-4">
          <div className="mb-3 flex items-center gap-2 text-sm font-semibold">
            <ShieldCheck className="size-4 text-primary" />
            Verify section QR
          </div>
          <div className="grid items-end gap-3 lg:grid-cols-[minmax(0,1fr)_110px]">
            <FgQrInput
              value={scan}
              onChange={setScan}
              label="Verify section QR"
              inputId={scanInputId}
            />
            <Button
              className="h-11 rounded-xl"
              disabled={!scan.trim()}
              onClick={() => {
                const section = sections.find((entry) => entry.qr_identity === scan.trim());
                if (!section) {
                  toast.error("QR does not belong to this FG");
                  return;
                }
                setGenealogySectionId(section.sub_id);
                toast.success("Section identity verified");
              }}
            >
              Verify
            </Button>
          </div>
        </div>}

        {renderGenealogy && genealogySection && (
          <div id={genealogyId} className="space-y-4 rounded-xl border bg-muted/20 p-4" aria-live="polite">
            <h4 className="font-semibold">{genealogySection.sub_id} genealogy</h4>
            {renderGenealogy(genealogySection)}
          </div>
        )}

        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
          {sections.map((s) => (
            <div
              key={s.sub_id}
              className="flex min-w-0 flex-col rounded-xl border border-border/70 bg-background p-4 shadow-sm transition-shadow hover:shadow-md"
            >
              <div className="flex items-start justify-between gap-2">
                <p className="truncate font-mono text-sm font-semibold text-foreground">
                  {s.sub_id}
                </p>
                <span className="shrink-0 rounded-full border border-emerald-200 bg-emerald-50 px-2 py-0.5 text-[10px] font-semibold text-emerald-700">
                  {s.status}
                </span>
              </div>
              <div className="my-4 flex flex-1 items-center justify-center rounded-xl border bg-white p-3">
                {images[s.sub_id] ? (
                  <img
                    className="aspect-square w-full max-w-52 object-contain"
                    src={images[s.sub_id]}
                    alt={`QR ${s.sub_id}`}
                  />
                ) : (
                  <div className="aspect-square w-full max-w-52 animate-pulse rounded-lg bg-muted" />
                )}
              </div>
              <div className="grid grid-cols-2 gap-2">
                <a
                  className="inline-flex h-9 items-center justify-center gap-1.5 rounded-xl border border-input bg-background px-3 text-xs font-medium hover:bg-muted"
                  href={images[s.sub_id]}
                  download={`${s.sub_id}.png`}
                >
                  <Download className="size-3.5" /> Download
                </a>
                <Button
                  size="sm"
                  variant="outline"
                  className="h-9 rounded-xl gap-1.5 text-xs"
                  onClick={() => {
                    const w = window.open("", "_blank");
                    if (w) {
                      const img = w.document.createElement("img");
                      img.src = images[s.sub_id] || "";
                      const title = w.document.createElement("p");
                      title.textContent = s.sub_id;
                      w.document.body.append(title, img);
                      img.onload = () => w.print();
                    }
                  }}
                >
                  <Printer className="size-3.5" /> Print
                </Button>
              </div>
              {renderGenealogy && (
                <Button size="sm" variant="outline" className="mt-2"
                  aria-controls={genealogyId} aria-expanded={genealogySectionId === s.sub_id}
                  onClick={() => {
                    const next = genealogySectionId === s.sub_id ? null : s.sub_id;
                    setGenealogySectionId(next);
                    if (next) window.requestAnimationFrame(() => document.getElementById(genealogyId)?.scrollIntoView({ block: "nearest" }));
                  }}>
                  {genealogySectionId === s.sub_id ? "Hide genealogy" : "View genealogy"}
                </Button>
              )}
            </div>
          ))}
        </div>
      </div>
    </section>
  );
}

const truckFinishedGoodStatus = (visit: any): string => {
  const sections = Array.isArray(visit.sections) ? visit.sections : [];
  const itemName = String(visit.product_name || visit.product_code || "FG unit").trim();
  const allDispatched = sections.length > 0 && sections.every((section: any) => section.status === "DISPATCHED");
  const loadedCount = sections.filter((section: any) => ["LOADED", "DISPATCHED"].includes(section.status)).length;
  if (allDispatched) return `${itemName} dispatched`;
  if (visit.status === "READY_FOR_GATE_EXIT" || (sections.length > 0 && loadedCount === sections.length)) return `${itemName} loaded`;
  if (loadedCount > 0) return `${itemName} loading in progress`;
  return `1 ${itemName} assigned to truck`;
};

export function FgLoading({ onVerifyFgQr, onViewGenealogy, readOnly = false }: {
  onVerifyFgQr?: (visit: any) => void;
  onViewGenealogy?: (visit: any) => void;
  readOnly?: boolean;
}) {
  const [visits, setVisits] = useState<any[]>([]);
  const [loadingQrImages, setLoadingQrImages] = useState<Record<string, string>>({});
  const [error, setError] = useState("");
  const [loadingVehicles, setLoadingVehicles] = useState(true);
  const [currentScan, setCurrentScan] = useState<Record<string, string>>({});
  const [scans, setScans] = useState<Record<string, string>>({});
  const [selected, setSelected] = useState<Record<string, string[]>>({});
  const [expandedVisits, setExpandedVisits] = useState<Record<string, boolean>>({});
  const [busy, setBusy] = useState(false);
  const load = () => {
    setLoadingVehicles(true);
    return api.getFgLoading()
      .then((rows) => {
        setVisits(rows);
        setError("");
      })
      .catch((e) => setError(e.message))
      .finally(() => setLoadingVehicles(false));
  };
  useEffect(() => {
    void load();
  }, []);
  useEffect(() => {
    let active = true;
    const sections = visits.flatMap((visit) => visit.sections || []);
    Promise.all(
      sections.map(async (section: any) => [
        section.sub_id,
        await QRCode.toDataURL(section.qr_identity, { width: 320, margin: 2 }),
      ]),
    ).then((rows) => {
      if (active) setLoadingQrImages(Object.fromEntries(rows));
    });
    return () => {
      active = false;
    };
  }, [visits]);
  return (
    <section className="overflow-hidden rounded-2xl border border-border/70 bg-card shadow-sm">
      <div className="flex flex-col gap-3 border-b border-border/60 px-5 py-4 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h2 className="flex items-center gap-2 text-lg font-semibold">
            <Truck className="size-5 text-primary" />
            FG loading
          </h2>
          <p className="mt-1 text-sm text-muted-foreground">
            {readOnly ? "Monitor finished-goods pickup vehicles and transport sections." :
              "Select, verify, and load finished-goods transport sections."}
          </p>
        </div>
        <Button
          data-refresh-control="true"
          size="icon"
          variant="outline"
          className="rounded-xl"
          aria-label="Refresh vehicles"
          title="Refresh vehicles"
          disabled={loadingVehicles}
          onClick={() => void load()}
        >
          <RefreshCw className={loadingVehicles ? "size-4 animate-spin" : "size-4"} />
        </Button>
      </div>
      <div className="space-y-5 p-5">
        {error && (
          <p
            role="alert"
            className="rounded-xl border border-destructive/30 bg-destructive/5 p-3 text-sm text-destructive"
          >
            {error}
          </p>
        )}
        {!error && loadingVehicles && !visits.length && <p role="status" className="text-sm text-muted-foreground">Loading pickup vehicles…</p>}
        {!error && !loadingVehicles && !visits.length && (
          <div className="flex min-h-20 items-center justify-center gap-3 rounded-xl border border-dashed bg-muted/20 px-4 text-sm text-muted-foreground">
            <Truck className="size-5 opacity-60" />
            No assigned or arrived FG pickup vehicles.
          </div>
        )}
        {visits.filter((vehicle) => vehicle.status === "AWAITING_GATE_ENTRY").map((vehicle) => (
          <article key={`${vehicle.request_number}-${vehicle.vehicle_number}`}
            className="rounded-xl border bg-background p-4">
            <div className="flex flex-wrap items-start justify-between gap-2">
              <div className="min-w-0">
                <p className="font-semibold">{vehicle.vehicle_number}</p>
                <p className="mt-1 text-xs text-muted-foreground">
                  {vehicle.request_number} · {vehicle.product_name}
                  {vehicle.expected_pickup_date && ` · Pickup ${formatIstDate(vehicle.expected_pickup_date)}`}
                </p>
              </div>
              <span className="rounded-full border border-amber-200 bg-amber-50 px-3 py-1 text-xs font-semibold text-amber-900">
                Awaiting Gate Entry
              </span>
            </div>
            <p className="mt-2 text-sm text-muted-foreground">Loading opens after Gate Security checks in the vehicle.</p>
          </article>
        ))}
        {visits.filter((vehicle) => vehicle.gate_pass_number).map((v) => (
          <div
            key={v.gate_pass_number}
            className="overflow-hidden rounded-2xl border border-border/70 bg-background shadow-sm"
          >
            <button
              type="button"
              className="flex w-full items-center justify-between gap-4 bg-muted/20 px-5 py-4 text-left transition-colors hover:bg-muted/35 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary focus-visible:ring-inset"
              aria-expanded={Boolean(expandedVisits[v.gate_pass_number])}
              aria-controls={`fg-loading-${v.gate_pass_number}`}
              onClick={() =>
                setExpandedVisits((previous) => ({
                  ...previous,
                  [v.gate_pass_number]: !previous[v.gate_pass_number],
                }))
              }
            >
              <span className="min-w-0">
                <span className="block truncate font-semibold text-foreground">
                  {v.vehicle_number} · Gate Pass {v.gate_pass_number}
                </span>
                <span className="mt-1 block truncate text-xs text-muted-foreground">
                  FG {v.main_fg_id || v.fg_id} · {v.status} · {truckFinishedGoodStatus(v)}
                </span>
              </span>
              <span className="flex shrink-0 items-center gap-3">
                <span className="hidden rounded-full border border-emerald-200 bg-emerald-50 px-3 py-1 text-xs font-semibold text-emerald-700 sm:inline-flex">
                  {truckFinishedGoodStatus(v)}
                </span>
                <ChevronDown
                  className={`size-5 text-muted-foreground transition-transform ${
                    expandedVisits[v.gate_pass_number] ? "rotate-180" : ""
                  }`}
                  aria-hidden="true"
                />
              </span>
            </button>
            {expandedVisits[v.gate_pass_number] && (
            <div id={`fg-loading-${v.gate_pass_number}`} className="space-y-6 border-t border-border/60 p-5">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <p className="inline-flex rounded-full border border-emerald-200 bg-emerald-50 px-3 py-1 text-xs font-semibold text-emerald-700">
                {truckFinishedGoodStatus(v)}
              </p>
              {v.fg_id && onViewGenealogy && (
                <Button size="sm" variant="outline" onClick={() => onViewGenealogy(v)}>View FG QRs and genealogy</Button>
              )}
              {!readOnly && v.status === "INSIDE_FACILITY" && onVerifyFgQr && (
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  className="rounded-xl gap-2"
                  onClick={() => onVerifyFgQr(v)}
                >
                  <QrCode className="size-4" /> Verify Finished Goods QR
                </Button>
              )}
            </div>
            {v.status === "READY_FOR_GATE_EXIT" && (
              <div className="flex items-start gap-3 rounded-2xl border border-emerald-200 bg-emerald-50 p-4 text-emerald-950">
                <CheckCircle2 className="mt-0.5 size-5 shrink-0 text-emerald-600" />
                <div>
                  <p className="text-sm font-semibold">Loading confirmed</p>
                  <p className="mt-1 text-xs text-emerald-800">
                    This vehicle is ready for Gate Security to verify the loaded section QR codes
                    and complete Gate Exit.
                  </p>
                </div>
              </div>
            )}
            <div>
              <div className="mb-3 flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
                <div>
                  <h3 className="text-sm font-semibold">
                    {!readOnly && v.status === "INSIDE_FACILITY"
                      ? "Select transport sections"
                      : "Transport sections"}
                  </h3>
                  <p className="mt-1 text-xs text-muted-foreground">
                    {!readOnly && v.status === "INSIDE_FACILITY"
                      ? "Choose each section that will be loaded onto this vehicle."
                      : "Review the sections assigned to this finished good."}
                  </p>
                </div>
                {!readOnly && v.status === "INSIDE_FACILITY" && (
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    className="w-fit rounded-xl"
                    disabled={
                      busy || !v.sections.some((section: any) => section.status === "AVAILABLE")
                    }
                    onClick={() =>
                      setSelected((prev) => ({
                        ...prev,
                        [v.gate_pass_number]: v.sections
                          .filter((section: any) => section.status === "AVAILABLE")
                          .map((section: any) => section.sub_id),
                      }))
                    }
                  >
                    Select all available
                  </Button>
                )}
              </div>
              <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
                {v.sections.map((s: any) => (
                  <label
                    key={s.sub_id}
                    className="flex cursor-pointer items-center gap-3 rounded-xl border bg-card p-3 transition-colors hover:bg-muted/30 has-[:checked]:border-primary has-[:checked]:bg-primary/5 has-[:disabled]:cursor-not-allowed has-[:disabled]:opacity-60"
                  >
                    {!readOnly && <input
                      className="size-4 accent-primary"
                      type="checkbox"
                      disabled={s.status !== "AVAILABLE" || busy || v.status !== "INSIDE_FACILITY"}
                      checked={(selected[v.gate_pass_number] || []).includes(s.sub_id)}
                      onChange={(e) =>
                        setSelected((prev) => ({
                          ...prev,
                          [v.gate_pass_number]: e.target.checked
                            ? [...(prev[v.gate_pass_number] || []), s.sub_id]
                            : (prev[v.gate_pass_number] || []).filter((x) => x !== s.sub_id),
                        }))
                      }
                    />}{" "}
                    {s.sub_id} · {s.status}
                  </label>
                ))}
              </div>
              <div className="mt-3 flex flex-wrap gap-2 border-t pt-3">
                {v.sections.map((section: any) => (
                  <a
                    key={`qr-${section.sub_id}`}
                    className="inline-flex h-9 items-center gap-2 rounded-xl border bg-background px-3 text-xs font-medium transition-colors hover:bg-muted"
                    href={loadingQrImages[section.sub_id] || undefined}
                    download={`${section.sub_id}-QR.png`}
                    aria-disabled={!loadingQrImages[section.sub_id]}
                    onClick={(event) => {
                      if (!loadingQrImages[section.sub_id]) event.preventDefault();
                    }}
                  >
                    <Download className="size-3.5" /> {section.sub_id} QR
                  </a>
                ))}
              </div>
            </div>
            {!readOnly && v.status === "INSIDE_FACILITY" && (
              <div className="rounded-2xl border bg-white p-4 dark:bg-card">
                <div className="mb-4 flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
                  <div>
                    <div className="flex items-center gap-2 text-sm font-semibold">
                      <ShieldCheck className="size-4 text-primary" />
                      Verify selected section QR codes
                    </div>
                    <p className="mt-1 text-xs text-muted-foreground">
                      Scan each selected section once. Matching scans are added automatically.
                    </p>
                  </div>
                  <span className="w-fit rounded-full border bg-background px-3 py-1 text-xs font-semibold tabular-nums">
                    {(scans[v.gate_pass_number] || "").split("\n").filter(Boolean).length} /{" "}
                    {(selected[v.gate_pass_number] || []).length} verified
                  </span>
                </div>
                <div className="grid items-end gap-3 lg:grid-cols-[minmax(0,1fr)_auto]">
                  <FgQrInput
                    value={currentScan[v.gate_pass_number] || ""}
                    inputId={`load-${v.gate_pass_number}`}
                    label="Scan selected section QRs (one per line)"
                    onChange={(value) => {
                      setCurrentScan((prev) => ({ ...prev, [v.gate_pass_number]: value }));
                      const normalized = value.trim();
                      const matchedSection = v.sections.find(
                        (section: any) => section.qr_identity === normalized,
                      );
                      if (!matchedSection) return;
                      if (!(selected[v.gate_pass_number] || []).includes(matchedSection.sub_id)) {
                        toast.error(`Select ${matchedSection.sub_id} before scanning its QR`);
                        return;
                      }
                      const existingScans = (scans[v.gate_pass_number] || "").split("\n");
                      if (existingScans.includes(normalized)) {
                        toast.error(`${matchedSection.sub_id} QR is already verified`);
                        return;
                      }
                      setScans((prev) => ({
                        ...prev,
                        [v.gate_pass_number]:
                          (prev[v.gate_pass_number] ? `${prev[v.gate_pass_number]}\n` : "") +
                          normalized,
                      }));
                      setCurrentScan((prev) => ({ ...prev, [v.gate_pass_number]: "" }));
                      toast.success(`${matchedSection.sub_id} QR verified`);
                    }}
                  />
                  <Button
                    variant="outline"
                    className="h-11 rounded-xl px-5"
                    disabled={!currentScan[v.gate_pass_number]?.trim() || busy}
                    onClick={() => {
                      const value = currentScan[v.gate_pass_number]?.trim();
                      if (!value) return;
                      const matchedSection = v.sections.find(
                        (section: any) => section.qr_identity === value,
                      );
                      if (!matchedSection) {
                        toast.error("This QR does not belong to the selected finished good");
                        return;
                      }
                      if (!(selected[v.gate_pass_number] || []).includes(matchedSection.sub_id)) {
                        toast.error(`Select ${matchedSection.sub_id} before verifying its QR`);
                        return;
                      }
                      const existingScans = (scans[v.gate_pass_number] || "").split("\n");
                      if (existingScans.includes(value)) {
                        toast.error(`${matchedSection.sub_id} QR is already verified`);
                        return;
                      }
                      setScans((prev) => ({
                        ...prev,
                        [v.gate_pass_number]:
                          (prev[v.gate_pass_number] ? `${prev[v.gate_pass_number]}\n` : "") + value,
                      }));
                      setCurrentScan((prev) => ({ ...prev, [v.gate_pass_number]: "" }));
                    }}
                  >
                    Add verified scan
                  </Button>
                </div>
                <div className="mt-4">
                  <p className="mb-2 text-xs font-medium text-muted-foreground">
                    Verified sections
                  </p>
                  {(scans[v.gate_pass_number] || "").split("\n").filter(Boolean).length ? (
                    <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
                      {(scans[v.gate_pass_number] || "")
                        .split("\n")
                        .filter(Boolean)
                        .map((identity) => {
                          const section = v.sections.find(
                            (item: any) => item.qr_identity === identity,
                          );
                          return (
                            <div
                              key={identity}
                              className="flex min-w-0 items-center gap-2 rounded-xl border border-emerald-200 bg-emerald-50 p-3 text-emerald-900"
                            >
                              <CheckCircle2 className="size-4 shrink-0 text-emerald-600" />
                              <div className="min-w-0 flex-1">
                                <p className="truncate font-mono text-xs font-semibold">
                                  {section?.sub_id || "Verified section"}
                                </p>
                                <p className="mt-0.5 truncate text-[10px] text-emerald-700">
                                  QR matched
                                </p>
                              </div>
                              <button
                                type="button"
                                className="rounded-md p-1 text-emerald-700 hover:bg-emerald-100"
                                aria-label={`Remove ${section?.sub_id || "verified QR"}`}
                                onClick={() =>
                                  setScans((prev) => ({
                                    ...prev,
                                    [v.gate_pass_number]: (prev[v.gate_pass_number] || "")
                                      .split("\n")
                                      .filter((item) => item && item !== identity)
                                      .join("\n"),
                                  }))
                                }
                              >
                                <X className="size-3.5" />
                              </button>
                            </div>
                          );
                        })}
                    </div>
                  ) : (
                    <div className="flex min-h-20 items-center justify-center rounded-xl border border-dashed bg-background px-4 text-center text-xs text-muted-foreground">
                      No section QR has been verified yet.
                    </div>
                  )}
                </div>
              </div>
            )}
            {v.status === "INSIDE_FACILITY" && (
              <div className="flex flex-col gap-3 border-t pt-4 sm:flex-row sm:items-center sm:justify-between">
                <p className="text-xs text-muted-foreground">
                  Every selected section must have one matching verified QR.
                </p>
                <Button
                  className="h-11 shrink-0 rounded-xl px-6"
                  disabled={
                    busy ||
                    v.status !== "INSIDE_FACILITY" ||
                    !(selected[v.gate_pass_number] || []).length ||
                    (scans[v.gate_pass_number] || "").split("\n").filter(Boolean).length !==
                      (selected[v.gate_pass_number] || []).length
                  }
                  onClick={async () => {
                    const ids = (scans[v.gate_pass_number] || "")
                      .split("\n")
                      .map((x) => x.trim())
                      .filter(Boolean);
                    const chosen = selected[v.gate_pass_number] || [];
                    if (
                      !chosen.length ||
                      ids.length !== chosen.length ||
                      !chosen.every((id) =>
                        ids.includes(v.sections.find((s: any) => s.sub_id === id).qr_identity),
                      )
                    ) {
                      toast.error("Scan each selected section exactly once");
                      return;
                    }
                    setBusy(true);
                    try {
                      await api.confirmFgLoading(v.gate_pass_number, ids);
                      toast.success("Loading confirmed; sent to Gate Exit", {
                        description: `Gate Security can now process gate pass ${v.gate_pass_number}.`,
                      });
                      await load();
                    } catch (e) {
                      toast.error(e instanceof Error ? e.message : "Loading failed");
                    } finally {
                      setBusy(false);
                    }
                  }}
                >
                  {busy ? "Confirming loading…" : "Confirm loading & ready for Gate Exit"}
                </Button>
              </div>
            )}
            </div>
            )}
          </div>
        ))}
      </div>
    </section>
  );
}
