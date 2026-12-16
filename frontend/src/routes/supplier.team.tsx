import { createFileRoute, redirect } from "@tanstack/react-router";
import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Loader2, MoreHorizontal, Plus, RefreshCw, Search, Users } from "lucide-react";
import { toast } from "sonner";
import { AdminTablePagination } from "@/components/admin/admin-table-pagination";
import { PasswordInput } from "@/components/admin/password-input";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import { AppShell } from "@/components/wms/app-shell";
import { api } from "@/lib/api-client";
import { getDefaultRouteForUser, getUserInfo, isManagedSupplier, requireAuth, supplierTeamPages } from "@/lib/auth-utils";
import type { PageAccess } from "@/lib/page-permissions";

export const Route = createFileRoute("/supplier/team")({
  beforeLoad: () => {
    if (typeof window === "undefined") return;
    requireAuth();
    const user = getUserInfo();
    if (!isManagedSupplier(user) || user?.supplierRole !== "SUPPLIER_ADMIN") {
      throw redirect({ to: getDefaultRouteForUser(user) as "/supplier-dashboard" });
    }
  },
  component: SupplierTeamPage,
});

type Account = {
  id: string; username: string; full_name: string; email: string; status: string; created_by: string | null;
  page_permissions: Record<string, PageAccess>;
};
type Team = { organization: string; permission_ceiling: Record<string, PageAccess>; accounts: Account[] };
type Lifecycle = "activate" | "deactivate" | "revoke-sessions";
const labels: Record<Lifecycle, string> = {
  activate: "Activate", deactivate: "Deactivate", "revoke-sessions": "Revoke sessions",
};

