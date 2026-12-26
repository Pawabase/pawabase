import "@fontsource-variable/geist";
import "@fontsource-variable/geist-mono";
import "./styles.css";
import { QueryClientProvider } from "@tanstack/react-query";
import { RouterProvider } from "@tanstack/react-router";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { client } from "./lib/query";
import { applyTheme } from "./lib/theme";
import { router } from "./router";

applyTheme();
// an old page asks for files a new version no longer has
addEventListener("vite:preloadError", () => {
  try { if (Date.now() - Number(sessionStorage.getItem("pb_reload") ?? 0) < 10_000) return; sessionStorage.setItem("pb_reload", String(Date.now())); } catch { return; }
  location.reload();
});
createRoot(document.getElementById("app")!).render(<StrictMode><QueryClientProvider client={client}><RouterProvider router={router} /></QueryClientProvider></StrictMode>);
