import { createFileRoute } from "@tanstack/react-router";
import { config } from "@/server/config.server";
import { apiUrlFor, json } from "@/server/http.server";

/** GET /config.json: what the app needs to open itself (mode, project, the API's address). */
export const Route = createFileRoute("/config.json")({
  server: { handlers: { GET: ({ request }) => json({ mode: "self-hosted", project: config().project, apiUrl: apiUrlFor(config(), request) }) } },
});
