import { useState, type FormEvent } from "react";
import { Plus } from "lucide-react";
import { toast } from "sonner";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { api } from "@/lib/api-client";
import type { HseEquipmentCategory } from "@/lib/hse";
import { useHseList } from "./hse-fields";

function CategoryForm({ entry, busy, save, cancel }: {
  entry?: HseEquipmentCategory; busy: boolean; save: (values: { name: string; code: string }) => Promise<boolean>; cancel?: () => void;
}) {
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const fields = new FormData(form);
    if (await save({ name: String(fields.get("name")), code: String(fields.get("code")) })) form.reset();
  }
  return <form className="flex w-full flex-wrap gap-2" onSubmit={event => void submit(event)}>
    <Input name="name" aria-label="Category name" placeholder="Category name" required maxLength={120} defaultValue={entry?.name} className="min-w-40 flex-1" />
    <Input name="code" aria-label="Short code" placeholder="Code" required minLength={2} maxLength={6} pattern="[A-Za-z0-9]+"
      title="2 to 6 letters or digits" defaultValue={entry?.code} className="w-28 uppercase" />
    <Button type="submit" disabled={busy}>{entry ? "Save" : <><Plus /> Add</>}</Button>
    {cancel && <Button type="button" variant="outline" disabled={busy} onClick={cancel}>Cancel</Button>}
  </form>;
}

export function EquipmentCategories({ admin }: { admin: boolean }) {
  const list = useHseList(api.getHseEquipmentCategories);
  const [busy, setBusy] = useState(false);
  const [editing, setEditing] = useState("");

  async function run(action: () => Promise<unknown>, done: string) {
    setBusy(true);
    try { await action(); toast.success(done); setEditing(""); await list.reload(); return true; }
    catch (failure) { toast.error(failure instanceof Error ? failure.message : "The request could not be completed."); return false; }
    finally { setBusy(false); }
  }

  return <>
    <p className="text-sm text-muted-foreground">The code becomes part of each tracking ID, such as CHK-EQ-LFT-0001. {admin
      ? "Once equipment uses a category, its name and code are fixed and it can only be deactivated." : "Only a Head Admin can change this list."}</p>
    {admin && <CategoryForm busy={busy} save={values => run(() => api.addHseEquipmentCategory(values), "Category added")} />}
    {list.error ? <p role="alert" className="text-sm text-destructive">{list.error}</p>
      : <ul className="divide-y text-sm">{(list.data ?? []).map(entry => <li key={entry.id} className="flex min-h-12 flex-wrap items-center justify-between gap-2 py-1.5">
        {editing === entry.id ? <CategoryForm entry={entry} busy={busy} cancel={() => setEditing("")}
          save={values => run(() => api.changeHseEquipmentCategory(entry.id, values), "Category saved")} /> : <>
          <span className="flex flex-wrap items-center gap-2"><span className="w-16 font-mono font-semibold">{entry.code}</span>{entry.name}
            {!entry.active && <Badge variant="outline">Inactive</Badge>}{entry.in_use && <Badge variant="outline">In use</Badge>}</span>
          {admin && <span className="flex flex-wrap gap-1">
            {!entry.in_use && <Button size="sm" variant="ghost" disabled={busy} aria-label={`Edit ${entry.name}`} onClick={() => setEditing(entry.id)}>Edit</Button>}
            <Button size="sm" variant="ghost" disabled={busy} aria-label={`${entry.active ? "Deactivate" : "Activate"} ${entry.name}`}
              onClick={() => void run(() => api.changeHseEquipmentCategory(entry.id, { active: !entry.active }), entry.active ? "Category deactivated" : "Category activated")}>
              {entry.active ? "Deactivate" : "Activate"}</Button>
            {!entry.in_use && <Button size="sm" variant="ghost" disabled={busy} aria-label={`Delete ${entry.name}`} onClick={() => {
              if (window.confirm(`Delete the category ${entry.name}?`)) void run(() => api.deleteHseEquipmentCategory(entry.id), "Category deleted");
            }}>Delete</Button>}</span>}</>}
      </li>)}</ul>}
    {list.busy && !list.data && <p className="text-sm text-muted-foreground">Loading…</p>}
  </>;
}
