import { useEffect } from "react";
import { envHref } from "../../components/Layout";
import { router } from "../../lib/nav";

/** Compute lives in Settings now; the old address opens it there. */
export default function Compute({ env }) {
  useEffect(() => {
    const tab = new URLSearchParams(window.location.search).get("tab");
    router.visit(`${envHref(env, "settings")}?section=compute${tab ? `&tab=${tab}` : ""}`, { replace: true });
  }, [env]);
  return null;
}
