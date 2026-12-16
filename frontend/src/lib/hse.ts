export const permitStatuses = ["Draft", "Pending Approval", "Approved", "Active", "Closed", "Rejected", "Suspended", "Expired"] as const;
export const permitResponses = ["Yes", "No", "N/A"] as const;
export type PermitStatus = (typeof permitStatuses)[number];
export type PermitResponse = (typeof permitResponses)[number];
export type PermitAction = "edit" | "submit" | "approve" | "reject" | "activate" | "suspend" | "resume" | "close";
export type PermitCheck = { id: string; question: string; mandatory: boolean };
export type PermitTemplate = { code: string; name: string; checks: PermitCheck[]; demo_only: true };
export type PermitSummary = {
  id: string;
  number: string;
  permit_type: string;
  template_name: string;
  status: PermitStatus;
  location: string;
  responsible_person: string;
  worker_count: number;
  created_by: string;
  approved_by: string | null;
  created_at: string;
  starts_at: string;
  ends_at: string;
  attachment_name: string | null;
  actions: PermitAction[];
  demo_only: true;
};
export type PermitDetail = PermitSummary & {
  description: string;
  remarks: string;
  decision_note: string | null;
  checks: PermitCheck[];
  responses: Record<string, PermitResponse>;
};
export type PermitPage = {
  items: PermitSummary[];
  counts: Partial<Record<PermitStatus, number>>;
  total: number;
  can_write: boolean;
};

export const hseModules = {
  observations: "Plant Observations",
  equipment: "Equipment Master",
  inspections: "Third-Party Inspections",
  incidents: "Incidents & Accidents",
  "near-misses": "Near Miss Reporting",
  training: "HSE Training",
  toolbox: "Toolbox Talks",
  hours: "Safe Working Man-hours",
  sops: "SOP Management",
} as const;
export type HseModule = keyof typeof hseModules;
export type HseTab = HseModule | "permits" | "reports";
export type HseDefinition = {
  label: string; title_label: string; location_label: string; date_label: string;
  statuses: string[]; files: string[];
  fields: { key: string; label: string; kind: string; required: boolean; options: string[] }[];
};
export type HseRow = {
  id: string; number: string; title: string; module: HseModule | "permits"; location: string;
  event_date: string; status: string; related_id: string | null; created_by: string; updated_at: string;
};
export type HseRecord = HseRow & {
  data: Record<string, string | number>;
  qr?: string;
  sensitive_restricted: boolean;
  history: (HseRow & { version?: string })[];
  attachments: { id: string; name: string; purpose: string; media_type: string }[];
};
export type HseRegisterPage = { items: HseRow[]; total: number; kpis: Record<string, number>; attention?: HseRow[] };
export type HseReport = {
  items: HseRow[]; total: number; recent: HseRow[];
  attention: (HseRow & { reason: string })[];
  metrics: Record<string, number | null>;
  trend: ({ month: string } & Record<string, string | number>)[];
  incident_free_from: string | null;
  inspection_reminder_days: number;
};
