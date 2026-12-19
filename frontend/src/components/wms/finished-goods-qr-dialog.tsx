import { useEffect, useState } from "react";
import { api, type AssemblyFinishedGoodsTraceability } from "@/lib/api-client";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { FgSections } from "./fg-sections";
import { FinishedGoodsMainQrs, SectionGenealogy, SubMaterialGenealogy } from "./finished-goods-genealogy";

export function FinishedGoodsQrDialog({ fgId, onClose }: { fgId: string; onClose: () => void }) {
  const [data, setData] = useState<AssemblyFinishedGoodsTraceability | null>(null);
  const [error, setError] = useState(false);

  useEffect(() => {
    let active = true;
    setData(null);
    setError(false);
    void api.getAssemblyFinishedGoodsTraceability(fgId).then((value) => {
      if (active) setData(value);
    }).catch(() => {
      if (active) setError(true);
    });
    return () => { active = false; };
  }, [fgId]);

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="flex max-h-[90dvh] w-[calc(100vw-2rem)] max-w-5xl flex-col gap-0 overflow-hidden p-0">
        <DialogHeader className="shrink-0 border-b px-5 py-4 pr-12">
          <DialogTitle>Dispatch QR genealogy</DialogTitle>
          <DialogDescription>
            {data ? [data.finished_goods.main_fg_id || data.finished_goods.fg_batch_number, data.assembly.assembly_order_number].filter(Boolean).join(" · ")
              : "Main and section labels for the selected finished good"}
          </DialogDescription>
        </DialogHeader>
        <div className="min-h-0 flex-1 space-y-5 overflow-auto overscroll-contain p-5">
          {error && <p role="alert" className="text-sm text-destructive">The finished good or its genealogy could not be loaded.</p>}
          {!error && !data && <p role="status" className="text-sm text-muted-foreground">Loading saved QR labels and genealogy…</p>}
          {data && (
            <>
              <FinishedGoodsMainQrs data={data} />
              <section className="space-y-3">
                <h3 className="font-semibold">Sub-material genealogy</h3>
                <SubMaterialGenealogy data={data} />
              </section>
              <FgSections sections={data.finished_goods.sections}
                renderGenealogy={(section) => <SectionGenealogy section={section} data={data} />} />
            </>
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
}
