/** Who may call a function: what the server calls it, its name here, and what it means. */
export const ACCESS = [
  ["key", "Your apps", "Any call with one of this project's keys."],
  ["user", "Signed-in users", "Only someone signed in to your app. The code gets who they are."],
  ["public", "Anyone", "No key needed, so other services can call it. Check who is calling in the code."],
];

/** The variables *source* reads: `env.NAME`, `env["NAME"]`, and those taken out with `const { NAME } = env`. */
export function variablesIn(source) {
  const found = [...source.matchAll(/\benv(?:\?)?\.([A-Z][A-Z0-9_]*)\b|\benv\[["']([A-Z][A-Z0-9_]*)["']\]/g)].map((m) => m[1] || m[2]);
  for (const [, names] of source.matchAll(/\{([^{}]*)\}\s*=\s*env\b/g)) found.push(...(names.match(/\b[A-Z][A-Z0-9_]*\b(?=\s*(?:[,:=]|$))/g) || []));
  return [...new Set(found)].filter((name) => !name.startsWith("PAWABASE_")).sort();
}
