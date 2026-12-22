import { createRouter } from "@tanstack/react-router";
import { connectRouter } from "@/app/core/nav";
import { routeTree } from "./routeTree.gen";

export function getRouter() {
  const router = createRouter({
    routeTree,
    scrollRestoration: false, // each page puts itself at the top (StudioFrame)
    defaultPreload: false,
    defaultPendingMs: Number.POSITIVE_INFINITY, // the old page stays up while the next loads; the studio layout shows the progress strip
  });

  if (typeof window !== "undefined") {
    connectRouter(router);
    // Pages that keep their state in `?section=` or the hash read window.location; tell them when a visit changes it.
    let hash = window.location.hash;
    router.subscribe("onResolved", () => {
      window.dispatchEvent(new Event("locationchange"));
      if (window.location.hash !== hash) {
        hash = window.location.hash;
        window.dispatchEvent(new Event("hashchange"));
      }
    });
  }
  return router;
}

declare module "@tanstack/react-router" {
  interface Register {
    router: ReturnType<typeof getRouter>;
  }
  interface StaticDataRouteOption {
    /** The Studio section a page belongs to (``tables``, ``users``): what the sidebar highlights. */
    section?: string;
    /** For the definition pages, the kind of definition they edit. */
    kind?: string;
  }
}
