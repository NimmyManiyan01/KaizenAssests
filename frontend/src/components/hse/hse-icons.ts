import {
  Archive, BadgeCheck, Ban, CalendarClock, CheckCheck, CircleCheckBig, CirclePause, CirclePlay, CircleX, ClipboardList, Clock3, Factory,
  FileClock, FilePen, FileStack, FolderOpen, Hourglass, Megaphone, PowerOff, Send, ShieldCheck, TimerOff, TriangleAlert, UserCheck, Users,
  Wrench, SearchCheck, Search, type LucideIcon,
} from "lucide-react";

const icons: Record<string, LucideIcon> = {
  // Totals
  records: ClipboardList, total: ClipboardList, sessions: ClipboardList, recorded: ClipboardList, registered: Factory,
  // Work in hand
  reported: Megaphone, open: FolderOpen, "open cases": FolderOpen, assigned: UserCheck, "in progress": Hourglass,
  "under investigation": Search, "corrective action": Wrench, "pending verification": SearchCheck,
  closed: CircleCheckBig, overdue: TriangleAlert,
  // Permits, equipment and certificates
  active: CirclePlay, inactive: CirclePause, suspended: CirclePause, "out of service": Wrench, retired: PowerOff,
  valid: BadgeCheck, "valid recorded certifications": BadgeCheck, expiring: CalendarClock, "expiring soon": CalendarClock,
  expired: TimerOff, failed: CircleX, pending: FileClock, "inspection pending": FileClock, "pending review": FileClock,
  // Training and toolbox talks
  planned: CalendarClock, upcoming: CalendarClock, completed: CheckCheck, conducted: CheckCheck, cancelled: Ban,
  attendance: UserCheck, "distinct participants": Users, "training person-hours": Clock3,
  // Man-hours
  "total person-hours": Clock3, "actual person-hours in range": Clock3, "incident-free person-hours": ShieldCheck,
  // SOPs
  draft: FilePen, "under review": FileClock, approved: BadgeCheck, published: Send, superseded: FileStack, archived: Archive,
  "upcoming reviews": CalendarClock, "overdue reviews": TriangleAlert,
};

/** The icon for a figure, chosen by its label so one status looks the same on every HSE page. */
export const hseIcon = (label: string): LucideIcon => icons[label.toLowerCase()] ?? ClipboardList;
