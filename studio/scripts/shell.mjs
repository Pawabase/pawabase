// After the build: take out of the page shell any stylesheet or preload link whose file the build did not write. The prerender reads the
// server build's file names, and a few differ from the client's (the styles still arrive with the app's own code), so those links would only 404.
import { existsSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";

const client = join(process.argv[2] || "dist", "client");
const shell = join(client, "_shell.html");
const html = readFileSync(shell, "utf8");
let removed = 0;
const clean = html.replace(/<link\b[^>]*\bhref="(\/assets\/[^"]+)"[^>]*\/?>/g, (tag, href) => {
  if (existsSync(join(client, href))) return tag;
  removed += 1;
  return "";
});
writeFileSync(shell, clean);
console.log(`shell: removed ${removed} link(s) to files that are not in the build`);
