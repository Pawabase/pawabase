/** Change from the first half of the range to the second, as a percentage; null when there is nothing to compare. */
export function trend(values) {
  const v = (values || []).map((x) => Number(x) || 0);
  if (v.length < 4) return null;
  const half = Math.floor(v.length / 2);
  const before = v.slice(0, half).reduce((a, c) => a + c, 0), after = v.slice(-half).reduce((a, c) => a + c, 0);
  if (!before) return null;
  return Math.round(((after - before) / before) * 100);
}

