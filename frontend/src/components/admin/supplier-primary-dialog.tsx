import { useEffect, useState, type FormEvent } from "react";
import { Loader2, ShieldCheck } from "lucide-react";
import { toast } from "sonner";
import { PasswordInput } from "@/components/admin/password-input";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import type { AccountMenuActions } from "@/components/admin/account-actions-menu";
import { api } from "@/lib/api-client";

type PrimaryStatus = Awaited<ReturnType<typeof api.getSupplierPrimaryStatus>>;
type Action = Parameters<typeof api.manageSupplierPrimary>[0]["action"];
const actions: Record<Action, string> = {
  edit: "Edit",
  activate: "Reactivate",
  deactivate: "Deactivate account",
  "revoke-sessions": "Sign out all sessions",
  "reset-password": "Reset password",
};

type SupplierAccount = Pick<NonNullable<PrimaryStatus["account"]>, "id" | "full_name" | "username" | "email" | "status">;
export type SupplierPrimarySelection = { account: SupplierAccount; action: Action };

export function supplierPrimaryActions(
  account: SupplierAccount,
  onSelect: (selection: SupplierPrimarySelection) => void,
  canActivate = true,
): AccountMenuActions {
  return {
    edit: () => onSelect({ account, action: "edit" }),
    "reset-password": () => onSelect({ account, action: "reset-password" }),
    ...(account.status === "ACTIVE"
      ? { deactivate: () => onSelect({ account, action: "deactivate" }) }
      : canActivate && { activate: () => onSelect({ account, action: "activate" }) }),
  };
}

export function SupplierPrimaryDialog({ open, onOpenChange, onChanged, selection }: {
  open: boolean; onOpenChange: (open: boolean) => void; onChanged: () => Promise<void>;
  selection?: SupplierPrimarySelection;
}) {
  const [status, setStatus] = useState<PrimaryStatus>();
  const [selectedAction, setAction] = useState<Action>();
  const [password, setPassword] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    setStatus(undefined);
    setAction(undefined);
    setPassword("");
    setError("");
    if (!selection) {
      api.getSupplierPrimaryStatus().then((data) => { if (!cancelled) setStatus(data); })
        .catch((err: Error) => { if (!cancelled) setError(err.message); });
    }
    return () => { cancelled = true; };
  }, [open, selection]);

  const account = selection?.account ?? status?.account;
  const action = selection?.action ?? selectedAction;
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const values = new FormData(event.currentTarget);
    if (saving || (account ? !action : !status?.can_create)) return;
    setError("");
    setSaving(true);
    try {
      const identity = {
        full_name: String(values.get("full_name")), username: String(values.get("username")),
        email: String(values.get("email")),
      };
      if (account && action) {
        const account_id = account.id;
        if (action === "edit") await api.manageSupplierPrimary({ account_id, action, ...identity });
        else if (action === "reset-password") await api.manageSupplierPrimary({ account_id, action, password });
        else await api.manageSupplierPrimary({ account_id, action });
        toast.success("Supplier Admin account updated");
        setAction(undefined);
        setPassword("");
        if (selection) onOpenChange(false);
        else setStatus(await api.getSupplierPrimaryStatus());
      } else {
        await api.createSupplierPrimary({ ...identity, password });
        onOpenChange(false);
        toast.success("Supplier Admin is active and can sign in");
      }
      await onChanged();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unable to save the Supplier Admin account");
      if (!account) {
        const latest = await api.getSupplierPrimaryStatus().catch(() => undefined);
        if (latest?.account) { setPassword(""); setStatus(latest); }
      }
    } finally {
      setSaving(false);
    }
  }

  return <Dialog open={open} onOpenChange={(value) => { if (!saving) onOpenChange(value); }}>
    <DialogContent className="sm:max-w-xl">
      <DialogHeader>
        <DialogTitle className="flex items-center gap-2"><ShieldCheck className="size-5 text-primary" />
          {selection ? `${actions[selection.action]} · Supplier Admin` : account ? "Manage Supplier Admin" : "Create Supplier Admin"}
        </DialogTitle>
        <DialogDescription>{selection ? selection.account.username : account
          ? `${status?.account?.organization} already has a primary Supplier Admin.`
          : "Create the primary login for the designated supplier."}</DialogDescription>
      </DialogHeader>
      <form onSubmit={(event) => void submit(event)} className="grid gap-4 sm:grid-cols-2">
        {!selection && !status && !error && <p role="status" className="text-sm text-muted-foreground sm:col-span-2">Checking the supplier account…</p>}
        {status?.message && <p role="status" className="text-sm text-muted-foreground sm:col-span-2">{status.message}</p>}
        {(status?.can_create || action === "edit") && <>
          <label className="grid gap-1.5 text-sm font-medium">Full name<Input name="full_name" defaultValue={account?.full_name} required minLength={2} maxLength={128} /></label>
          <label className="grid gap-1.5 text-sm font-medium">Username<Input name="username" defaultValue={account?.username} autoComplete="off" required minLength={3} maxLength={64} pattern="[a-zA-Z0-9_.\\-]+" /></label>
          <label className="grid gap-1.5 text-sm font-medium sm:col-span-2">Email<Input name="email" defaultValue={account?.email} type="email" required maxLength={128} /></label>
          {!account && <PasswordInput className="sm:col-span-2" label="Initial password (at least 12 characters)" value={password}
            onChange={setPassword} required minLength={12} maxLength={128} autoComplete="new-password" />}
        </>}
        {account && !selection && <>
          <div className="rounded-lg border bg-muted/30 p-4 text-sm sm:col-span-2">
            <p className="font-semibold">{account.full_name} <span className="text-muted-foreground">· {account.status === "ACTIVE" ? "Active" : "Inactive"}</span></p>
            <p className="break-all text-muted-foreground">{account.username} · {account.email}</p>
          </div>
          <label className="grid gap-1.5 text-sm font-medium sm:col-span-2">Account action
            <select value={action || ""} className="h-10 rounded-lg border bg-background px-3"
              onChange={(event) => { setAction(event.target.value ? event.target.value as Action : undefined); setPassword(""); }}>
              <option value="">Choose an action</option>
              <option value="edit">{actions.edit}</option>
              {account.status === "ACTIVE" ? <option value="deactivate">{actions.deactivate}</option>
                : status?.can_activate && <option value="activate">{actions.activate}</option>}
              <option value="reset-password">{actions["reset-password"]}</option>
              <option value="revoke-sessions">{actions["revoke-sessions"]}</option>
            </select>
          </label>
        </>}
        {account && <>
          {action === "reset-password" && <PasswordInput className="sm:col-span-2" label="New password (at least 12 characters)"
            value={password} onChange={setPassword} required minLength={12} maxLength={128} autoComplete="new-password" />}
          {action && action !== "activate" && action !== "edit" && <p className="text-sm text-muted-foreground sm:col-span-2">
            {action === "deactivate" ? "This blocks sign-in and ends existing sessions." : "This ends existing sessions for the account."}
          </p>}
        </>}
        {error && <p role="alert" className="text-sm text-destructive sm:col-span-2">{error}</p>}
        <DialogFooter className="sm:col-span-2">
          <Button type="button" variant="outline" disabled={saving} onClick={() => onOpenChange(false)}>Close</Button>
          {(status?.can_create || (account && action)) && <Button type="submit" disabled={saving}
            variant={action === "deactivate" ? "destructive" : "default"}>
            {saving && <Loader2 className="animate-spin" />}{action === "edit" ? "Save changes" : action ? actions[action] : "Create active account"}
          </Button>}
        </DialogFooter>
      </form>
    </DialogContent>
  </Dialog>;
}
