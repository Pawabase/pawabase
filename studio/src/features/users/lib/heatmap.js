// The cells of a GitHub-style activity grid: whole weeks, Sunday first, ending with the week that holds `today`.

const DAY = 86400000;
const iso = (date) => date.toISOString().slice(0, 10);

/** Weeks of `{ date, count, failed, level, future }` cells, counting the `metric` key of each day (`total` by default).
 *  `level` is 0 (nothing) to 4 (the busiest days). */
export function heatmapWeeks(days = {}, weeks = 53, today = new Date(), metric = "total") {
  const end = new Date(Date.UTC(today.getUTCFullYear(), today.getUTCMonth(), today.getUTCDate()));
  const start = new Date(end.getTime() - end.getUTCDay() * DAY - (weeks - 1) * 7 * DAY);
  const max = Math.max(0, ...Object.values(days).map((d) => d[metric] || 0));
  const level = (count) => (count === 0 ? 0 : max <= 4 ? Math.min(4, count) : Math.min(4, Math.ceil((count / max) * 4)));
  const out = [];
  for (let w = 0; w < weeks; w += 1) {
    const column = [];
    for (let d = 0; d < 7; d += 1) {
      const date = new Date(start.getTime() + (w * 7 + d) * DAY);
      const key = iso(date);
      const found = days[key] || {};
      const count = found[metric] || 0;
      column.push({ date: key, count, failed: metric === "total" || metric === "request" ? found.failed || 0 : 0, level: level(count), future: date > end });
    }
    out.push(column);
  }
  return out;
}

/** Where each month's name goes: the first week column that starts in that month. */
export function monthLabels(columns) {
  const names = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  const labels = [];
  let last = -1;
  columns.forEach((column, index) => {
    const month = Number(column[0].date.slice(5, 7)) - 1;
    if (month !== last && (index === 0 || column[0].date.slice(8) <= "07")) {
      if (!labels.length || index - labels[labels.length - 1].index >= 3) labels.push({ index, name: names[month] });
      last = month;
    }
  });
  return labels;
}

/** The longest run of consecutive active days, and the run that ends today (or yesterday). */
export function streaks(columns) {
  const cells = columns.flat().filter((c) => !c.future);
  let best = 0, run = 0;
  for (const c of cells) {
    run = c.count > 0 ? run + 1 : 0;
    best = Math.max(best, run);
  }
  let current = 0;
  for (let i = cells.length - 1; i >= 0; i -= 1) {
    if (cells[i].count > 0) current += 1;
    else if (i === cells.length - 1) continue; // today may not be over yet
    else break;
  }
  return { best, current };
}