function SupplierTeamPage() {
  const [team, setTeam] = useState<Team | null>(null);
  const [query, setQuery] = useState("");
  const [status, setStatus] = useState("");
  const [page, setPage] = useState(1);
  const [editor, setEditor] = useState<{ account?: Account } | null>(null);
  const [confirm, setConfirm] = useState<{ account: Account; action: Lifecycle } | null>(null);
  const [saving, setSaving] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    try { setTeam(await api.getSupplierTeam<Team>()); }
    catch (err) { setError(err instanceof Error ? err.message : "Unable to load the supplier team"); }
    finally { setLoading(false); }
  }, []);
  useEffect(() => { void load(); }, [load]);

  const rows = (team?.accounts ?? []).filter((account) =>
    (!status || status === account.status) &&
    [account.full_name, account.username, account.email].some((value) => value.toLowerCase().includes(query.trim().toLowerCase())),
  );
  const currentPage = Math.min(page, Math.max(1, Math.ceil(rows.length / 10)));

  async function changeStatus() {
    if (!confirm || saving) return;
    setSaving(true);
    try {
      await api.changeSupplierTeamAccess(confirm.account.id, confirm.action);
      toast.success(confirm.action === "revoke-sessions" ? "Sessions revoked" : "Supplier user status updated");
      setConfirm(null);
      await load();
    } catch (err) { toast.error(err instanceof Error ? err.message : "Unable to update supplier user"); }
    finally { setSaving(false); }
  }

  return <AppShell title="Team Management" subtitle={team?.organization ? `Manage user access for ${team.organization}.` : "Manage your supplier team."}
    actions={<><Button variant="outline" disabled={loading} onClick={() => void load()}><RefreshCw /> Refresh</Button>
      <Button disabled={!team || loading} onClick={() => setEditor({})}><Plus /> Create supplier user</Button></>}>
    {error && <p role="alert" className="mb-4 rounded-lg border border-red-200 bg-red-50 p-3 text-sm text-red-700">{error}</p>}
    {loading && !team && <div role="status" className="grid min-h-32 place-items-center text-primary"><Loader2 className="animate-spin" /></div>}
    {team && <div className="space-y-4">
      <Card className="flex items-center gap-3 border-slate-200 p-4 shadow-sm">
        <span className="rounded-lg bg-blue-50 p-2 text-primary"><Users className="size-5" /></span>
        <div><p className="text-sm text-muted-foreground">Active team members</p>
          <p className="text-2xl font-bold">{team.accounts.filter((account) => account.status === "ACTIVE").length}</p></div>
      </Card>
      <Card className="overflow-hidden rounded-2xl border-slate-200 shadow-sm">
        <div className="flex flex-wrap gap-3 border-b p-4">
          <div className="relative min-w-0 grow basis-52">
            <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" />
            <Input className="pl-9" aria-label="Search team" placeholder="Search name, login or email" value={query}
              onChange={(event) => { setQuery(event.target.value); setPage(1); }} />
          </div>
          <select aria-label="Team user status" className="h-9 rounded-lg border bg-background px-3 text-sm" value={status}
            onChange={(event) => { setStatus(event.target.value); setPage(1); }}>
            <option value="">All statuses</option><option value="ACTIVE">Active</option><option value="INACTIVE">Inactive</option>
          </select>
        </div>
        <table className="w-full text-left text-sm">
          <thead className="border-b bg-blue-50 text-xs text-slate-700"><tr>
            <th scope="col" className="px-3 py-3">Account</th><th scope="col" className="hidden px-3 sm:table-cell">Page access</th>
            <th scope="col" className="px-3">Status</th><th scope="col" className="px-3 text-right">Actions</th>
          </tr></thead>
          <tbody>
            {rows.slice((currentPage - 1) * 10, currentPage * 10).map((account) => <tr key={account.id} className="border-b last:border-0 hover:bg-blue-50/50">
              <td className="break-all px-3 py-3"><span className="font-semibold">{account.full_name}</span>
                <p className="text-xs text-muted-foreground">{account.username} · {account.email}</p>
                {account.created_by && <p className="text-xs text-muted-foreground">Created by {account.created_by}</p>}</td>
              <td className="hidden px-3 py-3 sm:table-cell">
                {supplierTeamPages.filter(({ path }) => account.page_permissions[path]).map(({ path, label }) =>
                  <p key={path} className="text-xs text-muted-foreground">{label} · {account.page_permissions[path]}</p>,
                )}
              </td>
              <td className="px-3 py-3"><Badge variant="outline" className={account.status === "ACTIVE" ? "bg-emerald-50 text-emerald-700" : "bg-slate-100 text-slate-700"}>
                {account.status === "ACTIVE" ? "Active" : "Inactive"}</Badge></td>
              <td className="px-3 py-3 text-right"><DropdownMenu>
                <DropdownMenuTrigger asChild><Button size="icon" variant="outline" aria-label={`Team actions for ${account.username}`}><MoreHorizontal /></Button></DropdownMenuTrigger>
                <DropdownMenuContent align="end">
                  <DropdownMenuItem onSelect={() => setEditor({ account })}>Edit details and access</DropdownMenuItem>
                  <DropdownMenuItem onSelect={() => setConfirm({ account, action: account.status === "ACTIVE" ? "deactivate" : "activate" })}>
                    {account.status === "ACTIVE" ? "Deactivate" : "Activate"}
                  </DropdownMenuItem>
                  <DropdownMenuItem onSelect={() => setConfirm({ account, action: "revoke-sessions" })}>Revoke sessions</DropdownMenuItem>
                </DropdownMenuContent>
              </DropdownMenu></td>
            </tr>)}
            {!rows.length && <tr><td colSpan={4} className="p-8 text-center text-muted-foreground">No matching team accounts.</td></tr>}
          </tbody>
        </table>
        <AdminTablePagination page={currentPage} total={rows.length} itemLabel="team members" onPageChange={setPage} />
      </Card>
      {editor && <TeamUserEditor account={editor.account} ceiling={team.permission_ceiling}
        close={() => setEditor(null)} onSaved={load} />}
    </div>}
    <Dialog open={Boolean(confirm)} onOpenChange={(open) => { if (!open && !saving) setConfirm(null); }}>
      {confirm && <DialogContent><DialogHeader><DialogTitle>{labels[confirm.action]}</DialogTitle>
        <DialogDescription>{confirm.action === "activate"
          ? `Restore sign-in for ${confirm.account.username}?`
          : `${labels[confirm.action]} for ${confirm.account.username}? They will be signed out of all sessions.`}</DialogDescription>
      </DialogHeader><DialogFooter>
        <Button variant="outline" disabled={saving} onClick={() => setConfirm(null)}>Cancel</Button>
        <Button variant={confirm.action === "deactivate" ? "destructive" : "default"} disabled={saving}
          onClick={() => void changeStatus()}>{labels[confirm.action]}</Button>
      </DialogFooter></DialogContent>}
    </Dialog>
  </AppShell>;
}

