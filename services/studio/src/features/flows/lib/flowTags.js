/** Tags on flows: tidying what was typed, listing the tags in use, and the search box plus tag filter on the Flows page. */

/** What a typed tag is stored as: trimmed, lower-case, spaces as dashes, at most 32 characters. */
export const tidyTag = (text) => String(text || "").trim().toLowerCase().replace(/\s+/g, "-").slice(0, 32);

/** Add a typed tag (or several, separated by commas) to a list: no blanks, no duplicates, at most 20. */
export function addTags(tags, typed) {
  const added = String(typed || "").split(",").map(tidyTag).filter(Boolean);
  return [...new Set([...(tags || []), ...added])].slice(0, 20);
}

/** Every tag in use, most used first, with how many flows carry it. */
export function tagCounts(flows) {
  const counts = new Map();
  for (const flow of flows || []) for (const tag of flow.tags || []) counts.set(tag, (counts.get(tag) || 0) + 1);
  return [...counts].map(([tag, count]) => ({ tag, count })).sort((a, b) => b.count - a.count || a.tag.localeCompare(b.tag));
}

/** The flows matching the search text (name, description, tags, triggers) and carrying every chosen tag. */
export function filterFlows(flows, query, chosen = []) {
  const words = String(query || "").toLowerCase().split(/\s+/).filter(Boolean);
  return (flows || []).filter((flow) => {
    const tags = flow.tags || [];
    if (!chosen.every((tag) => tags.includes(tag))) return false;
    const haystack = [flow.name, flow.description, ...tags].join(" ").toLowerCase();
    return words.every((word) => haystack.includes(word));
  });
}
