// The code of each environment, kept while Studio is open. Leaving the Code view and coming back
// shows it as you left it, edits included; the environment is read again only when its version moved.

import { get } from "@/app/core/api";

const workspaces = new Map(); // environment API path → { saved, buffers, revision, version, current, report, checked }
const pulling = new Map(); // environment API path → the read in progress

export const workspaceOf = (base) => workspaces.get(base) || null;

export const keepWorkspace = (base, value) => workspaces.set(base, value);

export const forgetWorkspaces = () => {
  workspaces.clear();
  pulling.clear();
};

export const hasEdits = ({ saved, buffers }) =>
  Object.keys(saved).length !== Object.keys(buffers).length || Object.keys(buffers).some((name) => buffers[name] !== saved[name]);

/** The project's definition version: the revision of its code, which changes whenever anything defined in it does. */
export const versionOf = async (base) => (await get(`${base}/code`)).revision;

/** Read the environment as code. Two views asking at once share one read. */
export function pullCode(base) {
  if (!pulling.has(base)) {
    // The revision comes with the code, so what is read and the version it is kept at always agree.
    const read = get(`${base}/code`)
      .then((code) => ({ ...code, version: code.revision }))
      .finally(() => pulling.delete(base));
    pulling.set(base, read);
  }
  return pulling.get(base);
}

// Undeployed edits live only in this tab: closing or reloading it asks first, whichever page is showing.
if (typeof window !== "undefined") {
  window.addEventListener("beforeunload", (event) => {
    if (![...workspaces.values()].some(hasEdits)) return;
    event.preventDefault();
    event.returnValue = "";
  });
}
