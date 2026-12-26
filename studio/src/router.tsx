import { createRootRoute, createRoute, createRouter, lazyRouteComponent } from "@tanstack/react-router";
import type { ComponentType } from "react";
import { Failed, NotFound, Shell } from "./shell/Shell";
import { Loading } from "./ui/layout";

type Module = () => Promise<{ default: ComponentType }>;
const root = createRootRoute({ component: Shell, notFoundComponent: NotFound });
/** Each page is fetched when it is first opened. */
const page = <Path extends string>(path: Path, load: Module) => createRoute({ getParentRoute: () => root, path, component: lazyRouteComponent(load) });

const routes = root.addChildren([
  page("/", () => import("./pages/overview")),
  page("/tables", () => import("./pages/tables")),
  page("/tables/$table", () => import("./pages/tables/table")),
  page("/sql", () => import("./pages/sql")),
  page("/policies", () => import("./pages/policies")),
  page("/users", () => import("./pages/users")),
  page("/users/$id", () => import("./pages/users/user")),
  page("/sign-ins", () => import("./pages/users/sign-ins")),
  page("/roles", () => import("./pages/users/roles")),
  page("/organisations", () => import("./pages/users/orgs")),
  page("/sign-in", () => import("./pages/users/settings")),
  page("/emails", () => import("./pages/users/emails")),
  page("/files", () => import("./pages/files")),
  page("/files/$bucket", () => import("./pages/files/bucket")),
  page("/functions", () => import("./pages/functions")),
  page("/functions/$name", () => import("./pages/functions/function")),
  page("/jobs", () => import("./pages/jobs")),
  page("/webhooks", () => import("./pages/webhooks")),
  page("/realtime", () => import("./pages/realtime")),
  page("/logs", () => import("./pages/logs")),
  page("/api", () => import("./pages/api")),
  page("/settings", () => import("./pages/settings")),
]);

export const router = createRouter({
  routeTree: routes, basepath: "/studio", defaultPreload: "intent", defaultPendingComponent: Loading, defaultPendingMs: 300, defaultErrorComponent: Failed,
  // plain text both ways: ?page=2, not ?page="2"
  parseSearch: (text) => Object.fromEntries(new URLSearchParams(text)),
  stringifySearch: (search) => { const text = new URLSearchParams(Object.entries(search).filter(([, v]) => v !== undefined && v !== "").map(([k, v]) => [k, String(v)])).toString(); return text && `?${text}`; },
});
declare module "@tanstack/react-router" { interface Register { router: typeof router } }
