import { createFileRoute, redirect } from "@tanstack/react-router";

/** An old address, sent on to where the page lives now. */
export const Route = createFileRoute("/_studio/webhook-deliveries")({
  beforeLoad: () => {
    throw redirect({ href: "/functions?view=webhooks" });
  },
});
