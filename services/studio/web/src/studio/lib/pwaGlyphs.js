// Small line marks for what a piece of .pwa code is. Drawn as plain SVG so the editor and the
// page around it use the same ones.

const SHAPES = {
  flow: "M5 3h6v6H5zM13 15h6v6h-6zM8 9v5a4 4 0 0 0 4 4h1",
  resource: "M4 5h16v14H4zM4 10h16M10 10v9",
  schema: "M8 3H6a2 2 0 0 0-2 2v4l-2 3 2 3v4a2 2 0 0 0 2 2h2M16 3h2a2 2 0 0 1 2 2v4l2 3-2 3v4a2 2 0 0 1-2 2h-2",
  policy: "M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6zM9 12l2 2 4-4",
  route: "M4 12h13M13 7l5 5-5 5M4 6v12",
  event: "M13 3L5 14h6l-1 7 8-11h-6z",
  bucket: "M3 7h6l2 2h10v10H3z",
  mail: "M3 6h18v12H3zM3 7l9 7 9-7",
  schedule: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM12 7v5l3 2",
  hook: "M10 14a4 4 0 0 0 6 0l3-3a4 4 0 0 0-6-6l-1 1M14 10a4 4 0 0 0-6 0l-3 3a4 4 0 0 0 6 6l1-1",
  ai: "M12 3l2 6 6 2-6 2-2 6-2-6-6-2 6-2zM19 16l1 2 2 1-2 1-1 2-1-2-2-1 2-1z",
  user: "M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM4 20c1-4 4-5 8-5s7 1 8 5",
  secret: "M6 11h12v9H6zM9 11V8a3 3 0 0 1 6 0v3",
  settings: "M4 7h10M18 7h2M4 17h4M12 17h8M16 5v4M10 15v4",
  chart: "M4 20V4M4 20h16M8 16v-5M12 16V8M16 16v-7",
  trigger: "M7 4l13 8-13 8z",
  reply: "M9 7l-5 5 5 5M4 12h10a6 6 0 0 1 6 6",
  error: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM9 9l6 6M15 9l-6 6",
  branch: "M6 3v12M6 15a3 3 0 1 0 0 6 3 3 0 0 0 0-6zM18 9a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM18 9a9 9 0 0 1-9 9",
  loop: "M17 3l3 3-3 3M4 11V9a3 3 0 0 1 3-3h13M7 21l-3-3 3-3M20 13v2a3 3 0 0 1-3 3H4",
  globe: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM3 12h18M12 3c3 3 3 15 0 18M12 3c-3 3-3 15 0 18",
  send: "M21 3L10 14M21 3l-7 18-4-7-7-4z",
  cache: "M12 3l9 5-9 5-9-5zM3 13l9 5 9-5",
  transform: "M4 5h16l-6 7v6l-4 2v-8z",
  file: "M6 3h8l5 5v13H6zM14 3v5h5",
  step: "M12 16a4 4 0 1 0 0-8 4 4 0 0 0 0 8z",
};

const KINDS = {
  flow: "flow", resource: "resource", schema: "schema", policy: "policy", route: "route", event: "event",
  bucket: "bucket", mail_template: "mail", mail_kit: "mail", subscription: "event", webhook: "hook", inbound_hook: "hook",
  schedule: "schedule", role: "user",
  org_role: "user", org_permission: "user", machine: "user", auth: "user", secret: "secret", settings: "settings",
  project: "file", variable: "settings", seed: "resource",
  realtime_channel: "send", status_page: "chart", alarm: "chart", dashboard: "chart", step: "step",
};

const FAMILIES = {
  trigger: "trigger", resource: "resource", db: "resource", response: "reply", error: "error", control: "branch",
  http: "globe", mail: "mail", event: "event", queue: "send", webhook: "hook", realtime: "send", cache: "cache", storage: "bucket",
  ai: "ai", auth: "user", policy: "policy", validate: "policy", secret: "secret", crypto: "secret", transform: "transform",
  json: "schema", math: "transform", time: "schedule", flow: "flow", log: "chart", metric: "chart", util: "settings",
};

export const kindGlyph = (kind) => KINDS[kind] || "step";

export function blockGlyph(block) {
  if (block === "control.foreach" || block === "control.while" || block === "control.retry") return "loop";
  return FAMILIES[String(block).split(".")[0]] || "step";
}

export function glyphSvg(name, size = 14) {
  return `<svg viewBox="0 0 24 24" width="${size}" height="${size}" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${SHAPES[name] || SHAPES.step}"/></svg>`;
}
