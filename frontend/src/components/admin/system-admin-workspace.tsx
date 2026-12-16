import { formatIstDateTime, parseWareHubDate, shiftIstDay } from "@/lib/ist-date-time";
import { useRouterState } from "@tanstack/react-router";
import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import { AccountActionsMenu } from "@/components/admin/account-actions-menu";
import { SupplierPrimaryDialog, supplierPrimaryActions, type SupplierPrimarySelection } from "@/components/admin/supplier-primary-dialog";
import { Activity, CalendarDays, CheckCircle2, Database, Eye, FileClock, Loader2, MoreHorizontal, RefreshCw, Search, ShieldAlert, ShieldCheck, TriangleAlert, UserRound, Users } from "lucide-react";
import { toast } from "sonner";
import { AppShell, systemAdminPages } from "@/components/wms/app-shell";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import { AdminTablePagination } from "@/components/admin/admin-table-pagination";
import { PasswordInput } from "@/components/admin/password-input";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { api } from "@/lib/api-client";
import { getUserInfo } from "@/lib/auth-utils";
import adminDashboardHero from "@/assets/admin-dashboard-hero.png";

type DirectoryEntry = { id: string; name: string; username: string; email?: string | null; role: string; status: string; organization: string | null; created_by: string | null; created_at: string | null; last_login: string | null; page_permissions?: Record<string, string>; assignments?: Array<{ unit_code: string; unit_name: string; project_code?: string | null; project_name?: string | null }> };
type AccountAction = "view" | "edit" | "activate" | "deactivate" | "revoke-sessions";
const actionLabels: Record<AccountAction, string> = {
  view: "View", edit: "Edit", activate: "Activate", deactivate: "Deactivate", "revoke-sessions": "Revoke Sessions",
};
type AuditEntry = { id: string; actor: string; action: string; outcome: string; target: string | null; timestamp: string; request_id: string | null; details?: Record<string, unknown> | null };
type Workspace = { directory: DirectoryEntry[]; sessions: { id: string; owner: string | null; account_type: string; device: string | null; expires_at: string; last_activity: string }[]; active_session_count: number; audit: AuditEntry[]; health: { database: string; environment: string }; permissions: { provision_head_admin: boolean; revoke_head_admin_sessions: boolean }; configuration: { password_login: boolean; staff_refresh: boolean; google_sso: boolean; microsoft_sso: boolean } };
const pageDescriptions = {
  dashboard: "Review accounts, active sessions and security activity across WareHub.",
  directory: "Find staff and supplier accounts and check their access status.",
  "head-admins": "Provision Head Admin accounts and review onboarding status.",
  audit: "Review sign-ins and security events.",
  sessions: "Review active sessions and revoke sessions within your scope.",
  health: "Check database connectivity and the application environment.",
} satisfies Record<(typeof systemAdminPages)[number]["key"], string>;
const fmt = (value: string | null) => value ? formatIstDateTime(value) : "—";
const titleCase = (value: string) => value.toLowerCase().replaceAll("_", " ").replace(/\b\w/g, (letter) => letter.toUpperCase());
function tone(value: string) {
  const status = value.toUpperCase();
  if (status === "SUCCESS" || status === "ACTIVE") return "bg-emerald-50 text-emerald-700";
  if (["FAILED", "FAILURE", "INACTIVE"].includes(status)) return "bg-red-50 text-red-700";
  return "bg-amber-50 text-amber-700";
}

function roleSummary(role: string) {
  if (role === "SYSTEM_ADMIN") return "Account oversight, Head Admin management and system security.";
  if (role === "HEAD_ADMIN") return "Business administration and delegated staff management.";
  return "Access follows the assigned role and organization.";
}

