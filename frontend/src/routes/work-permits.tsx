import { createFileRoute } from "@tanstack/react-router";
import { HseWorkspace } from "@/components/hse/hse-workspace";
import { requireRouteAccess } from "@/lib/auth-utils";

/** Site Engineers raise permits, the Site Manager runs them, and Head Admin and Supplier Admins follow them. */
export const Route = createFileRoute("/work-permits")({
  validateSearch: (search: Record<string, unknown>): { reference?: string } =>
    typeof search.reference === "string" ? { reference: search.reference.slice(0, 180) } : {},
  beforeLoad: () => requireRouteAccess("/work-permits"),
  component: WorkPermitsPage,
});

function WorkPermitsPage() {
  const { reference } = Route.useSearch();
  return <HseWorkspace key={reference || "permits"} permitsPage reference={reference} />;
}
