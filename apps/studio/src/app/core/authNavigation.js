// Users & auth, grouped the way the page's tabs are: one sidebar link, then these groups on the page.
// Users & auth: thirteen sidebar entries in five sections. Each entry is a page whose underline tabs are its items. An item
// with a fourth element is its own page (the route name), so its tab takes you there.
export const AUTH_GROUPS = [
  { section: "People", title: "Users", items: [
    ["users", "Users", "users"], ["orgs", "Organizations", "org"], ["invitations", "Invitations", "send"], ["roles", "Roles", "policies"],
  ] },
  { section: "Sign-in", title: "Authentication", items: [
    ["flow", "Authentication flow", "flows"], ["signin", "Sign-in & registration", "enter"],
  ] },
  { section: "Sign-in", title: "Social providers", items: [
    ["providers", "Social providers", "external"], ["oauth", "OAuth servers", "link"],
  ] },
  { section: "Sign-in", title: "Enterprise sign-in", items: [
    ["sso", "Enterprise sign-in", "enter", "sso"],
  ] },
  { section: "Sign-in", title: "Email templates", items: [
    ["emails", "Email templates", "mail-templates"],
  ] },
  { section: "Sign-in", title: "Attributes", items: [
    ["attributes", "Attributes", "braces"],
  ] },
  { section: "Security", title: "Passwords", items: [
    ["passwords", "Password policy", "secrets"], ["recovery", "Account recovery", "refresh"],
  ] },
  { section: "Security", title: "Multi-factor", items: [
    ["mfa", "Multi-factor", "keys"],
  ] },
  { section: "Security", title: "Attack protection", items: [
    ["protection", "Attack protection", "policies"], ["captcha", "Bot protection", "policies", "captcha"],
  ] },
  { section: "Security", title: "Restrictions & domains", items: [
    ["restrictions", "Restrictions", "audit"], ["domains", "Domains", "link"],
  ] },
  { section: "Security", title: "Sessions & devices", items: [
    ["sessions", "Sessions", "clock"], ["devices", "Devices", "terminal"],
  ] },
  { section: "Developers", title: "Access", items: [
    ["token-profiles", "Token profiles", "keys"], ["apikeys", "User API keys", "keys"], ["machines", "Machines & agents", "terminal"], ["webhooks", "Auth webhooks", "webhooks"],
  ] },
  { section: "Records", title: "Activity", items: [
    ["events", "Sign-in activity", "events"], ["privacy", "Data requests", "audit"], ["transfer", "Import & export", "upload"],
  ] },
];

/**
 * Pages of Users & auth that are their own sidebar link, in the dropdown beside the groups, instead of a tab on the Users page.
 * Each is its own Studio section (``page``), so it has its own address.
 */
export const AUTH_PAGES = [
  { key: "sso", label: "Enterprise sign-in", page: "sso" },
  { key: "captcha", label: "Bot protection", page: "captcha" },
];
