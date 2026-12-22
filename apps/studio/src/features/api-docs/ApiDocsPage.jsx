// The old "API docs" address: its settings now live in the API reference's Publish panel, so this sends you there, on the same section.

import { useEffect } from "react";
import Layout, { envHref } from "@/app/shell/Layout";
import { router } from "@/app/core/nav";
import { currentSection } from "@/app/core/sidebarSections";

export default function ApiDocs({ env }) {
  useEffect(() => {
    const section = currentSection("api-docs") || "general";
    router.visit(`${envHref(env, "explorer")}?publish=${encodeURIComponent(section)}`);
  }, [env]);
  return <Layout title="API reference" full />;
}
