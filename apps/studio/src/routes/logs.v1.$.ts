import { createFileRoute } from "@tanstack/react-router";
import { getRequestIP } from "@tanstack/react-start/server";
import { config } from "@/server/config.server";
import { forward } from "@/server/forward.server";

/** Studio's reads of the logs, handed to the services inside the instance. */
export const Route = createFileRoute("/logs/v1/$")({
  server: { handlers: { ANY: ({ request }) => forward(config(), request, getRequestIP()) } },
});
