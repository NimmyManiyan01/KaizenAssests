import { useEffect, useState } from "react";
import { AppShell } from "@/components/wms/app-shell";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { api } from "@/lib/api-client";
import { hseModules } from "@/lib/hse";
import { HseStatus, message } from "./hse-register";

export function HseAssignedActions() {
  const [rows, setRows] = useState<Awaited<ReturnType<typeof api.getAssignedHseActions>>>();
  const [error, setError] = useState("");
  const [selected, setSelected] = useState("");
  const [busy, setBusy] = useState(false);
  const [refresh, setRefresh] = useState(0);
  useEffect(() => {
    let active = true;
    void api.getAssignedHseActions().then(data => { if (active) setRows(data); })
      .catch(error => { if (active) setError(message(error)); });
    return () => { active = false; };
  }, [refresh]);

  return <AppShell title="Assigned HSE Actions" subtitle="Submit evidence for corrective actions assigned to you.">
    <div className="space-y-4">
      {error && <p role="alert" className="text-destructive">{error}</p>}
      {!rows && !error && <p role="status">Loading assigned actions…</p>}
      {rows?.length === 0 && <p>No corrective actions are assigned to you.</p>}
      {rows?.map(row => <section className="space-y-3 rounded-lg border bg-card p-4" key={row.id}>
        <h2 className="font-semibold">{row.number} · {hseModules[row.module]}</h2>
        <HseStatus status={row.status} />
        {row.target_date && <p className="text-sm">Target date · {row.target_date}</p>}
        {row.instructions && <p className="text-sm">{row.instructions}</p>}
        {selected === row.id ? <form className="space-y-3" onSubmit={async event => {
          event.preventDefault();
          const body = new FormData(event.currentTarget);
          setBusy(true); setError("");
          try {
            await api.submitAssignedHseEvidence(row.id, body);
            setSelected(""); setRefresh(value => value + 1);
          } catch (error) { setError(message(error)); }
          finally { setBusy(false); }
        }}>
          <label className="block text-sm">Action taken<Textarea name="correction" required maxLength={4000} /></label>
          <label className="block text-sm">Evidence<Input name="files" type="file" accept=".pdf,.png,.jpeg,.jpg" required multiple /></label>
          <Button type="submit" disabled={busy}>Send for verification</Button>
          <Button type="button" variant="ghost" disabled={busy} onClick={() => setSelected("")}>Cancel</Button>
        </form> : ["Assigned", "In Progress", "Corrective Action"].includes(row.status) &&
          <Button variant="outline" disabled={busy} onClick={() => setSelected(row.id)}>Submit evidence</Button>}
      </section>)}
    </div>
  </AppShell>;
}
