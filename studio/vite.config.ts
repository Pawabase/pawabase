import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

/** Where `npm run dev` finds a running Pawabase. */
const server = process.env.PAWABASE_URL ?? "http://127.0.0.1:8000";
const parts = ["/auth", "/control", "/rest", "/functions", "/webhooks", "/realtime", "/storage", "/status"];

export default defineConfig(async ({ command, mode }) => {
  const mocked = command === "serve" && mode === "mock";
  return {
    base: "/studio/",
    plugins: [react(), tailwindcss(), ...(mocked ? [(await import("./mock/plugin.ts")).mock()] : [])],
    resolve: { alias: { "@": new URL("./src", import.meta.url).pathname } },
    build: { target: "es2023", sourcemap: false, chunkSizeWarningLimit: 700 },
    server: { port: mocked ? 4401 : 4400, host: "127.0.0.1", strictPort: true, proxy: mocked ? undefined : Object.fromEntries(parts.map((path) => [path, { target: server, ws: path === "/realtime" }])) },
  };
});