function DashboardPanel({ data }: { data: Workspace }) {
  const active = data.directory.filter(({ status }) => status.toUpperCase() === "ACTIVE").length;
  const inactive = data.directory.filter(({ status }) => status.toUpperCase() === "INACTIVE").length;
  const pending = data.directory.filter(({ status }) => status.toUpperCase() === "PENDING").length;
  const failedLogins = data.audit.filter(({ action, outcome }) => /login|sign-in/i.test(action) && /failed|failure/i.test(outcome)).length;
  const roleCounts = Object.entries(data.directory.reduce<Record<string, number>>((counts, row) => {
    counts[row.role] = (counts[row.role] ?? 0) + 1;
    return counts;
  }, {})).sort(([, a], [, b]) => b - a);
  const total = Math.max(data.directory.length, 1);
  const recent = data.audit.slice(0, 6);
  const links = [
    ["User Directory", "directory", Users, "Manage accounts and access status."],
    ["Head Admin Management", "head-admins", ShieldCheck, "Provision and govern Head Admin access."],
    ["Security Audit Logs", "audit", FileClock, "Review security events and outcomes."],
    ["Session Management", "sessions", ShieldAlert, "Review and revoke active sessions."],
    ["System Health", "health", Database, "Check platform and database availability."],
  ] as const;
  return <div className="space-y-6">
    <section className="grid gap-4 lg:grid-cols-[1.35fr_1fr]">
      <Card className="border-slate-200 shadow-sm"><CardContent className="p-5">
        <div className="mb-4 flex items-center justify-between"><div><h2 className="font-semibold text-slate-900">Account distribution</h2><p className="mt-1 text-xs text-slate-500">Current system-wide account status.</p></div><Users className="size-5 text-blue-600" /></div>
        <div className="flex flex-wrap items-center gap-6"><div className="relative grid size-36 place-items-center rounded-full" style={{ background: `conic-gradient(#16a34a 0 ${(active / total) * 100}%, #f59e0b ${(active / total) * 100}% ${((active + pending) / total) * 100}%, #ef4444 ${((active + pending) / total) * 100}% 100%)` }}><div className="grid size-24 place-items-center rounded-full bg-white"><span className="text-2xl font-bold text-slate-900">{data.directory.length}</span></div></div><div className="grid gap-2 text-sm"><span><i className="mr-2 inline-block size-2.5 rounded-full bg-emerald-500" />Active <b>{active}</b></span><span><i className="mr-2 inline-block size-2.5 rounded-full bg-amber-500" />Pending <b>{pending}</b></span><span><i className="mr-2 inline-block size-2.5 rounded-full bg-red-500" />Inactive <b>{inactive}</b></span></div></div>
      </CardContent></Card>
      <Card className="border-slate-200 shadow-sm"><CardContent className="p-5"><div className="mb-4 flex items-center justify-between"><div><h2 className="font-semibold text-slate-900">Security overview</h2><p className="mt-1 text-xs text-slate-500">Live security signals from the platform.</p></div><ShieldAlert className="size-5 text-blue-600" /></div><div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-1 xl:grid-cols-2"><div className="rounded-xl bg-blue-50 p-4"><p className="text-xs text-slate-500">Active sessions</p><p className="mt-1 text-2xl font-bold text-slate-900">{data.active_session_count}</p></div><div className="rounded-xl bg-red-50 p-4"><p className="text-xs text-slate-500">Failed logins</p><p className="mt-1 text-2xl font-bold text-slate-900">{failedLogins}</p></div></div></CardContent></Card>
    </section>
    <section className="grid gap-6 lg:grid-cols-2">
      <Card className="border-slate-200 shadow-sm"><CardContent className="p-5"><h2 className="font-semibold text-slate-900">Accounts by role</h2><p className="mt-1 text-xs text-slate-500">Distribution of registered identities.</p><div className="mt-5 space-y-4">{roleCounts.length ? roleCounts.map(([role, count]) => <div key={role}><div className="mb-1 flex justify-between text-xs"><span className="font-medium text-slate-700">{titleCase(role)}</span><b>{count}</b></div><div className="h-2 rounded-full bg-slate-100"><div className="h-2 rounded-full bg-gradient-to-r from-blue-600 to-cyan-400" style={{ width: `${(count / total) * 100}%` }} /></div></div>) : <p className="py-8 text-center text-sm text-slate-500">No account data available.</p>}</div></CardContent></Card>
      <Card className="border-slate-200 shadow-sm"><CardContent className="p-5"><div className="flex items-center justify-between"><div><h2 className="font-semibold text-slate-900">System health</h2><p className="mt-1 text-xs text-slate-500">Technical platform status.</p></div><Badge className={tone(data.health.database === "Reachable" ? "ACTIVE" : "FAILED")}>{data.health.database}</Badge></div><div className="mt-5 grid gap-3 sm:grid-cols-2"><div className="rounded-xl border border-slate-100 p-4"><p className="text-xs text-slate-500">Database</p><p className="mt-1 font-semibold text-slate-800">{data.health.database}</p></div><div className="rounded-xl border border-slate-100 p-4"><p className="text-xs text-slate-500">Environment</p><p className="mt-1 font-semibold text-slate-800">{titleCase(data.health.environment)}</p></div></div></CardContent></Card>
    </section>
    <section className="grid gap-6 lg:grid-cols-[1fr_1.2fr]">
      <Card className="border-slate-200 shadow-sm"><CardContent className="p-5"><h2 className="font-semibold text-slate-900">Administration workspace</h2><div className="mt-4 grid gap-3 sm:grid-cols-2">{links.map(([label, key, Icon, description]) => <a key={key} href={`/admin?tab=${key}`} className="rounded-xl border border-slate-200 p-3 transition hover:-translate-y-0.5 hover:border-blue-300 hover:bg-blue-50/40"><Icon className="size-5 text-blue-700" /><p className="mt-2 text-sm font-semibold text-slate-800">{label}</p><p className="mt-1 text-xs text-slate-500">{description}</p></a>)}</div></CardContent></Card>
      <Card className="border-slate-200 shadow-sm"><CardContent className="p-5"><div className="flex items-center justify-between"><div><h2 className="font-semibold text-slate-900">Recent security activity</h2><p className="mt-1 text-xs text-slate-500">Latest events recorded by the security audit service.</p></div><a href="/admin?tab=audit" className="text-xs font-semibold text-blue-700 hover:underline">View all</a></div><div className="mt-4 divide-y divide-slate-100">{recent.length ? recent.map((event) => <div key={event.id} className="flex items-center justify-between gap-3 py-3"><div className="min-w-0"><p className="truncate text-sm font-medium text-slate-800">{titleCase(event.action)}</p><p className="truncate text-xs text-slate-500">{event.actor} · {fmt(event.timestamp)}</p></div><Badge className={tone(event.outcome)}>{event.outcome}</Badge></div>) : <p className="py-8 text-center text-sm text-slate-500">No recent security activity.</p>}</div></CardContent></Card>
    </section>
  </div>;
}

function HeadAdminPasswordField() {
  const [password, setPassword] = useState("");
  return <PasswordInput label="Password (at least 12 characters)" name="password" value={password}
    onChange={setPassword} required minLength={12} maxLength={128} autoComplete="new-password" />;
}

