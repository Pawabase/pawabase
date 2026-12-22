import type { ReactNode } from "react";
import { HeadContent, Outlet, Scripts, createRootRoute } from "@tanstack/react-router";
import { QueryClientProvider } from "@tanstack/react-query";
import "@fontsource-variable/geist";
import "@fontsource-variable/geist-mono";
import "@xyflow/react/dist/style.css";
import appCss from "@/styles/index.css?url";
import { queryClient } from "@/app/core/query";
import { useEffect } from "react";
import { applyTheme } from "@/app/core/theme";
import { ToastProvider } from "@/shared/components/ui";

/** Runs before the first paint, so a dark Studio never flashes light. */
const THEME = `try{var t=localStorage.getItem("pb_theme");document.documentElement.setAttribute("data-theme",t==="dark"?"dark":"light")}catch(e){document.documentElement.setAttribute("data-theme","light")}`;

export const Route = createRootRoute({
  head: () => ({
    meta: [{ charSet: "utf-8" }, { name: "viewport", content: "width=device-width, initial-scale=1" }, { name: "theme-color", content: "#121316" }, { title: "Pawabase Studio" }],
    links: [
      { rel: "stylesheet", href: appCss },
      { rel: "icon", href: "/favicon.svg?v=3" },
      { rel: "alternate icon", href: "/favicon.ico?v=3" },
      { rel: "apple-touch-icon", href: "/apple-touch-icon.png" },
    ],
    scripts: [{ children: THEME }],
    styles: [{ children: "html,body{margin:0;height:100%;background:#121316}" }],
  }),
  shellComponent: Document,
  component: Root,
});

function Root() {
  useEffect(() => { applyTheme(); }, []);
  return (
    <QueryClientProvider client={queryClient}>
      <ToastProvider>
        <Outlet />
      </ToastProvider>
    </QueryClientProvider>
  );
}

function Document({ children }: { children: ReactNode }) {
  return (
    <html lang="en">
      <head>
        <HeadContent />
      </head>
      <body>
        {children}
        <Scripts />
      </body>
    </html>
  );
}
