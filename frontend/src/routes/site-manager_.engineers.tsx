import { createFileRoute } from "@tanstack/react-router";
import { SiteManagerManagement } from "@/components/admin/site-manager-management";
import { requireRouteAccess } from "@/lib/auth-utils";

export const Route = createFileRoute("/site-manager_/engineers")({
  beforeLoad: () => requireRouteAccess("/site-manager/engineers"),
  component: () => <SiteManagerManagement kind="engineers" />,
});