function PageBanner({ page, refresh, loading }: { page: typeof systemAdminPages[number]; refresh: () => void; loading: boolean }) {
  const Icon = page.icon;
  return (
    <section className="relative mb-6 overflow-hidden rounded-2xl border border-white/70 bg-slate-100 shadow-sm">
      <div aria-hidden="true" className="pointer-events-none absolute inset-0">
        <img src={adminDashboardHero} alt="" className="h-full w-full object-cover object-center brightness-[.82] contrast-[1.18] saturate-[1.08]" />
        <div className="absolute inset-0 bg-gradient-to-r from-white/65 via-white/20 to-transparent" />
      </div>
      <div className={`relative flex flex-col justify-center gap-5 p-5 sm:p-8 lg:flex-row lg:items-center lg:justify-between ${page.key === "dashboard" ? "min-h-[270px] sm:min-h-[300px]" : "min-h-44"}`}>
        <div className="dashboard-title-card max-w-2xl">
          <div className="mb-3 inline-flex items-center gap-2 rounded-full border border-white/50 bg-blue-700/80 px-3 py-1 text-xs font-semibold uppercase tracking-[0.12em] text-white">
            <Icon className="size-4" aria-hidden="true" /> System administration
          </div>
          <h1 className="text-3xl font-bold tracking-tight text-slate-900 sm:text-4xl">{page.label}</h1>
          <p className="mt-2 max-w-xl text-sm leading-6 text-slate-800 sm:text-base">{pageDescriptions[page.key]}</p>
        </div>
        <div className="admin-dashboard-actions flex flex-wrap items-center gap-2">
          <Button variant="outline" className="border-white/60 bg-slate-900/80 text-white hover:bg-slate-900 hover:text-white" onClick={refresh} disabled={loading}>
            <RefreshCw className={loading ? "animate-spin" : undefined} /> Refresh
          </Button>
        </div>
      </div>
    </section>
  );
}

function DirectoryTable({ rows, onAction, onSupplierAction, manage = false }: {
  rows: DirectoryEntry[];
  onAction: (row: DirectoryEntry, action: AccountAction) => void;
  onSupplierAction?: (selection: SupplierPrimarySelection) => void;
  manage?: boolean;
}) {
  const [query, setQuery] = useState("");
  const [status, setStatus] = useState("");
  const [role, setRole] = useState("");
  const [page, setPage] = useState(1);
  const pageSize = 10;
  const statuses = Array.from(new Set(rows.map((row) => row.status))).sort();
  const filtered = rows.filter((row) =>
    (!status || row.status === status) &&
    (!role || row.role === role) &&
    [row.name, row.username, row.role, titleCase(row.role), row.organization].some(
      (value) => value?.toLowerCase().includes(query.trim().toLowerCase()),
    ),
  );
  const currentPage = Math.min(page, Math.max(1, Math.ceil(filtered.length / pageSize)));
  const visible = filtered.slice((currentPage - 1) * pageSize, currentPage * pageSize);

  return (
    <Card className="overflow-hidden rounded-xl border-border bg-white shadow-sm">
      <div className="flex flex-wrap gap-3 border-b p-4">
        <div className="relative min-w-0 grow basis-52">
          <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" />
          <Input aria-label="Search accounts" className="h-10 rounded-lg pl-9" placeholder="Search name, login, role, or organization"
            value={query} onChange={(event) => { setQuery(event.target.value); setPage(1); }} />
        </div>
        <select aria-label="Account status" className="h-10 rounded-lg border border-border bg-white px-3 text-sm"
          value={status} onChange={(event) => { setStatus(event.target.value); setPage(1); }}>
          <option value="">All statuses</option>
          {statuses.map((value) => <option key={value}>{value}</option>)}
        </select>
        {!manage && <select aria-label="Account role" className="h-10 rounded-lg border bg-white px-3 text-sm"
          value={role} onChange={(event) => { setRole(event.target.value); setPage(1); }}>
          <option value="">All roles</option>
          {[...new Set(rows.map((row) => row.role))].sort().map((value) =>
            <option key={value} value={value}>{titleCase(value)}</option>,
          )}
        </select>}
      </div>
      <div className="overflow-x-auto">
        <table className="w-full text-left text-sm">
          <thead className="border-b bg-blue-50 text-xs font-semibold text-slate-700">
            <tr><th scope="col" className="px-3 py-3">Account</th>
              <th scope="col" className="hidden px-3 sm:table-cell">Role</th>
              <th scope="col" className="px-3">Status</th>
              <th scope="col" className="hidden px-3 lg:table-cell">Last sign-in</th>
              <th scope="col" className="px-3 text-right">Actions</th></tr>
          </thead>
          <tbody>
            {visible.map((row) => (
              <tr key={row.id} className="border-b border-slate-100 last:border-0 hover:bg-blue-50/50">
                <td className="break-all px-3 py-3">
                  <div className="flex items-center gap-2">
                    <span className="hidden shrink-0 rounded-md bg-blue-50 p-1.5 text-primary sm:inline-flex"><UserRound className="size-3.5" /></span>
                    <div><div className="font-semibold">{row.name}</div><div className="text-xs text-muted-foreground">{row.username}</div>
                      <div className="text-xs text-muted-foreground sm:hidden">{titleCase(row.role)}</div>
                      {row.assignments?.length ? <div className="mt-1 text-xs text-muted-foreground">{row.assignments.map((assignment) => `${assignment.project_code || "Project"} · ${assignment.unit_code}`).join(", ")}</div> : null}</div>
                  </div>
                </td>
                <td className="hidden px-3 py-3 sm:table-cell"><Badge variant="outline">{titleCase(row.role)}</Badge></td>
                <td className="px-3 py-3"><Badge className={`border-0 text-[10px] ${tone(row.status)}`}>{titleCase(row.status)}</Badge></td>
                <td className="hidden px-3 py-3 text-xs text-muted-foreground lg:table-cell">{fmt(row.last_login)}</td>
                <td className="px-3 py-3 text-right">
                  <AccountActionsMenu username={row.username} status={row.status} actions={{
                    view: () => onAction(row, "view"),
                    ...(onSupplierAction && row.role === "SUPPLIER_ADMIN" && row.organization &&
                      supplierPrimaryActions({ ...row, full_name: row.name, email: row.email ?? "" }, onSupplierAction)),
                    ...(row.role === "HEAD_ADMIN" && {
                      edit: () => onAction(row, "edit"),
                      ...(row.status === "ACTIVE"
                        ? { deactivate: () => onAction(row, "deactivate") }
                        : { activate: () => onAction(row, "activate") }),
                      "revoke-sessions": () => onAction(row, "revoke-sessions"),
                    }),
                  }} />
                </td>
              </tr>
            ))}
            {!visible.length && <tr><td colSpan={5} className="px-4 py-14 text-center text-muted-foreground">
              <Users className="mx-auto mb-2 size-7 opacity-50" />No matching accounts.
            </td></tr>}
          </tbody>
        </table>
      </div>
      <AdminTablePagination page={currentPage} total={filtered.length} pageSize={pageSize} itemLabel="accounts" onPageChange={setPage} />
    </Card>
  );
}

