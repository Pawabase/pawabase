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
/** Studio as Pawabase Cloud serves it: a static single-page app under /<org>/<project>/ (STUDIO_TARGET=cloud). There is no Studio server there;
 *  Cloud signs the person in and hands out the project's token, so the files go to nginx like the rest of the dashboard. */
const cloud = process.env.STUDIO_TARGET === "cloud";

export default defineConfig({
  define: { __STUDIO_CLOUD__: JSON.stringify(cloud) },
  ...(cloud ? { build: { outDir: "dist-cloud" } } : {}),
  resolve: { alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) } },
  server: {
    port: 3100,
    host: "127.0.0.1",
    proxy: process.env.VITE_API_PROXY ? { "/auth/v1": process.env.VITE_API_PROXY, "/rest/v1": process.env.VITE_API_PROXY, "/v1": process.env.VITE_API_PROXY } : undefined,
  },
  plugins: [
    tanstackStart({ srcDirectory: "src", ...(cloud ? { spa: { enabled: true } } : {}) }), // before react()
    ...(cloud ? [] : [nitro({
      preset: "node-server",
      compressPublicAssets: true,
      routeRules: {
        "/**": { headers: { "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY", "Referrer-Policy": "same-origin", "Permissions-Policy": "camera=(), microphone=(), geolocation=()" } },
      },
    })]),
    viteReact(),
    tailwindcss(),
  ],
});
