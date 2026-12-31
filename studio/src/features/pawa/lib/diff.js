// The lines that changed between two texts, for a small view of what Pawa would change.
const MOST = 2000;

/** `[" " | "-" | "+", line]` for each line. Past MOST lines it does not look for what stayed inside the changed middle. */
export function lines(before, after) {
  const a = before ? before.replace(/\n$/, "").split("\n") : [];
  const b = after ? after.replace(/\n$/, "").split("\n") : [];
  let start = 0;
  while (start < a.length && start < b.length && a[start] === b[start]) start++;
  let end = 0;
  while (end < a.length - start && end < b.length - start && a[a.length - 1 - end] === b[b.length - 1 - end]) end++;
  const x = a.slice(start, a.length - end);
  const y = b.slice(start, b.length - end);
  const out = a.slice(0, start).map((line) => [" ", line]);
  if (x.length > MOST || y.length > MOST) {
    out.push(...x.map((line) => ["-", line]), ...y.map((line) => ["+", line]));
  } else {
    const same = Array.from({ length: x.length + 1 }, () => new Uint16Array(y.length + 1));
    for (let i = x.length - 1; i >= 0; i--) for (let j = y.length - 1; j >= 0; j--) same[i][j] = x[i] === y[j] ? same[i + 1][j + 1] + 1 : Math.max(same[i + 1][j], same[i][j + 1]);
    let i = 0;
    let j = 0;
    while (i < x.length || j < y.length) {
      if (i < x.length && j < y.length && x[i] === y[j]) { out.push([" ", x[i]]); i++; j++; }
      else if (i < x.length && (j >= y.length || same[i + 1][j] >= same[i][j + 1])) out.push(["-", x[i++]]);
      else out.push(["+", y[j++]]);
    }
  }
  out.push(...a.slice(a.length - end).map((line) => [" ", line]));
  return out;
}

/** Only what changed, with `around` lines beside it; a gap is `["…", how many]`. */
export function folded(all, around = 3) {
  const near = new Uint8Array(all.length);
  all.forEach(([sign], i) => { if (sign !== " ") near.fill(1, Math.max(0, i - around), i + around + 1); });
  const out = [];
  let gap = 0;
  all.forEach((line, i) => {
    if (near[i]) {
      if (gap) out.push(["…", gap]);
      gap = 0;
      out.push(line);
    } else gap++;
  });
  if (gap && out.length) out.push(["…", gap]);
  return out;
}

export const counted = (all) => ({ added: all.filter(([s]) => s === "+").length, removed: all.filter(([s]) => s === "-").length });
