/*
 * A live list of requests: which rows are new since the last look, so they can flash in as they arrive.
 */

/** A row's identity: its request id, or when and where it was made. */
export const rowKey = (row) => row.request_id || `${row.started_at}${row.method}${row.path}`;

/**
 * The keys of the rows that were not in the list last time. Before there was a last time (`seen` is null) nothing is new, so the
 * first load does not flash the whole list.
 */
export function freshKeys(seen, rows) {
  if (!seen) return new Set();
  return new Set(rows.map(rowKey).filter((key) => !seen.has(key)));
}
