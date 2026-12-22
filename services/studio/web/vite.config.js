import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";
import { defineConfig } from "vite";

/** Studio is a single-page app: every address serves index.html (the host's nginx does the same). */
export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: { port: 3100, host: "127.0.0.1", proxy: process.env.VITE_API_PROXY ? { "/auth/v1": process.env.VITE_API_PROXY, "/rest/v1": process.env.VITE_API_PROXY, "/v1": process.env.VITE_API_PROXY } : undefined },
  appType: "spa",
});
