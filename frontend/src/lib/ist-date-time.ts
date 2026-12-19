export const WAREHUB_TIME_ZONE = "Asia/Kolkata";
const LOCALE = "en-IN";
const IST_OFFSET = "+05:30";
const CALENDAR_DATE = /^\d{4}-\d{2}-\d{2}$/;
const UNZONED_TIMESTAMP = /^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?$/;
type DateValue = Date | string | number | null | undefined;

export function parseWareHubDate(value: DateValue): Date {
  if (value instanceof Date) return value;
  if (typeof value === "string") {
    const raw = value.trim();
    if (CALENDAR_DATE.test(raw)) return new Date(`${raw}T00:00:00${IST_OFFSET}`);
    // Legacy API timestamps omit the UTC designator.
    if (UNZONED_TIMESTAMP.test(raw)) return new Date(raw.replace(" ", "T") + "Z");
    return new Date(raw);
  }
  return new Date(value ?? NaN);
}

export function formatIstDate(value: DateValue, options?: Intl.DateTimeFormatOptions): string {
  const date = parseWareHubDate(value);
  return Number.isNaN(date.getTime()) ? "—" : date.toLocaleDateString(LOCALE, { ...options, timeZone: WAREHUB_TIME_ZONE });
}

export function formatIstTime(value: DateValue, options?: Intl.DateTimeFormatOptions): string {
  const date = parseWareHubDate(value);
  return Number.isNaN(date.getTime()) ? "—" : date.toLocaleTimeString(LOCALE, { ...options, timeZone: WAREHUB_TIME_ZONE });
}

export function formatIstDateTime(value: DateValue, options?: Intl.DateTimeFormatOptions): string {
  const date = parseWareHubDate(value);
  return Number.isNaN(date.getTime()) ? "—" : date.toLocaleString(LOCALE, { ...options, timeZone: WAREHUB_TIME_ZONE });
}

const calendarFormatter = new Intl.DateTimeFormat(LOCALE, {
  timeZone: WAREHUB_TIME_ZONE, year: "numeric", month: "2-digit", day: "2-digit",
});

export function istDateKey(value: DateValue = new Date()): string {
  const date = parseWareHubDate(value);
  if (Number.isNaN(date.getTime())) return "";
  const parts = new Map(calendarFormatter.formatToParts(date).map(({ type, value }) => [type, value]));
  return `${parts.get("year")}-${parts.get("month")}-${parts.get("day")}`;
}

export function shiftIstDay(date: DateValue, days: number): Date {
  const day = parseWareHubDate(istDateKey(date));
  day.setUTCDate(day.getUTCDate() + days);
  return day;
}