function auditTarget(target: string | null) {
  if (!target) return "—";
  return /[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}/i.test(target) ? "See details" : target;
}

function AuditPanel({ rows, loading }: { rows: AuditEntry[]; loading: boolean }) {
  const [query, setQuery] = useState(""); const [result, setResult] = useState(""); const [action, setAction] = useState(""); const [from, setFrom] = useState(""); const [to, setTo] = useState(""); const [page, setPage] = useState(1); const [selected, setSelected] = useState<AuditEntry | null>(null); const pageSize = 8;
  const actions = useMemo(() => Array.from(new Set(rows.map((row) => row.action))).sort(), [rows]);
  const filtered = useMemo(() => {
    const term = query.trim().toLowerCase();
    const start = from ? parseWareHubDate(from) : null;
    const end = to ? shiftIstDay(to, 1) : null;
    return rows.filter((row) => {
      const text = [row.actor, row.action, titleCase(row.action), row.outcome, row.target].join(" ").toLowerCase();
      const date = parseWareHubDate(row.timestamp);
      return text.includes(term) && (!result || row.outcome === result) && (!action || row.action === action)
        && (!start || date >= start) && (!end || date < end);
    });
  }, [rows, query, result, action, from, to]);
  useEffect(() => setPage(1), [query, result, action, from, to]);
  const currentPage = Math.min(page, Math.max(1, Math.ceil(filtered.length / pageSize)));
  const pageRows = filtered.slice((currentPage - 1) * pageSize, currentPage * pageSize);
  const outcomes = Array.from(new Set(rows.map(({ outcome }) => outcome))).sort();
  const success = rows.filter(({ outcome }) => outcome.toUpperCase() === "SUCCESS").length;
  const failed = rows.filter(({ outcome }) => /^(FAILED|FAILURE)$/i.test(outcome)).length;
  const clear = () => { setQuery(""); setResult(""); setAction(""); setFrom(""); setTo(""); };
  return <div><div className="min-w-0 space-y-4"><div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">{([["Recent events", rows.length, Activity, "bg-blue-50/70 text-blue-700 border-blue-200"], ["Successful actions", success, ShieldCheck, "bg-emerald-50/70 text-emerald-700 border-emerald-200"], ["Failed actions", failed, TriangleAlert, "bg-red-50/70 text-red-700 border-red-200"], ["Unique actors", new Set(rows.map((row) => row.actor)).size, Users, "bg-sky-50/70 text-sky-700 border-sky-200"]] as const).map(([label, value, Icon, color]) => <Card key={String(label)} className={`rounded-xl border shadow-sm ${color}`}><CardContent className="flex min-h-[82px] items-center gap-3 p-4"><span className="rounded-xl bg-white/80 p-2.5 shadow-sm"><Icon className="size-5" /></span><div><p className="text-xs font-medium opacity-80">{label}</p><p className="mt-0.5 text-2xl font-bold leading-none text-slate-900">{value}</p></div></CardContent></Card>)}</div><Card className="overflow-hidden rounded-xl border-slate-200 bg-white shadow-sm"><div className="space-y-3 border-b border-slate-200 p-4"><div className="grid gap-2.5 md:grid-cols-[minmax(0,1fr)_minmax(0,9rem)_minmax(0,9rem)]"><label className="relative"><Search className="absolute left-3 top-1/2 size-4 -translate-y-1/2 text-slate-400" /><input aria-label="Search audit logs" value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Search actor, action, or target..." className="h-10 w-full rounded-lg border border-slate-200 pl-9 pr-3 text-sm outline-none focus:border-blue-400 focus:ring-2 focus:ring-blue-100" /></label><label className="relative"><CalendarDays className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-slate-400" /><input aria-label="Audit start date" type="date" value={from} onChange={(event) => setFrom(event.target.value)} className="h-10 w-full rounded-lg border border-slate-200 pl-9 text-sm" /></label><label className="relative"><CalendarDays className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-slate-400" /><input aria-label="Audit end date" type="date" value={to} onChange={(event) => setTo(event.target.value)} className="h-10 w-full rounded-lg border border-slate-200 pl-9 text-sm" /></label></div><div className="grid gap-2.5 sm:grid-cols-2 md:grid-cols-[repeat(2,minmax(0,1fr))_auto]"><select aria-label="Filter audit action" value={action} onChange={(event) => setAction(event.target.value)} className="h-10 rounded-lg border border-slate-200 bg-white px-3 text-sm"><option value="">All actions</option>{actions.map((item) => <option key={item}>{item}</option>)}</select><select aria-label="Filter audit status" value={result} onChange={(event) => setResult(event.target.value)} className="h-10 rounded-lg border border-slate-200 bg-white px-3 text-sm"><option value="">All statuses</option><option>SUCCESS</option><option>FAILED</option></select><Button variant="outline" className="rounded-lg" onClick={clear}>Clear filters</Button></div></div>{loading ? <div className="flex h-64 items-center justify-center text-blue-700"><Loader2 className="size-6 animate-spin" /></div> : <div className="overflow-x-auto"><table className="w-full  text-left text-sm"><thead className="border-b border-slate-200 bg-blue-50 text-xs font-semibold text-slate-700"><tr>{["Date & time", "Actor", "Action", "Target", "Status", "Details"].map((heading) => <th key={heading} scope="col" className={`px-2 py-3 sm:px-3 ${heading === "Target" ? "hidden lg:table-cell" : ""} ${heading === "Date & time" ? "hidden sm:table-cell" : ""}`}>{heading}</th>)}</tr></thead><tbody>{pageRows.map((row) => <tr key={row.id} className="border-b border-slate-100 last:border-0 hover:bg-blue-50/50"><td className="hidden px-2 py-3 text-xs sm:table-cell sm:px-3">{fmt(row.timestamp)}</td><td className="px-4 py-3"><div className="flex items-center gap-2"><span className="hidden rounded-md bg-blue-50 p-1.5 text-blue-700 lg:inline-flex"><UserRound className="size-3.5" /></span><span className="break-all text-xs font-semibold">{row.actor}</span></div></td><td className="px-2 py-3 text-xs font-medium">{titleCase(row.action)}<span className="mt-1 block text-[11px] text-muted-foreground sm:hidden">{fmt(row.timestamp)}</span></td><td className="hidden max-w-40 truncate px-3 py-3 text-xs text-slate-500 lg:table-cell">{auditTarget(row.target)}</td><td className="px-2 py-3"><Badge className={`border-0 text-[10px] ${tone(row.outcome)}`}>{row.outcome}</Badge></td><td className="px-2 py-3 text-right"><Button size="sm" variant="outline" className="h-8 rounded-md border-blue-200 px-2.5 text-blue-700" aria-label={`View ${titleCase(row.action)} event`} onClick={() => setSelected(row)}><Eye className="size-3.5" /><span className="hidden sm:inline">View</span></Button></td></tr>)}</tbody></table>{!pageRows.length && <div className="py-14 text-center text-sm text-slate-500"><FileClock className="mx-auto mb-2 size-7 text-slate-300" />No recent security events match these filters.</div>}</div>}<AdminTablePagination page={currentPage} total={filtered.length} pageSize={pageSize} itemLabel="events" onPageChange={setPage} /></Card></div>
    <Dialog open={Boolean(selected)} onOpenChange={(open) => { if (!open) setSelected(null); }}>
      {selected && <DialogContent className="sm:max-w-xl">
        <DialogHeader>
          <DialogTitle>Security event details</DialogTitle>
          <DialogDescription>{titleCase(selected.action)} · {fmt(selected.timestamp)}</DialogDescription>
        </DialogHeader>
        <dl className="divide-y rounded-lg border text-sm">
          {[
            ["Actor", selected.actor], ["Status", titleCase(selected.outcome)], ["Target", selected.target || "—"],
            ["Request ID", selected.request_id || "—"],
            ...Object.entries(selected.details ?? {}).map(([key, value]) =>
              [titleCase(key), typeof value === "string" ? value : (JSON.stringify(value) ?? "—")],
            ),
          ].map(([label, value]) => <div key={label} className="grid grid-cols-[minmax(5rem,1fr)_2fr] gap-3 px-3 py-2">
            <dt className="text-muted-foreground">{label}</dt><dd className="min-w-0 break-all">{value}</dd>
          </div>)}
        </dl>
      </DialogContent>}
    </Dialog>
  </div>;
}

