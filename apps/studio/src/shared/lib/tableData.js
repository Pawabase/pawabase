// Sorting and CSV for Table, kept free of the page so they can be tested on their own.

/** The comparable value of a cell: a column's own `sort(row)`, else the field named by its `key`. */
export function sortValue(column, row) {
  const value = column.sort ? column.sort(row) : row[column.key];
  if (value == null) return null;
  return typeof value === "string" ? value.toLowerCase() : value;
}

export function sortRows(rows, column, direction) {
  const factor = direction === "desc" ? -1 : 1;
  return [...rows].sort((a, b) => {
    const x = sortValue(column, a), y = sortValue(column, b);
    if (x == null && y == null) return 0;
    if (x == null) return 1; // empty cells go last in either direction
    if (y == null) return -1;
    return (x < y ? -1 : x > y ? 1 : 0) * factor;
  });
}

export const sortable = (c) => c.sort !== false && Boolean(typeof c.sort === "function" || (c.key && !c.render) || c.sortable);

/** What a cell writes to a CSV: a column's own `csv(row)`, else its raw field. Text a spreadsheet could run as a formula is defused. */
export function csvCell(column, row) {
  const raw = column.csv ? column.csv(row) : row[column.key];
  let text = raw == null ? "" : typeof raw === "object" ? JSON.stringify(raw) : String(raw);
  if (/^[=+\-@\t\r]/.test(text)) text = `'${text}`;
  return /[",\n]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text;
}

/** The CSV text for `rows`: one header line from the column labels, then a line per row. Only columns with a `key` or `csv` are written. */
export function buildCsv(columns, rows) {
  const cols = columns.filter((c) => c.key || c.csv);
  return [cols.map((c) => csvCell({ csv: () => c.label }, {})).join(","), ...rows.map((row) => cols.map((c) => csvCell(c, row)).join(","))].join("\n");
}
