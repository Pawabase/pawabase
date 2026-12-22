import { useEffect } from "react";
import { envHref } from "../../components/Layout";
import { router } from "../../lib/nav";
import { movedAddress } from "../../lib/sidebarSections";

/** Activity became Traffic and Logs. An old address, and the section after its ``#``, is sent on to where it is now. */
export default function Activity({ env }) {
  useEffect(() => {
    const key = window.location.hash.replace("#", "");
    const request = new URLSearchParams(window.location.search).get("request");
    if (request) router.visit(`${envHref(env, "logs")}?request=${encodeURIComponent(request)}`);
    else if (key === "errors" || key === "issues") router.visit(`${envHref(env, "logs")}?q=level:error`);
    else router.visit(movedAddress(key, (page) => envHref(env, page)) || envHref(env, "traffic"));
  }, [env]);
  return null;
}
