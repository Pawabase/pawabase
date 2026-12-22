import { createFileRoute, redirect } from "@tanstack/react-router";

/** An old address, sent on to where the page lives now. */
export const Route = createFileRoute("/_studio/project-settings")({
  beforeLoad: ({ location }) => {
    throw redirect({ href: `/settings?section=${encodeURIComponent(new URLSearchParams(location.searchStr).get("section") || "project")}` });
  },
});
