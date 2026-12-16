import { createFileRoute } from "@tanstack/react-router";
import { HseWorkspace } from "@/components/hse/hse-workspace";
import { HseRegister } from "@/components/hse/hse-register";
import { HseAnalytics } from "@/components/hse/hse-analytics";
import { hseModules, type HseTab } from "@/lib/hse";
import { requireRouteAccess } from "@/lib/auth-utils";

export const Route = createFileRoute("/hse")({
  validateSearch: (search: Record<string, unknown>): { tab?: HseTab; reference?: string } => {
    if (search.tab === "permits") return typeof search.reference === "string"
      ? { tab: "permits", reference: search.reference.slice(0, 180) } : { tab: "permits" };
    if (search.tab === "reports" || typeof search.tab === "string" && Object.hasOwn(hseModules, search.tab)) {
      return { tab: search.tab as HseTab };
    }
    return {};
  },
  beforeLoad: () => requireRouteAccess("/hse"),
  component: HsePage,
});

function HsePage() {
  const { tab, reference } = Route.useSearch();
  if (tab === "permits") return <HseWorkspace key={reference || "permits"} permitsPage reference={reference} />;
  if (tab === "reports") return <HseAnalytics key="reports" />;
  if (tab) return <HseRegister key={tab} module={tab} />;
  return <HseAnalytics key="dashboard" dashboard />;
}
