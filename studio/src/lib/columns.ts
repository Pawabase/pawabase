import type { Column, Table } from "@/api/tables";
import type { Choice } from "@/ui/fields";

export const TYPES: Choice[] = [
  { value: "text", label: "Text" }, { value: "integer", label: "Whole number" }, { value: "bigint", label: "Large whole number" }, { value: "numeric", label: "Decimal", hint: "Exact, for money" }, { value: "double precision", label: "Decimal, approximate" },
  { value: "boolean", label: "Yes or no" }, { value: "timestamp with time zone", label: "Date and time" }, { value: "date", label: "Date" }, { value: "uuid", label: "Id (uuid)" }, { value: "jsonb", label: "JSON" }, { value: "text[]", label: "List of text" },
];
const SHORT: Record<string, string> = { "timestamp with time zone": "timestamptz", "timestamp without time zone": "timestamp", "character varying": "varchar", "double precision": "float" };
export const typeName = (type: string) => SHORT[type] ?? type;
export type Look = "text" | "number" | "boolean" | "time" | "date" | "json" | "other";
export function look(type: string): Look {
  if (type.endsWith("[]") || type === "jsonb" || type === "json") return "json";
  const base = type.split("(")[0]!.trim();
  if (base === "boolean") return "boolean";
  if (["smallint", "integer", "bigint", "numeric", "real", "double precision"].includes(base)) return "number";
  if (base === "date") return "date";
  return base.startsWith("timestamp") ? "time" : base === "text" || base.startsWith("character") || base === "citext" ? "text" : "other";
}
/** What was typed into a field, as the server wants it. Throws a sentence when it cannot be. */
export function readInput(text: string, column: Column): unknown {
  const kind = look(column.type);
  if (text === "" && (kind !== "text" || column.nullable)) return null;
  if (kind === "boolean") return text === "true";
  // decimals stay text: a number would lose digits
  if (kind === "number") { if (!Number.isFinite(Number(text))) throw new Error(`${column.name} needs a number.`); return Number.isSafeInteger(Number(text)) ? Number(text) : text; }
  if (kind === "time") { const at = new Date(text); if (Number.isNaN(at.getTime())) throw new Error(`${column.name} needs a date and time.`); return at.toISOString(); }
  if (kind === "json") { try { return JSON.parse(text) as unknown; } catch { throw new Error(`${column.name} is not valid JSON.`); } }
  return text;
}
/** A value as its field shows it. */
export function writeInput(value: unknown, column: Column): string {
  if (value === null || value === undefined) return "";
  if (look(column.type) === "time") { const at = new Date(String(value)); return Number.isNaN(at.getTime()) ? "" : new Date(at.getTime() - at.getTimezoneOffset() * 60_000).toISOString().slice(0, 19); }
  return typeof value === "object" ? JSON.stringify(value, null, 2) : String(value);
}
export const editable = (table: Table, column: Column) => !column.generated && column.name !== table.primary_key;
