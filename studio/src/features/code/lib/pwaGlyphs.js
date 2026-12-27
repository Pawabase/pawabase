// Small line marks for what a piece of .pwa code is. Drawn as plain SVG so the editor and the
// page around it use the same ones.

const SHAPES = {
  resource: "M4 5h16v14H4zM4 10h16M10 10v9",
  schema: "M8 3H6a2 2 0 0 0-2 2v4l-2 3 2 3v4a2 2 0 0 0 2 2h2M16 3h2a2 2 0 0 1 2 2v4l2 3-2 3v4a2 2 0 0 1-2 2h-2",
  policy: "M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6zM9 12l2 2 4-4",
  event: "M13 3L5 14h6l-1 7 8-11h-6z",
  bucket: "M3 7h6l2 2h10v10H3z",
  mail: "M3 6h18v12H3zM3 7l9 7 9-7",
  user: "M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM4 20c1-4 4-5 8-5s7 1 8 5",
  secret: "M6 11h12v9H6zM9 11V8a3 3 0 0 1 6 0v3",
  settings: "M4 7h10M18 7h2M4 17h4M12 17h8M16 5v4M10 15v4",
  chart: "M4 20V4M4 20h16M8 16v-5M12 16V8M16 16v-7",
  send: "M21 3L10 14M21 3l-7 18-4-7-7-4z",
  file: "M6 3h8l5 5v13H6zM14 3v5h5",
  step: "M12 16a4 4 0 1 0 0-8 4 4 0 0 0 0 8z",
};

const KINDS = {
  resource: "resource", schema: "schema", policy: "policy", event: "event",
  bucket: "bucket", mail_template: "mail", mail_kit: "mail", role: "user",
  org_role: "user", org_permission: "user", machine: "user", auth: "user", secret: "secret", settings: "settings",
  project: "file", variable: "settings", seed: "resource",
  realtime_channel: "send", status_page: "chart", alarm: "chart", dashboard: "chart", step: "step",
};

export const kindGlyph = (kind) => KINDS[kind] || "step";

export function glyphSvg(name, size = 14) {
  return `<svg viewBox="0 0 24 24" width="${size}" height="${size}" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${SHAPES[name] || SHAPES.step}"/></svg>`;
}