function SessionPanel({ workspace, heads, reload }: {
  workspace: Workspace;
  heads: DirectoryEntry[];
  reload: () => Promise<void>;
}) {
  const [query, setQuery] = useState("");
  const [accountType, setAccountType] = useState("");
  const [page, setPage] = useState(1);
  const [selected, setSelected] = useState<Workspace["sessions"][number] | null>(null);
  const [busy, setBusy] = useState(false);
  const currentUsername = getUserInfo()?.username;
  const rows = workspace.sessions.filter((session) =>
    (!accountType || session.account_type === accountType) &&
    [session.owner, session.device].some((value) => (value ?? "").toLowerCase().includes(query.trim().toLowerCase())),
  );
  const currentPage = Math.min(page, Math.max(1, Math.ceil(rows.length / 10)));

  async function revoke() {
    if (!selected || busy) return;
    setBusy(true);
    try {
      await api.revokeSystemAdminSession(selected.id);
      setSelected(null);
      toast.success("Session revoked");
      await reload();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Unable to revoke the session.");
    } finally {
      setBusy(false);
    }
  }

  return <Card className="overflow-hidden border-slate-200 shadow-sm">
    <div className="flex flex-wrap items-center gap-3 border-b p-4">
      <h2 className="basis-full font-semibold">{workspace.active_session_count} active sessions</h2>
      <Input className="min-w-0 grow basis-48" aria-label="Search sessions" placeholder="Search account or device" value={query}
        onChange={(event) => { setQuery(event.target.value); setPage(1); }} />
      <select className="h-9 rounded-lg border bg-white px-3 text-sm" aria-label="Session account type" value={accountType}
        onChange={(event) => { setAccountType(event.target.value); setPage(1); }}>
        <option value="">All account types</option>
        {[...new Set(workspace.sessions.map((session) => session.account_type))].sort().map((type) =>
          <option key={type} value={type}>{titleCase(type)}</option>,
        )}
      </select>
      {workspace.active_session_count > workspace.sessions.length && <p className="basis-full text-xs text-muted-foreground">
        Showing the {workspace.sessions.length} most recently active sessions.
      </p>}
    </div>
    <table className="w-full text-left text-sm">
      <thead className="border-b bg-blue-50 text-xs text-slate-700">
        <tr><th scope="col" className="px-3 py-3">Account</th><th scope="col" className="hidden px-3 md:table-cell">Last active</th>
          <th scope="col" className="hidden px-3 lg:table-cell">Expires</th><th scope="col" className="px-3 text-right">Actions</th></tr>
      </thead>
      <tbody>
        {rows.slice((currentPage - 1) * 10, currentPage * 10).map((session) => {
          const canRevoke = session.account_type === "STAFF" && (session.owner === currentUsername ||
            (workspace.permissions.revoke_head_admin_sessions && heads.some(({ username }) => username === session.owner)));
          return <tr key={session.id} className="border-b last:border-0 hover:bg-blue-50/50">
            <td className="break-all px-3 py-3">
              <span className="font-medium">{session.owner ?? "Unavailable account"}</span>
              <p className="text-xs text-muted-foreground">{titleCase(session.account_type)} · {session.device ?? "Unknown device"}</p>
              <p className="mt-1 text-xs text-muted-foreground md:hidden">Last active {fmt(session.last_activity)}</p>
            </td>
            <td className="hidden px-3 text-xs md:table-cell">{fmt(session.last_activity)}</td>
            <td className="hidden px-3 text-xs lg:table-cell">{fmt(session.expires_at)}</td>
            <td className="px-3 text-right">{canRevoke && <DropdownMenu>
              <DropdownMenuTrigger asChild><Button size="icon" variant="outline" aria-label={`Session actions for ${session.owner}`}><MoreHorizontal /></Button></DropdownMenuTrigger>
              <DropdownMenuContent align="end"><DropdownMenuItem onSelect={() => setSelected(session)}>Revoke session</DropdownMenuItem></DropdownMenuContent>
            </DropdownMenu>}</td>
          </tr>;
        })}
        {!rows.length && <tr><td colSpan={4} className="p-8 text-center text-muted-foreground">No matching sessions.</td></tr>}
      </tbody>
    </table>
    <AdminTablePagination page={currentPage} total={rows.length} onPageChange={setPage} itemLabel="sessions" />
    <Dialog open={Boolean(selected)} onOpenChange={(open) => { if (!open && !busy) setSelected(null); }}>
      <DialogContent>
        <DialogHeader><DialogTitle>Revoke session</DialogTitle>
          <DialogDescription>Sign {selected?.owner} out of this session?</DialogDescription>
        </DialogHeader>
        <DialogFooter>
          <Button variant="outline" onClick={() => setSelected(null)} disabled={busy}>Cancel</Button>
          <Button variant="destructive" onClick={() => void revoke()} disabled={busy}>Revoke session</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  </Card>;
}

