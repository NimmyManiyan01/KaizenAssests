import { createFileRoute, redirect } from "@tanstack/react-router";
import { HseRegister } from "@/components/hse/hse-register";
import { HseAnalytics } from "@/components/hse/hse-analytics";
import { HseDashboard } from "@/components/hse/hse-dashboard";
import { HseAssignedActions } from "@/components/hse/hse-assigned-actions";
import { HseSettings } from "@/components/hse/hse-settings";
import { hseModules, type HseModule, type HseTab } from "@/lib/hse";
import { requireRouteAccess } from "@/lib/auth-utils";

export const Route = createFileRoute("/hse")({
  validateSearch: (search: Record<string, unknown>): {
    tab?: HseTab; reference?: string; status?: string; module?: HseModule | "permits";
    start?: string; end?: string; plant?: string; area?: string; location?: string; attention?: string;
  } => {
    if (search.tab === "settings") return { tab: "settings" };
    if (search.tab === "permits") return typeof search.reference === "string"
      ? { tab: "permits", reference: search.reference.slice(0, 180) } : { tab: "permits" };
    if (search.tab === "reports") {
      const str = (key: string) => typeof search[key] === "string" ? search[key].slice(0, 180) : undefined;
      const module = str("module");
      return { tab: "reports", module: module === "permits" || module && Object.hasOwn(hseModules, module) ? module as HseModule | "permits" : undefined,
               status: str("status"), start: str("start"), end: str("end"), location: str("location"),
               plant: str("plant"), area: str("area"), attention: str("attention") };
    }
    if (search.tab === "assigned" || typeof search.tab === "string" && Object.hasOwn(hseModules, search.tab)) {
      return { tab: search.tab as HseTab, reference: typeof search.reference === "string" ? search.reference.slice(0, 180) : undefined };
    }
    return {};
  },
  beforeLoad: ({ search }) => {
    // Work permits moved to the site: old links open the shared permit page.
    if (search.tab === "permits") throw redirect({ to: "/work-permits", search: search.reference ? { reference: search.reference } : {} });
    requireRouteAccess("/hse", search.tab === "assigned" ? "?tab=assigned" : "");
  },
  component: HsePage,
});

function HsePage() {
  const search = Route.useSearch();
  const { tab, reference } = search;
  if (tab === "assigned") return <HseAssignedActions />;
  if (tab === "settings") return <HseSettings />;
  if (tab === "reports") return <HseAnalytics key={JSON.stringify(search)} initial={search} />;
  if (tab === "permits") return null; // Redirected to /work-permits before loading.
  if (tab) return <HseRegister key={tab + (reference ?? "")} module={tab} reference={reference} />;
  return <HseDashboard />;
}
