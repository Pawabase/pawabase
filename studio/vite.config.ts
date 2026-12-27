import { fileURLToPath } from "node:url";
import tailwindcss from "@tailwindcss/vite";
import { tanstackStart } from "@tanstack/react-start/plugin/vite";
import viteReact from "@vitejs/plugin-react";
import { defineConfig } from "vite";

/** `npm run build:cloud`: Studio as Pawabase Cloud serves it, under /<org>/<project>/. Cloud signs people in and hands out the project's token. */
const cloud = process.env.STUDIO_TARGET === "cloud";

/** Studio is a signed-in app that draws in the browser: plain files, which Pawabase itself hands out and answers. */
export default defineConfig({
  define: { __STUDIO_CLOUD__: JSON.stringify(cloud) },
  ...(cloud ? { build: { outDir: "dist-cloud" } } : {}),
  resolve: { alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) } },
  server: {
    port: 3100,
    host: "127.0.0.1",
    proxy: Object.fromEntries(["/studio", "/logs/v1", "/config.json", "/session", "/rest/v1", "/auth/v1", "/storage/v1", "/functions/v1", "/realtime/v1", "/webhooks/v1"].map((path) => [path, { target: process.env.API || "http://localhost:18600", ws: true }])),
  },
  plugins: [
    tanstackStart({ srcDirectory: "src", spa: { enabled: true } }), // before react()
    viteReact(),
    tailwindcss(),
  ],
});
