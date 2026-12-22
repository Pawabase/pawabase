/**
 * The seam between Studio and whatever hosts it. Studio never imports Cloud code: it talks to a project through this adapter,
 * and asks the project what it offers (`/studio/v1/capabilities`) before showing a page.
 *
 *   adapter = { baseUrl, getToken, navigate }
 *     baseUrl   the project's URL (https://<project>.pawabase.com, or "" when Studio is served by the instance itself)
 *     getToken  () => Promise<string|null>  a short-lived token for this project: Cloud-signed when hosted, operator login when self-hosted
 *     navigate  (path) => void              how the host moves between pages
 */
import { createContext, createElement, useContext, useEffect, useState } from "react";

const AdapterContext = createContext(null);
export const AdapterProvider = ({ adapter, children }) => createElement(AdapterContext.Provider, { value: adapter }, children);
export const useAdapter = () => useContext(AdapterContext);

/** A page that exists only when the project reports the feature (organizations, billing, backups, … are Cloud-only). */
const OPEN = { mode: "self-hosted", features: {} };

export function useCapabilities(adapter = useAdapter()) {
  const [caps, setCaps] = useState(null);
  useEffect(() => {
    if (!adapter) return;
    let live = true;
    fetch(`${adapter.baseUrl || ""}/studio/v1/capabilities`)
      .then((r) => (r.ok ? r.json() : OPEN))
      .catch(() => OPEN)
      .then((c) => live && setCaps(c));
    return () => { live = false; };
  }, [adapter?.baseUrl]);
  return {
    ready: caps != null,
    mode: caps?.mode,
    has: (feature) => Boolean(caps?.features?.[feature]),
    caps,
  };
}
