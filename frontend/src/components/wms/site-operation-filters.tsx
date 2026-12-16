import type { useSiteOperationFilters } from "@/lib/site-operation-filters";

export function SiteOperationFilters({
  filters, actors = [], actorLabel = "Recorded by",
}: {
  filters: ReturnType<typeof useSiteOperationFilters>;
  actors?: (string | null | undefined)[];
  actorLabel?: string;
}) {
  if (filters.role !== "SITE_MANAGER" && filters.role !== "SITE_ENGINEER") return null;
  const projects = [...new Map(filters.units.flatMap(({ project }) =>
    project ? [[project.id, project.name] as const] : [])).entries()];
  const names = [...new Set(actors.filter((name): name is string => Boolean(name)))].sort();
  const selectClass = "h-9 min-w-40 rounded-lg border bg-background px-3 text-sm";

  return (
    <div className="flex flex-wrap items-end gap-3 rounded-xl border bg-card p-3">
      {filters.role === "SITE_MANAGER" && <span className="self-center rounded-md bg-primary/10 px-2 py-1 text-xs font-semibold text-primary">Read only</span>}
      {projects.length > 0 && <label className="grid gap-1 text-xs font-semibold">
        Project
        <select className={selectClass} value={filters.project} onChange={(event) => {
          filters.setProject(event.target.value);
          filters.setUnit("");
        }}>
          <option value="">All projects</option>
          {projects.map(([id, name]) => <option key={id} value={id}>{name}</option>)}
        </select>
      </label>}
      {filters.units.length > 0 && <label className="grid gap-1 text-xs font-semibold">
        Assembly unit
        <select aria-label="Assembly unit" className={selectClass} value={filters.unit} onChange={(event) => filters.setUnit(event.target.value)}>
          <option value="">All units</option>
          {filters.units.filter((entry) => !filters.project || entry.project?.id === filters.project)
            .map((entry) => <option key={entry.code} value={entry.code}>{entry.code} · {entry.name}</option>)}
        </select>
      </label>}
      {filters.role === "SITE_MANAGER" && names.length > 0 && <label className="grid gap-1 text-xs font-semibold">
        {actorLabel}
        <select aria-label={actorLabel} className={selectClass} value={filters.actor} onChange={(event) => filters.setActor(event.target.value)}>
          <option value="">Everyone</option>
          {names.map((name) => <option key={name}>{name}</option>)}
        </select>
      </label>}
      {filters.role === "SITE_ENGINEER" && filters.loaded && !filters.units.length &&
        <p className="text-sm text-muted-foreground">No active project units are assigned. Ask your Site Manager for an assignment.</p>}
    </div>
  );
}
