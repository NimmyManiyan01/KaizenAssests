import { useCallback, useEffect, useState } from "react";
import { api } from "@/lib/api-client";
import { getUserInfo } from "@/lib/auth-utils";

type Unit = { code: string; name: string; project?: { id: string; name: string } | null };
type RecordScope = { assembly_unit_code?: string | null };

export function useSiteAccountRole() {
  const [role, setRole] = useState<string>();
  useEffect(() => setRole(getUserInfo()?.accountRole), []);
  return role;
}

export function useSiteOperationFilters() {
  const role = useSiteAccountRole();
  const [units, setUnits] = useState<Unit[]>([]);
  const [project, setProject] = useState("");
  const [unit, setUnit] = useState("");
  const [actor, setActor] = useState("");
  const [loaded, setLoaded] = useState(false);

  useEffect(() => {
    if (role !== "SITE_MANAGER" && role !== "SITE_ENGINEER") return;
    let active = true;
    const request = role === "SITE_MANAGER" ? api.getSiteUnits() :
      api.getMySiteWorkspace().then((workspace) => workspace.units);
    void request.then((rows) => {
      if (active) {
        setUnits(rows);
        setLoaded(true);
      }
    }).catch(() => {});
    return () => { active = false; };
  }, [role]);

  const matches = useCallback((record: RecordScope, ...actors: (string | null | undefined)[]) =>
    (!unit || record.assembly_unit_code === unit) &&
    (!project || units.some((entry) => entry.code === record.assembly_unit_code && entry.project?.id === project)) &&
    (!actor || actors.includes(actor)), [unit, project, units, actor]);

  return {
    matches, units, loaded, role, project, unit, actor, setProject, setUnit, setActor,
    active: Boolean(project || unit || actor),
  };
}
