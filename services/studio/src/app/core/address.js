// Where a project's Studio lives: /<org>/<project>/<section>, e.g. /acme/shop/tables. A project is one environment, so there is no
// environment in the address. Studio's own pages talk in the same addresses; these functions are the one place that joins them to the project's. This is plain JavaScript with no imports because the dev server,
// the dashboard's router and Studio's page all read it.

/** First segments that belong to the dashboard, so ``/<first>/<second>`` there is not a project (``/auth/callback``, ...). */
const DASHBOARD_ROOTS = new Set([
  "docs", "orgs", "invite", "pricing", "privacy", "terms", "acceptable-use", "security",
  "login", "signup", "forgot", "reset", "verify", "auth", "assets", "src", "node_modules", "favicon.svg",
  "oauth", "v1", "connect", "claim", ".well-known",
]);
/** Second segments that belong to an organization's dashboard pages, so ``/<org>/<second>`` there is not a project. */
const ORGANIZATION_PAGES = new Set(["projects", "marketplace", "settings", "account", "upgrade", "team", "plans", "billing", "activity"]);

/** ``{ org, slug }`` when *pathname* is a project's Studio, otherwise ``null``. */
export function projectAddress(pathname) {
  const [org, slug] = String(pathname || "").split("/").filter(Boolean);
  if (!org || !slug || DASHBOARD_ROOTS.has(org) || ORGANIZATION_PAGES.has(slug)) return null;
  return { org, slug };
}

/** The part of a browser address after ``/<org>/<project>`` is Studio's own address (``/tables``): a project is one environment, so there is nothing between. */
export function toStudio(rest) {
  const parts = String(rest || "").split("/").filter(Boolean);
  return parts.length ? `/${parts.join("/")}` : "/";
}

/** Studio's own address → the browser's, under *base* (``/acme/shop``). A query or hash is carried along. */
export function toBrowser(base, to) {
  const target = String(to || "/");
  const cut = target.search(/[?#]/);
  const path = cut < 0 ? target : target.slice(0, cut);
  const tail = cut < 0 ? "" : target.slice(cut);
  return path === "/" || path === "" ? `${base || "/"}${tail}` : `${base}${path}${tail}`;
}
