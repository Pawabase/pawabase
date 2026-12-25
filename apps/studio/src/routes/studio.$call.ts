import { createFileRoute } from "@tanstack/react-router";
import { getRequestIP } from "@tanstack/react-start/server";
import { config } from "@/server/config.server";
import { forward } from "@/server/forward.server";

/** What Studio opens with (/studio/session) and the status lights (/studio/status), handed to the services inside the instance. */
export const Route = createFileRoute("/studio/$call")({
  server: { handlers: { ANY: ({ request }) => forward(config(), request, getRequestIP()) } },
});
