export const zone = Intl.DateTimeFormat().resolvedOptions().timeZone;
export const zones = ["UTC", ...Intl.supportedValuesOf("timeZone").filter((name) => name !== "UTC")];
export const DAYS = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];

/** A schedule in words: "Every 15 minutes", "Mondays at 08:00". */
export function saySchedule({ cron, every }: { cron?: string | null; every?: string | null }): string {
  if (every) { const [, n, unit] = /^(\d+)\s*([smhd])/.exec(every) ?? []; const word = { s: "second", m: "minute", h: "hour", d: "day" }[unit ?? ""]; return word ? (n === "1" ? `Every ${word}` : `Every ${n} ${word}s`) : `Every ${every}`; }
  const found = /^(\d{1,2}) (\d{1,2}|\*) (\d{1,2}|\*) \* (\d|\*|1-5)$/.exec(cron ?? "");
  if (!found) return cron ?? "";
  const [, minute, hour, date, day] = found as unknown as string[];
  if (hour === "*") return date === "*" && day === "*" ? `Every hour at :${minute!.padStart(2, "0")}` : cron!;
  const at = `${hour!.padStart(2, "0")}:${minute!.padStart(2, "0")}`;
  if (date !== "*") return day === "*" ? `On day ${date} of each month at ${at}` : cron!;
  return day === "*" ? `Every day at ${at}` : day === "1-5" ? `Weekdays at ${at}` : `${DAYS[Number(day) % 7]}s at ${at}`;
}