function TeamUserEditor({ account, ceiling, close, onSaved }: {
  account?: Account; ceiling: Team["permission_ceiling"]; close: () => void; onSaved: () => Promise<void>;
}) {
  const [password, setPassword] = useState("");
  const [permissions, setPermissions] = useState<Record<string, PageAccess>>(account?.page_permissions ?? {});
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const values = new FormData(event.currentTarget);
    setError("");
    setSaving(true);
    try {
      await api.saveSupplierTeamUser(account?.id ?? null, {
        username: String(values.get("username")), full_name: String(values.get("full_name")),
        email: String(values.get("email")), password: password || undefined, page_permissions: permissions,
      });
      toast.success(account ? "Supplier user updated" : "Supplier user is active and can sign in");
      close();
      await onSaved();
    } catch (err) { setError(err instanceof Error ? err.message : "Unable to save supplier user"); }
    finally { setSaving(false); }
  }

  return <Dialog open onOpenChange={(open) => { if (!open && !saving) close(); }}>
    <DialogContent className="sm:max-w-xl"><DialogHeader>
      <DialogTitle>{account ? "Edit supplier user" : "Create supplier user"}</DialogTitle>
      <DialogDescription>{account ? "Saving changes signs this user out of existing sessions." : "Choose at least one page and set the user's initial access."}</DialogDescription>
    </DialogHeader>
    <form onSubmit={(event) => void submit(event)} className="grid gap-4 sm:grid-cols-2">
      <label className="grid gap-1.5 text-sm font-medium">Full name<Input name="full_name" defaultValue={account?.full_name} required minLength={2} maxLength={128} /></label>
      <label className="grid gap-1.5 text-sm font-medium">Username<Input name="username" defaultValue={account?.username} required minLength={3} maxLength={64} autoComplete="off" /></label>
      <label className="grid gap-1.5 text-sm font-medium sm:col-span-2">Email<Input name="email" defaultValue={account?.email} type="email" required maxLength={128} /></label>
      <PasswordInput className="sm:col-span-2" label={account ? "New password (optional)" : "Initial password (at least 12 characters)"}
        required={!account} minLength={12} maxLength={128} value={password} onChange={setPassword} autoComplete="new-password" />
      <fieldset className="divide-y rounded-lg border px-3 sm:col-span-2">
        <legend className="px-1 text-sm font-semibold">Page permissions</legend>
        {supplierTeamPages.filter(({ path }) => ceiling[path]).map(({ path, label }) => <label key={path} className="flex items-center justify-between gap-3 py-2 text-sm">
          <span>{label}</span>
          <select aria-label={`${label} access`} className="rounded-md border bg-background px-2 py-1.5"
            value={permissions[path] ?? ""} onChange={(event) => {
              const value = event.target.value as PageAccess | "";
              setPermissions((previous) => {
                const next = { ...previous };
                if (value) next[path] = value;
                else delete next[path];
                return next;
              });
            }}>
            <option value="">No access</option><option value="READ">Read</option>
            {ceiling[path] === "WRITE" && <option value="WRITE">Write</option>}
          </select>
        </label>)}
      </fieldset>
      {error && <p role="alert" className="text-sm text-destructive sm:col-span-2">{error}</p>}
      <DialogFooter className="sm:col-span-2">
        <Button type="button" variant="outline" disabled={saving} onClick={close}>Cancel</Button>
        <Button type="submit" disabled={saving || !Object.keys(permissions).length}>{saving && <Loader2 className="animate-spin" />}
          {account ? "Save changes" : "Create active account"}</Button>
      </DialogFooter>
    </form></DialogContent>
  </Dialog>;
}