export function SystemAdminWorkspace() {
  const [supplierAction, setSupplierAction] = useState<SupplierPrimarySelection | null>(null);
  const [accountAction, setAccountAction] = useState<{ row: DirectoryEntry; action: AccountAction } | null>(null);
  const [savingAction, setSavingAction] = useState(false);
  const search = useRouterState({ select: (state) => state.location.searchStr }); const requestedTab = new URLSearchParams(search).get("tab"); const tab = requestedTab === "roles" ? "directory" : requestedTab === "configuration" ? "health" : requestedTab; const page = systemAdminPages.find(({ key }) => key === tab) ?? systemAdminPages[0]; const [data, setData] = useState<Workspace | null>(null); const [error, setError] = useState(""); const [showProvision, setShowProvision] = useState(false); const [loading, setLoading] = useState(false); const [provisioning, setProvisioning] = useState(false);
  const [checkedAt, setCheckedAt] = useState<string | null>(null);
  const load = useCallback(async () => { setLoading(true); setError(""); try { setData(await api.getSystemAdminWorkspace<Workspace>()); setCheckedAt(new Date().toISOString()); } catch (err) { setData(null); setError(err instanceof Error ? err.message : "Unable to load the workspace."); } finally { setLoading(false); } }, []); useEffect(() => { void load(); }, [load]);
  async function provision(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const values = new FormData(form);
    setProvisioning(true);
    try {
      await api.provisionHeadAdmin({
        full_name: String(values.get("full_name")), username: String(values.get("username")),
        email: String(values.get("email")), password: String(values.get("password")),
      });
      form.reset();
      setShowProvision(false);
      toast.success("Active Head Admin account created");
      await load();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Unable to provision the Head Admin.");
    } finally {
      setProvisioning(false);
    }
  }
  async function saveAccountAction(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!accountAction || accountAction.action === "view" || savingAction) return;
    const { row, action } = accountAction;
    const values = new FormData(event.currentTarget);
    setSavingAction(true);
    try {
      if (action === "edit") {
        await api.updateHeadAdmin(row.id, {
          full_name: String(values.get("full_name")), username: String(values.get("username")),
          email: String(values.get("email")),
        });
      } else {
        await api.changeHeadAdminAccess(row.id, action, action === "activate" ? String(values.get("password")) : undefined);
      }
      setAccountAction(null);
      toast.success({
        edit: "Head Admin details saved",
        activate: "Head Admin activated and ready to sign in",
        deactivate: "Head Admin deactivated and signed out",
        "revoke-sessions": "Head Admin sessions revoked",
      }[action]);
      await load();
    } catch (err) {
      const message = err instanceof Error ? err.message : "Unable to update the Head Admin account.";
      toast.error(message === "Not Found" ? "Head Admin management is unavailable on the connected server." : message);
    } finally {
      setSavingAction(false);
    }
  }
  const heads = data?.directory.filter(({ role }) => role === "HEAD_ADMIN") ?? [];
  return <AppShell title="" subtitle="" actions={null}><PageBanner page={page} refresh={() => void load()} loading={loading} />{error && <p role="alert" className="mb-4 rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">{error}</p>}{!data && !error && <div role="status" className="flex min-h-48 items-center justify-center text-blue-700"><Loader2 className="mr-2 size-5 animate-spin" />Loading system data…</div>}
    {data && page.key === "dashboard" && <div className="admin-dashboard-content space-y-6">
      <section aria-label="System administration metrics" className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        {[
          { label: "Registered accounts", value: data.directory.length, icon: Users, glow: "bg-blue-200", tint: "bg-blue-50 text-blue-700" },
          { label: "Active accounts", value: data.directory.filter(({ status }) => status.toUpperCase() === "ACTIVE").length, icon: CheckCircle2, glow: "bg-emerald-200", tint: "bg-emerald-50 text-emerald-700" },
          { label: "Inactive accounts", value: data.directory.filter(({ status }) => status.toUpperCase() === "INACTIVE").length, icon: ShieldCheck, glow: "bg-violet-200", tint: "bg-violet-50 text-violet-700" },
          { label: "Active sessions", value: data.active_session_count, icon: ShieldAlert, glow: "bg-amber-200", tint: "bg-amber-50 text-amber-700" },
        ].map(({ label, value, icon: Icon, glow, tint }) => (
          <Card key={label} className="relative overflow-hidden border-slate-200 p-4 shadow-sm transition hover:-translate-y-0.5 hover:shadow-md">
            <div aria-hidden="true" className={`absolute right-0 top-0 size-24 -translate-y-8 translate-x-8 rounded-full opacity-50 blur-2xl ${glow}`} />
            <div className="relative flex items-center justify-between gap-3">
              <div><p className="text-sm font-medium text-slate-500">{label}</p><p className="mt-1.5 text-2xl font-bold tracking-tight text-slate-900">{value.toLocaleString()}</p></div>
              <span className={`grid size-9 shrink-0 place-items-center rounded-lg ${tint}`}><Icon className="size-4" /></span>
            </div>
          </Card>
        ))}
      </section>
      <DashboardPanel data={data} />
    </div>}
    {data && page.key === "directory" && <DirectoryTable key="directory" rows={data.directory}
      onAction={(row, action) => setAccountAction({ row, action })} onSupplierAction={setSupplierAction} />}
    {supplierAction && <SupplierPrimaryDialog open selection={supplierAction}
      onOpenChange={(open) => { if (!open) setSupplierAction(null); }} onChanged={load} />}
    {data && page.key === "head-admins" && <div className="space-y-4">
      <Card className="flex flex-wrap items-center justify-between gap-4 border-slate-200 p-5 shadow-sm">
        <div>
          <h2 className="text-lg font-semibold">Head Admin accounts</h2>
          <p className="mt-1 text-sm text-muted-foreground">New accounts can sign in immediately. Existing inactive accounts require manual activation.</p>
        </div>
        <Button id="create-head-admin" onClick={() => setShowProvision(true)} disabled={!data.permissions.provision_head_admin}>
          <ShieldCheck /> Create Head Admin
        </Button>
      </Card>
      <DirectoryTable key="head-admins" rows={heads} manage onAction={(row, action) => setAccountAction({ row, action })} />
    </div>}
    {(page.key === "directory" || page.key === "head-admins") && (
      <Dialog open={accountAction !== null} onOpenChange={(open) => { if (!open && !savingAction) setAccountAction(null); }}>
        {accountAction && <DialogContent className="sm:max-w-xl">
          <DialogHeader>
            <DialogTitle>{accountAction.action === "view" ? "Account details" : `${actionLabels[accountAction.action]} Head Admin`}</DialogTitle>
            <DialogDescription>
              {accountAction.action === "deactivate" ? `Deactivate ${accountAction.row.username} and revoke all of their sessions?`
                : accountAction.action === "revoke-sessions" ? `Sign ${accountAction.row.username} out of all sessions?`
                : accountAction.action === "activate" ? "Set a password so this Head Admin can sign in immediately."
                : accountAction.row.username}
            </DialogDescription>
          </DialogHeader>
          {accountAction.action === "view" ? <dl className="grid grid-cols-[auto_1fr] gap-3 text-sm">
            <dt>Full name</dt><dd>{accountAction.row.name}</dd>
            <dt>Role</dt><dd><Badge variant="outline">{titleCase(accountAction.row.role)}</Badge></dd>
            <dt>Access</dt><dd>{roleSummary(accountAction.row.role)}</dd>
            {accountAction.row.organization && <><dt>Organization</dt><dd>{accountAction.row.organization}</dd></>}
            <dt>Account ID</dt><dd className="break-all text-muted-foreground">{accountAction.row.id}</dd>
            {accountAction.row.created_by && <><dt>Created by</dt><dd>{accountAction.row.created_by}</dd></>}
            {Object.keys(accountAction.row.page_permissions ?? {}).length > 0 && <>
              <dt>Page permissions</dt><dd><ul className="space-y-1 break-words">
                {Object.entries(accountAction.row.page_permissions ?? {}).map(([path, access]) =>
                  <li key={path}>{path} · {access}</li>,
                )}
              </ul></dd>
            </>}
            <dt>Email</dt><dd className="break-all">{accountAction.row.email || "—"}</dd>
            <dt>Status</dt><dd><Badge className={tone(accountAction.row.status)}>{accountAction.row.status}</Badge></dd>
            <dt>Last sign-in</dt><dd>{fmt(accountAction.row.last_login)}</dd>
          </dl> : <form className="grid gap-4" onSubmit={(event) => void saveAccountAction(event)}>
            {accountAction.action === "edit" && <>
              <label className="grid gap-1.5 text-sm font-medium">Full name<Input name="full_name" required minLength={2} maxLength={128} defaultValue={accountAction.row.name} /></label>
              <label className="grid gap-1.5 text-sm font-medium">Login<Input name="username" required minLength={3} maxLength={64} defaultValue={accountAction.row.username} /></label>
              <label className="grid gap-1.5 text-sm font-medium">Email<Input name="email" required type="email" maxLength={128} defaultValue={accountAction.row.email ?? ""} /></label>
            </>}
            {accountAction.action === "activate" && <HeadAdminPasswordField />}
            <DialogFooter>
              <Button type="button" variant="outline" disabled={savingAction} onClick={() => setAccountAction(null)}>Cancel</Button>
              <Button type="submit" disabled={savingAction} variant={accountAction.action === "deactivate" ? "destructive" : "default"}>
                {savingAction && <Loader2 className="animate-spin" />}
                {accountAction.action === "edit" ? "Save changes" : actionLabels[accountAction.action]}
              </Button>
            </DialogFooter>
          </form>}
        </DialogContent>}
      </Dialog>
    )}
      {page.key === "head-admins" && <Dialog open={showProvision} onOpenChange={(open) => { if (!provisioning) setShowProvision(open); }}>
        <DialogContent className="sm:max-w-xl" onCloseAutoFocus={(event) => {
          event.preventDefault();
          document.getElementById("create-head-admin")?.focus();
        }}>
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2"><ShieldCheck className="size-5 text-primary" /> Create Head Admin</DialogTitle>
            <DialogDescription>Create a business administrator account with immediate sign-in access.</DialogDescription>
          </DialogHeader>
          <form className="grid gap-4 sm:grid-cols-2" onSubmit={(event) => void provision(event)}>
            <label className="grid gap-1.5 text-sm font-medium">Full name<Input name="full_name" required minLength={2} maxLength={128} /></label>
            <label className="grid gap-1.5 text-sm font-medium">Login<Input name="username" required minLength={3} maxLength={64} /></label>
            <label className="grid gap-1.5 text-sm font-medium sm:col-span-2">Email<Input name="email" required type="email" maxLength={128} /></label>
            <div className="sm:col-span-2"><HeadAdminPasswordField /></div>
            <DialogFooter className="sm:col-span-2">
              <Button type="button" variant="outline" disabled={provisioning} onClick={() => setShowProvision(false)}>Cancel</Button>
              <Button type="submit" disabled={provisioning}>{provisioning && <Loader2 className="animate-spin" />} Create active account</Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>}
    {data && page.key === "audit" && <AuditPanel rows={data.audit} loading={loading} />}
    {data && page.key === "sessions" && <SessionPanel workspace={data} heads={heads} reload={load} />}
    {data && page.key === "health" && <Card className="border-slate-200 p-5 shadow-sm">
      <div className="flex flex-wrap items-center gap-4">
        <span className="rounded-xl bg-blue-50 p-3 text-blue-700"><Database className="size-5" /></span>
        <div className="flex-1"><h2 className="font-semibold">Database connectivity</h2><p className="mt-1 text-sm text-muted-foreground">Last checked {fmt(checkedAt)}</p></div>
        <Badge className={tone(data.health.database === "Reachable" ? "SUCCESS" : "FAILED")}>{data.health.database}</Badge>
      </div>
    </Card>}
  </AppShell>;
}
