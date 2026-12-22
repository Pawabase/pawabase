// A search is text the log service understands: words and field:value. The filter bar shows it as menus and removable tags, and writes it back.

const TERM = /(-?)(?:([a-z_]+):)?(?:"([^"]*)"|(\S+))/g;
const quote = (v) => (/\s/.test(v) ? `"${v}"` : v);

/** Take a search apart: ``{ menus: { status: "5xx" }, tags: ["country:NG"], words: "orders" }``. *fields* are the ones that have a menu. */
export function parse(text, fields) {
  const menus = {}, tags = [], words = [];
  for (const [, minus, name, quoted, bare] of (text || "").matchAll(TERM)) {
    const value = quoted ?? bare;
    if (!name) words.push(`${minus}${quote(value)}`);
    else if (!minus && fields.includes(name) && !menus[name]) menus[name] = value;
    else tags.push(`${minus}${name}:${quote(value)}`);
  }
  return { menus, tags, words: words.join(" ") };
}

export const build = ({ menus, tags, words }) => [...Object.entries(menus).filter(([, v]) => v).map(([k, v]) => `${k}:${quote(v)}`), ...tags, words.trim()].filter(Boolean).join(" ");
