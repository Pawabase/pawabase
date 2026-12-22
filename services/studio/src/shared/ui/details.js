// Reading a record as a person would: plain labels for field names, and what kind of value each one is. Used by <Details>.

const UPPER = new Set(["id", "ip", "url", "uri", "api", "http", "https", "sql", "json", "html", "css", "ui", "mfa", "otp", "jwt", "sdk", "cpu", "ttl", "utc", "smtp", "sms", "ai", "mcp", "csv", "pdf"]);
const UNITS = { ms: "ms", seconds: "s", secs: "s", bytes: "bytes", mb: "MB", kb: "KB", percent: "%" };

/** ``started_at`` → "Started", ``request_id`` → "Request ID", ``userAgent`` → "User agent", ``duration_ms`` → "Duration". */
export function labelOf(key) {
  const words = String(key).replace(/([a-z0-9])([A-Z])/g, "$1 $2").split(/[\s_.-]+/).filter(Boolean).map((word) => word.toLowerCase());
  if (words.length > 1 && ["at", "on"].includes(words[words.length - 1])) words.pop();
  if (words.length > 1 && UNITS[words[words.length - 1]]) words.pop();
  if (words.length === 0) return String(key);
  const text = words.map((word) => (UPPER.has(word) ? word.toUpperCase() : word)).join(" ");
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** The unit a field name ends in (``duration_ms`` → "ms"), or "". */
export function unitOf(key) {
  const last = String(key).split(/[_.-]+/).pop().toLowerCase();
  return UNITS[last] || "";
}

const ISO = /^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:?\d{2})?$/;

/**
 * What kind of value this is, for choosing how to show it: "empty" (null, "", [] or {}), "yes-no", "number", "date", "link",
 * "code" (an id, a path, a token: one unbroken word with digits or symbols), "text", "long" (several lines or over 120
 * characters), "list" (an array of plain values), "records" (an array holding objects) or "record" (an object).
 */
export function kindOf(value) {
  if (value === null || value === undefined || value === "") return "empty";
  if (typeof value === "boolean") return "yes-no";
  if (typeof value === "number" || typeof value === "bigint") return "number";
  if (typeof value === "string") {
    if (ISO.test(value) && !Number.isNaN(Date.parse(value))) return "date";
    if (/^https?:\/\/\S+$/.test(value)) return "link";
    if (value.includes("\n") || value.length > 120) return "long";
    if (!/\s/.test(value) && /[\d_/:.@-]/.test(value) && value.length > 3) return "code";
    return "text";
  }
  if (Array.isArray(value)) {
    if (value.length === 0) return "empty";
    return value.some((item) => item !== null && typeof item === "object") ? "records" : "list";
  }
  if (typeof value === "object") return Object.keys(value).length === 0 ? "empty" : "record";
  return "text";
}

/** A date as "10 Nov 2026, 14:03:22" in the reader's own time zone. */
export function dateText(value) {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return String(value);
  return date.toLocaleString(undefined, { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

/** The fields of a record in reading order: plain values first, then longer text, then nested records and lists of them. */
export function orderedEntries(record, hide = []) {
  const rank = { record: 2, records: 2, long: 1 };
  return Object.entries(record)
    .filter(([key, value]) => !hide.includes(key) && value !== undefined)
    .map(([key, value], index) => ({ key, value, index, weight: rank[kindOf(value)] || 0 }))
    .sort((a, b) => a.weight - b.weight || a.index - b.index)
    .map(({ key, value }) => [key, value]);
}
