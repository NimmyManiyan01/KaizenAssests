import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { api } from "@/lib/api-client";
import type { HseParticipant } from "@/lib/hse";

export function AttendanceEditor({ rows, onChange, training }: {
  rows: HseParticipant[];
  onChange: (rows: HseParticipant[]) => void;
  training: boolean;
}) {
  const [query, setQuery] = useState("");
  const [employees, setEmployees] = useState<Awaited<ReturnType<typeof api.searchHseEmployees>>>([]);
  const [name, setName] = useState("");
  const [reference, setReference] = useState("");
  const [error, setError] = useState("");
  function add(row: HseParticipant) {
    if (rows.some(item => item.key === row.key)) {
      setError("This participant already appears in the session.");
      return;
    }
    if (rows.length >= 200) {
      setError("A session supports up to 200 participants.");
      return;
    }
    setError("");
    onChange([...rows, row]);
  }
  function change(key: string, fields: Partial<HseParticipant>) {
    onChange(rows.map(item => item.key === key ? { ...item, ...fields } : item));
  }
  return <section className="space-y-3 rounded-lg border p-3 sm:col-span-2">
    <h3 className="font-semibold">Attendance</h3>
    <div className="flex items-end gap-2">
      <label className="grow text-sm">Find existing employees<Input value={query} onChange={event => setQuery(event.target.value)} /></label>
      <Button type="button" variant="outline" disabled={query.trim().length < 2} onClick={async () => {
        try { setEmployees(await api.searchHseEmployees(query.trim())); setError(""); }
        catch (failure) { setError(failure instanceof Error ? failure.message : "Unable to search employees"); }
      }}>Find</Button>
    </div>
    {employees.map(employee => <Button type="button" size="sm" variant="outline" key={employee.id} onClick={() =>
      add({ key: `staff:${employee.id}`, employee_id: employee.id, name: employee.name, reference: "", status: "Present", assessment: "" })
    }>{employee.name} · {employee.reference}</Button>)}
    <div className="grid items-end gap-2 sm:grid-cols-[1fr_1fr_auto]">
      <label className="text-sm">External participant name<Input maxLength={180} value={name} onChange={event => setName(event.target.value)} /></label>
      <label className="text-sm">Stable worker reference<Input maxLength={100} value={reference} onChange={event => setReference(event.target.value)} /></label>
      <Button type="button" variant="outline" disabled={!name.trim() || !reference.trim()} onClick={() => {
        add({ key: `external:${reference.trim().toLowerCase()}`, name: name.trim(), reference: reference.trim(), status: "Present", assessment: "" });
        setName(""); setReference("");
      }}>Add participant</Button>
    </div>
    {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
    <ul className="divide-y">{rows.map(row => <li key={row.key} className="flex flex-wrap items-center gap-2 py-2 text-sm">
      <span className="min-w-32">{row.name}{row.reference && ` · ${row.reference}`}</span>
      <select aria-label={`Attendance for ${row.name}`} value={row.status} className="rounded border p-2"
        onChange={event => change(row.key, { status: event.target.value as HseParticipant["status"] })}>
        <option>Present</option><option>Absent</option><option>Excused</option>
      </select>
      {training && <Input aria-label={`Assessment for ${row.name}`} className="w-44" placeholder="Assessment" maxLength={180}
        value={row.assessment} onChange={event => change(row.key, { assessment: event.target.value })} />}
      <Button type="button" size="sm" variant="ghost" onClick={() => onChange(rows.filter(item => item.key !== row.key))}>Remove</Button>
    </li>)}</ul>
  </section>;
}
