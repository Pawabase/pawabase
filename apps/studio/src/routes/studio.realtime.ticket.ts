import { createFileRoute } from "@tanstack/react-router";
import { getRequestIP } from "@tanstack/react-start/server";
import { config } from "@/server/config.server";
import { forward } from "@/server/forward.server";

/** The realtime console's single-use ticket, handed to the services inside the instance. */
export const Route = createFileRoute("/studio/realtime/ticket")({
  server: { handlers: { ANY: ({ request }) => forward(config(), request, getRequestIP()) } },
});
