export type MaterialType = "DG" | "AE";
export type TrackingMode = "INDIVIDUAL" | "BATCH";

export const packageUnits = ["PCS", "SET", "BUNDLE", "KG", "LITER", "METER", "BOX"] as const;

export type MaterialComponent = {
  component_id: number;
  name: string;
  quantity: number | string | null;
  uom: string | null;
  tracking: TrackingMode | null;
};

export type MaterialTemplate = {
  code: MaterialType;
  name: string;
  next_code: string;
  provisional: boolean;
  components: MaterialComponent[];
};

export type PackageSummary = {
  id: string;
  code: string;
  name: string;
  type: MaterialType;
  status: "Active" | "Inactive";
  description: string | null;
  registered_at: string;
  position?: MaterialPosition;
};

export type MaterialPosition = {
  stage: string;
  stages?: string[];
  locations: string[];
  reference: string | null;
};

export type ChildLabel = {
  payload: string;
  name: string;
  quantity: string | number;
  uom: string;
  tracking: TrackingMode;
  position?: MaterialPosition;
};

export type PackageDetail = PackageSummary & {
  parent_qr: string;
  children: ChildLabel[];
};

export type PackagePage = {
  items: PackageSummary[];
  total: number;
  targets: Partial<Record<MaterialType, number>>;
  registered: Partial<Record<MaterialType, number>>;
  child_count: number;
  can_write: boolean;
};
