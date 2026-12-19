import { useEffect, useState, type FormEvent, type ReactNode } from "react";
import { Download, Plus, RefreshCw, Trash2 } from "lucide-react";
import { toast } from "sonner";
import { AppShell } from "@/components/wms/app-shell";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { api } from "@/lib/api-client";
import { getUserInfo, isHeadAdmin, isSafetyEngineer, type UserInfo } from "@/lib/auth-utils";
import { type HseMasterKind } from "@/lib/hse";
import { photoQualities, uploadModes, useHsePreferences, type HsePreferences } from "@/lib/hse-preferences";
import { ListSelect, useHseList } from "./hse-fields";
import { EquipmentCategories } from "./hse-equipment-categories";

/** The session lives in the browser, so the server renders this screen without it. */
function useSessionUser() {
  const [user, setUser] = useState<UserInfo | null>(null);
  useEffect(() => setUser(getUserInfo()), []);
  return user;
}
const kinds: { kind: HseMasterKind; label: string }[] = [{ kind: "contractor", label: "Contractors" }, { kind: "zone", label: "Zones" },
  { kind: "area", label: "Areas" }, { kind: "high_risk_activity", label: "High Risk Activities" }, { kind: "site", label: "Sites" }];

function Section({ title, children }: { title: string; children: ReactNode }) {
  return <Card className="space-y-4 p-5"><h2 className="font-semibold">{title}</h2>{children}</Card>;
}

function Choice<K extends "uploading" | "photoQuality">({ label, name, options, preferences, update, note }: {
  label: string; name: K; options: readonly HsePreferences[K][]; preferences: HsePreferences;
  update: (change: Partial<HsePreferences>) => void; note?: string;
}) {
  return <label className="grid content-start gap-1.5 text-sm font-semibold">{label}
    <select className="h-10 rounded-lg border border-input bg-background px-3 text-sm" value={preferences[name]}
      onChange={event => update({ [name]: event.target.value } as Partial<HsePreferences>)}>
      {options.map(option => <option key={option}>{option}</option>)}</select>
    {note && <span className="text-xs font-normal text-muted-foreground">{note}</span>}</label>;
}

