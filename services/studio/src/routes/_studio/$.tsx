import { createFileRoute } from "@tanstack/react-router";
import NotFound from "@/app/errors/NotFound";

/** An address Studio has no page for. */
export const Route = createFileRoute("/_studio/$")({
  component: () => <NotFound message={`There is no Studio page at ${window.location.pathname}.`} />,
});
