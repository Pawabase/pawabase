import { createFileRoute } from "@tanstack/react-router";
import { json } from "@/server/http.server";

/** GET /healthz: liveness, for the container's health check. */
export const Route = createFileRoute("/healthz")({
  server: { handlers: { GET: () => json({ status: "ok", service: "studio" }) } },
});
