/** What a function writes with `console`, gathered and sent back with its answer. */

/** The most that is kept of one call, in characters. */
const MAX_LOG = 8000;

/** One thing a function logged, as text. */
function text(value) {
  if (typeof value === "string") return value;
  if (value instanceof Error) return String(value); // its stack is about the built code, not what was written
  try {
    return JSON.stringify(value) ?? String(value);
  } catch {
    return String(value);
  }
}

/**
 * Puts `console` in the hands of the call and gives back the list its lines land in.
 *
 * Each line is a pair: the level and the text. `log` and `debug` count as `info`.
 */
export function recorder() {
  const lines = [];
  let size = 0;
  for (const level of ["log", "info", "warn", "error", "debug"]) {
    console[level] = (...parts) => {
      if (size >= MAX_LOG) return;
      const line = parts
        .map(text)
        .join(" ")
        .slice(0, MAX_LOG - size);
      size += line.length;
      lines.push([level === "log" || level === "debug" ? "info" : level, line]);
    };
  }
  return lines;
}

/** Lines as a header can carry them: JSON, then base64, since a header takes no line ends. */
export const encoded = (value) =>
  btoa(String.fromCharCode(...new TextEncoder().encode(JSON.stringify(value))));
