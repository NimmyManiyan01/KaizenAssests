export const permitResponses = ["Yes", "No", "N/A"] as const;
export const permitStatuses = ["Draft", "Submitted", "Pending Approval", "Under Review", "Approved", "Authorized Issue", "Active", "Completion Review", "Closed", "Returned for Correction", "Rejected", "Suspended", "Expired", "Cancelled"] as const;
export const workflowPermitStatuses = permitStatuses;
export type PermitStatus = (typeof workflowPermitStatuses)[number];
export type PermitResponse = (typeof permitResponses)[number];
export type PermitAction = "edit" | "submit" | "review" | "approve" | "authorize" | "reject" | "activate" | "suspend" | "resume" | "close" | "return" | "completion_review" | "cancel";
export type PermitCheck = { id: string; question: string; mandatory: boolean; required?: boolean; evidence_required?: boolean };
export type PermitAnswer = { answer: PermitResponse; remarks?: string; evidence?: string; na_justification?: string };
export type PermitTemplate = { code: string; name: string; checks: PermitCheck[]; version: number; demo_only: boolean; approved_by?: string | null; can_approve?: boolean;
  field_schema: { scope?: string; supervisor_label?: string; fields: { id: string; label: string; kind: string; required?: boolean }[] } };
export type HseMasterKind = "site" | "contractor" | "zone" | "area" | "high_risk_activity";
export type HseMasterData = Record<HseMasterKind, { id: string; name: string; parent: string }[]>;

export const maxPermitHours = 9;
export const maxPermitImages = 5;
const istTime = (value: string) => Date.parse(`${value}:00+05:30`);
/** Adds hours to a date-time input value without changing its time zone. */
export function shiftPermitTime(value: string, hours: number): string {
  const time = Date.parse(`${value}:00Z`);
  return Number.isNaN(time) ? "" : new Date(time + hours * 3_600_000).toISOString().slice(0, 16);
}
/** The same rule the server applies, including its five minutes to finish the form. */
export function permitWindowError(starts: string, ends: string, now = Date.now()): string | undefined {
  const from = istTime(starts);
  const to = istTime(ends);
  if (Number.isNaN(from) || Number.isNaN(to)) return "Enter when the permit starts and expires.";
  if (from < now - 5 * 60_000) return "The permit cannot start earlier than now.";
  if (to <= from) return "The permit must expire after it starts.";
  if (to - from > maxPermitHours * 3_600_000) return `Permits can be live for no longer than ${maxPermitHours} hours.`;
  return undefined;
}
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
  actioner_name?: string | null;
  approved_by: string | null;
  created_at: string;
  starts_at: string;
  ends_at: string;
  attachment_name: string | null;
  actions: PermitAction[];
  demo_only: boolean;
};
export type PermitDetail = PermitSummary & {
  description: string;
  remarks: string;
  decision_note: string | null;
  checks: PermitCheck[];
  responses: Record<string, PermitResponse | PermitAnswer>;
  requester_name?: string | null;
  requester_designation?: string | null;
  contractor_company?: string | null;
  supervisor_name?: string | null;
  plant?: string | null;
  area?: string | null;
  zone?: string | null;
  project_reference?: string | null;
  risk_assessment_reference?: string | null;
  associated_equipment?: string | null;
  equipment_certifications?: { number: string; name: string; status: string; inspections: HseRow[] }[];
  applicable_sops?: (HseRow & { revision: string })[];
  required_ppe?: string | null;
  requester_declaration?: boolean;
  requester_signed_by?: string | null;
  requester_signed_at?: string | null;
  field_values?: { id: string; label: string; value: string }[];
  actioner_id?: string | null;
  high_risk_activity?: string | null;
  additional_controls?: string | null;
  images?: { id: string; name: string; purpose: string }[];
  history?: Array<{ from_status: string | null; to_status: string; action: string; actor: string; note: string | null; created_at: string }>;
};
export type PermitPage = {
  items: PermitSummary[];
  counts: Partial<Record<PermitStatus, number>>;
  total: number;
  can_write: boolean;
  /** Who is looking: Site Engineers raise permits, the Site Manager decides and runs them, the rest watch. */
  role: "SITE_ENGINEER" | "SITE_MANAGER" | "HEAD_ADMIN" | "SUPPLIER_ADMIN";
  notices: { id: string; message: string; link: string | null }[];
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
export type HseTab = HseModule | "permits" | "reports" | "assigned" | "settings";
export type HseDefinition = {
  label: string; title_label: string; location_label: string; date_label: string;
  statuses: string[]; files: string[];
  fields: { key: string; label: string; kind: string; required: boolean; options: string[]; retired_options?: string[] }[];
};
export type HseEquipmentCategory = { id: string; name: string; code: string; active: boolean; in_use: boolean };
export type HseTpi = { status: "Valid" | "Expiring Soon" | "Expired" | "Failed" | "Inspection Pending" | "Not inspected";
  title: string | null; expiry_date: string | null; days: number | null };
export function tpiHeadline({ status, days }: HseTpi): string {
  if (status !== "Expiring Soon" || days === null) return status;
  return days === 0 ? "Expires today" : `Expiring in ${days} ${days === 1 ? "day" : "days"}`;
}
export type HseRow = {
  certificate_number?: string;
  expiry_date?: string;
  category?: string;
  id: string; number: string; title: string; module: HseModule | "permits"; location: string;
  event_date: string; status: string; related_id: string | null; created_by: string; updated_at: string;
};
export type HseRecord = HseRow & {
  attendance?: HseParticipant[];
  sop_number?: string;
  approval?: { reviewer?: string; publisher?: string; at?: string; remarks?: string };
  next_status?: string | null;
  return_status?: string | null;
  equipment?: HseRow;
  certifications?: HseRow[];
  completed_on?: string;
  verified?: { by: string; at: string; remarks: string };
  workflow_history?: { id: string; at: string; actor: string; action: string; previous_status?: string; status: string; remarks?: string; corrective_action?: string; changes?: Record<string, { before: string | null; after: string | null }> }[];
  data: Record<string, string | number>;
  qr?: string;
  tpi?: HseTpi;
  sensitive_restricted: boolean;
  history: (HseRow & { version?: string })[];
  attachments: { id: string; name: string; purpose: string; media_type: string }[];
};
export type HseParticipant = { key: string; employee_id?: string | null; name: string; reference: string; status: "Present" | "Absent" | "Excused"; assessment: string };
export type HseRegisterPage = { items: HseRow[]; total: number; kpis: Record<string, number | null>; attention?: HseRow[] };
export type HseAlertLevel = "critical" | "warning" | "review";
export type HseAlert = HseRow & { reason: string; level: HseAlertLevel; due: string | null };
export type HseReport = {
  snapshot?: {
    metrics: Record<string, number | null>; attention: HseAlert[];
    permits_by_type?: Record<string, Partial<Record<PermitStatus, number>>>;
    alert_counts?: Record<HseAlertLevel, number>;
    alerts_by_module?: Partial<Record<HseModule | "permits", Record<HseAlertLevel, number>>>;
  };
  permit_notices?: { id: string; message: string; link: string | null }[];
  inspection_reminders?: { id: string; message: string; link?: string | null }[];
  overdue_action_reminders?: { id: string; message: string; link: string | null }[];
  items: HseRow[]; total: number; recent: HseRow[];
  attention: HseAlert[];
  metrics: Record<string, number | null>;
  trend: ({ month: string } & Record<string, string | number>)[];
  incident_free_from: string | null;
  inspection_reminder_days: number;
};
