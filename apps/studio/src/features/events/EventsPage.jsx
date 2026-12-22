import { useEffect } from "react";
import { router } from "@/app/core/nav";
import { Spinner } from "@/shared/components/ui";

// Events have their own page and flow runs with Flows. Old links and bookmarks land here and are sent on.
const TARGET = { events: "subscriptions", graph: "subscriptions?section=map", runs: "flows?section=runs", mail: "mail?section=activity" };

export default function Events({ env }) {
  useEffect(() => {
    const section = new URLSearchParams(window.location.search).get("section");
    router.visit(`/${TARGET[section] || TARGET.events}`);
  }, [env]);
  return <div className="px-4 py-9 text-center text-ui text-muted"><Spinner /></div>;
}
