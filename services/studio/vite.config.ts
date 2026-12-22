import { fileURLToPath } from "node:url";
import tailwindcss from "@tailwindcss/vite";
import { tanstackStart } from "@tanstack/react-start/plugin/vite";
import viteReact from "@vitejs/plugin-react";
import { nitro } from "nitro/vite";
import { defineConfig } from "vite";

/**
 * Studio is a signed-in app: every page draws in the browser, after the operator signs in. The server's own work is small (the page shell,
 * `/session`, `/config.json`, `/healthz`), so server rendering is off (`defaultSsr: false` in `src/start.ts`).
 */
export default defineConfig({
  resolve: { alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) } },
  server: {
    port: 3100,
    host: "127.0.0.1",
    proxy: process.env.VITE_API_PROXY ? { "/auth/v1": process.env.VITE_API_PROXY, "/rest/v1": process.env.VITE_API_PROXY, "/v1": process.env.VITE_API_PROXY } : undefined,
  },
  plugins: [
    tanstackStart({ srcDirectory: "src" }), // before react()
    nitro({
      preset: "node-server",
      compressPublicAssets: true,
      routeRules: {
        "/**": { headers: { "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY", "Referrer-Policy": "same-origin", "Permissions-Policy": "camera=(), microphone=(), geolocation=()" } },
      },
    }),
    viteReact(),
    tailwindcss(),
  ],
});
