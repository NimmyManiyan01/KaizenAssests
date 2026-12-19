import { createFileRoute } from "@tanstack/react-router";
import { PackagePlus } from "lucide-react";
import { AppShell } from "@/components/wms/app-shell";
import { MaterialPackagesPanel } from "@/components/wms/material-packages-panel";

export const Route = createFileRoute("/supplier-materials")({ component: SupplierMaterials });

function SupplierMaterials() {
  return (
    <AppShell
      title={
        <span className="supplier-page-title inline-flex items-center gap-3">
          <span className="supplier-page-title-icon inline-flex size-11 shrink-0 items-center justify-center rounded-xl bg-blue-50 text-primary">
            <PackagePlus className="size-5" aria-hidden="true" />
          </span>
          Material Master
        </span>
      }
      subtitle="Register DG and AE packages and track their receiving stage and warehouse locations."
    >
      <MaterialPackagesPanel />
    </AppShell>
  );
}
