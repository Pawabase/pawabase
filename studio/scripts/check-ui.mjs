#!/usr/bin/env node
/**
 * UI standards check. Counts style-rule violations per file and compares against scripts/ui-baseline.json:
 * existing debt may shrink, new debt fails. `node scripts/check-ui.mjs --update` rewrites the baseline.
 */
import { readdirSync, readFileSync, writeFileSync, existsSync, statSync } from "node:fs";
import { join, relative } from "node:path";

const ROOT = new URL("../src/", import.meta.url).pathname;
const BASE = new URL("./ui-baseline.json", import.meta.url).pathname;

const RULES = {
  "font-size": { re: /\btext-\[[0-9.]+(px|rem)\]/g, fix: "use a type token: text-3xs … text-hero (see DESIGN.md)" },
  radius: { re: /\brounded-\[[0-9.]+px\]/g, fix: "use rounded-hair / chip / control / card / lg / xl" },
  shadow: { re: /\bshadow-\[/g, fix: "use a shadow token" },
  "raw-colour": { re: /(#[0-9a-fA-F]{6}\b|\brgba?\()/g, fix: "use a colour token (bg-surface, text-muted, …)", skip: (f) => f === "app/shell/tour/Pictures.jsx" /* drawn art: its own palette, the website's */ },
  "raw-button": { re: /<button[\s>]/g, fix: "use <Button> or <IconButton> from src/ui", skip: (f) => f.startsWith("ui/") },
  "raw-table": { re: /<table[\s>]/g, fix: "use <Table> from src/ui", skip: (f) => f.startsWith("ui/") },
  "font-weight": { re: /\bfont-\[[0-9]+\]/g, fix: "use font-book / medium-plus / semibold-plus / bold-plus" },
};

function* walk(dir) {
  for (const name of readdirSync(dir)) {
    const p = join(dir, name);
    if (statSync(p).isDirectory()) yield* walk(p);
    else if (/\.(jsx?|tsx?)$/.test(name)) yield p;
  }
}

const found = {};
for (const file of walk(ROOT)) {
  const rel = relative(ROOT, file);
  const src = readFileSync(file, "utf8");
  for (const [rule, { re, skip }] of Object.entries(RULES)) {
    if (skip?.(rel)) continue;
    const n = (src.match(re) || []).length;
    if (n) (found[rel] ||= {})[rule] = n;
  }
}

if (process.argv.includes("--update")) {
  writeFileSync(BASE, JSON.stringify(found, null, 2) + "\n");
  console.log("baseline updated");
  process.exit(0);
}

const base = existsSync(BASE) ? JSON.parse(readFileSync(BASE, "utf8")) : {};
let bad = 0, total = 0, debt = 0;
for (const [file, rules] of Object.entries(found)) {
  for (const [rule, n] of Object.entries(rules)) {
    total += n;
    const allowed = base[file]?.[rule] ?? 0;
    debt += Math.min(n, allowed);
    if (n > allowed) {
      bad += n - allowed;
      console.error(`${file}: ${n - allowed} new ${rule} (${RULES[rule].fix})`);
    }
  }
}
console.log(`ui check: ${total} violations, ${debt} in baseline, ${bad} new`);
process.exit(bad ? 1 : 0);