export function HseSettings() {
  const [preferences, update] = useHsePreferences();
  const user = useSessionUser();
  const [kind, setKind] = useState<HseMasterKind>("contractor");
  const [parent, setParent] = useState("");
  const [busy, setBusy] = useState(false);
  const master = useHseList(api.getHseMasterData);
  const documents = useHseList(api.getHseSiteDocuments);
  const templates = useHseList(api.getHseTemplates);
  const writer = Boolean(user) && isSafetyEngineer(user);
  const entries = master.data?.[kind] ?? [];

  async function run(action: () => Promise<unknown>, done: string) {
    setBusy(true);
    try { await action(); toast.success(done); return true; }
    catch (failure) { toast.error(failure instanceof Error ? failure.message : "The request could not be completed."); return false; }
    finally { setBusy(false); }
  }
  async function add(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const name = String(new FormData(form).get("name"));
    if (await run(() => api.addHseMasterData({ kind, name, parent: kind === "area" ? parent : "" }), "Added")) {
      form.reset();
      await master.reload();
    }
  }

  return <AppShell title="HSE Settings" subtitle="Saved on this device for your account">
    <div className="mx-auto max-w-3xl space-y-5">
      <Section title="Account"><dl className="grid grid-cols-2 gap-3 text-sm">
        <div><dt className="text-muted-foreground">User ID</dt><dd className="font-semibold">{user?.employee_id || user?.username}</dd></div>
        <div><dt className="text-muted-foreground">Name</dt><dd className="font-semibold">{user?.full_name || user?.username}</dd></div></dl>
        <ListSelect label="Select Site" name="settings-site" value={preferences.site} onChange={site => update({ site })} list={master}
          options={(master.data?.site ?? []).map(({ name }) => ({ value: name, label: name }))} empty="No sites yet." />
      </Section>
      <Section title="Site Documents">
        {documents.error && <p role="alert" className="text-sm text-destructive">{documents.error}</p>}
        <div className="flex flex-wrap gap-2">
          <Button variant="outline" disabled={busy || !documents.data?.count} onClick={() => void run(async () => {
            const url = URL.createObjectURL(await api.getHsePrivateFile("site-documents.zip"));
            const link = document.createElement("a");
            link.href = url; link.download = "hse-site-documents.zip"; link.click();
            window.setTimeout(() => URL.revokeObjectURL(url), 10_000);
          }, "Site documents downloaded")}><Download /> Download All ({documents.data?.count ?? "–"})</Button>
          <Button variant="outline" disabled={master.busy || documents.busy || templates.busy}
            onClick={() => void Promise.all([master.reload(), documents.reload(), templates.reload()])}><RefreshCw /> Update Lists</Button>
        </div>
      </Section>
      <Section title="Preferences"><div className="grid gap-4 sm:grid-cols-2">
        {["App Language", "Template Language"].map(label => <label key={label} className="grid gap-1.5 text-sm font-semibold">{label}
          <select className="h-10 rounded-lg border border-input bg-background px-3 text-sm"><option>English</option></select></label>)}
        <Choice label="Uploading Preferences" name="uploading" options={uploadModes} preferences={preferences} update={update}
          note="Wi-Fi only works in browsers that report the connection type, such as Chrome on Android." />
        <Choice label="Photo Quality" name="photoQuality" options={Object.keys(photoQualities) as (keyof typeof photoQualities)[]} preferences={preferences} update={update} />
      </div></Section>
      <Section title="Permit lists">
        <div className="flex flex-wrap gap-2" role="group" aria-label="List to manage">{kinds.map(item => <Button key={item.kind} size="sm"
          variant={kind === item.kind ? "default" : "outline"} aria-pressed={kind === item.kind} onClick={() => setKind(item.kind)}>{item.label}</Button>)}</div>
        {writer && <form className="flex flex-wrap gap-2" onSubmit={event => void add(event)}>
          {kind === "area" && <select aria-label="Zone for this area" required value={parent} onChange={event => setParent(event.target.value)}
            className="h-10 rounded-lg border border-input bg-background px-3 text-sm"><option value="">Select zone</option>
            {(master.data?.zone ?? []).map(zone => <option key={zone.id}>{zone.name}</option>)}</select>}
          <Input name="name" aria-label="Name to add" placeholder="Name" required maxLength={120} className="min-w-40 flex-1" />
          <Button type="submit" disabled={busy}><Plus /> Add</Button></form>}
        {master.error ? <p role="alert" className="text-sm text-destructive">{master.error}</p>
          : entries.length ? <ul className="divide-y text-sm">{entries.map(entry => <li key={entry.id} className="flex items-center justify-between gap-2 py-1.5">
            <span>{entry.parent && `${entry.parent} · `}{entry.name}</span>
            {writer && <Button size="icon" variant="ghost" aria-label={`Remove ${entry.name}`} disabled={busy} onClick={() => void run(
              () => api.removeHseMasterData(entry.id), "Removed").then(done => { if (done) void master.reload(); })}><Trash2 /></Button>}</li>)}</ul>
          : <p className="text-sm text-muted-foreground">{master.busy ? "Loading…" : "Nothing in this list yet."}</p>}
      </Section>
      <Section title="Equipment categories"><EquipmentCategories admin={Boolean(user) && isHeadAdmin(user)} /></Section>
      <Section title="Permit checklists">
        {templates.error && <p role="alert" className="text-sm text-destructive">{templates.error}</p>}
        <ul className="divide-y text-sm">{(templates.data ?? []).map(template => <li key={template.code} className="flex flex-wrap items-center justify-between gap-2 py-2">
          <span><span className="block font-semibold">{template.name}</span><span className="text-muted-foreground">Version {template.version} · {template.checks.length} items · {
            template.demo_only ? "Demonstration only" : `Approved by ${template.approved_by}`}</span></span>
          {template.can_approve && <Button size="sm" variant="outline" disabled={busy} onClick={() => {
            if (window.confirm(`Approve ${template.name} version ${template.version} for real work? New permits of this type can then be issued.`)) {
              void run(() => api.approveHseTemplate(template.code, template.version), "Checklist approved").then(done => { if (done) void templates.reload(); });
            }
          }}>Approve for real work</Button>}</li>)}</ul>
      </Section>
    </div>
  </AppShell>;
}
