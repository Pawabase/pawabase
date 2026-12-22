import { createStart } from "@tanstack/react-start";

/** Studio is a signed-in app: every page draws in the browser, after the operator signs in. The server's own work is small (the page shell and its
 *  routes: `/session`, `/config.json`, `/healthz`), so server rendering is off for the pages. */
export const startInstance = createStart(() => ({ defaultSsr: false }));
