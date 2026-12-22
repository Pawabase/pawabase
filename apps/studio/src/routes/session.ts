import { createFileRoute } from "@tanstack/react-router";
import { getRequestIP } from "@tanstack/react-start/server";
import { canSignIn, config } from "@/server/config.server";
import { Failures, SESSION_SECONDS, samePassword, signSession } from "@/server/session.server";
import { apiUrlFor, json } from "@/server/http.server";

const failures = new Failures();

/** POST /session {"password"} → a ten-minute service-role key for the operator, signed with the instance's own key pair. */
export const Route = createFileRoute("/session")({
  server: {
    handlers: {
      POST: async ({ request }) => {
        const c = config();
        if (!canSignIn(c)) return json({ error: "not_configured", message: "This instance has no operator sign-in (STUDIO_EDGE_SEED and STUDIO_ADMIN_TOKEN)." }, 503);
        const ip = request.headers.get("x-forwarded-for")?.split(",")[0]?.trim() || getRequestIP() || "unknown";
        if (failures.blocked(ip)) return json({ error: "slow_down", message: "Too many attempts. Wait a minute." }, 429, { "Retry-After": "60" });
        let given = "";
        try {
          const text = await request.text();
          if (text.length <= 4096) given = String(JSON.parse(text)?.password ?? "");
        } catch {
          /* an unreadable body is a wrong password */
        }
        if (!samePassword(given, c.password)) {
          failures.add(ip);
          return json({ error: "wrong_password", message: "That password is not right." }, 401);
        }
        return json({ token: signSession(c), expires_in: SESSION_SECONDS, api_url: apiUrlFor(c, request), project: { name: c.project } });
      },
    },
  },
});
