// The last request that failed, so a support message can carry its id. Both API clients (the dashboard's and Studio's) report here.

let lastFailure = null;

/** Remember a failed request: its id (from the X-Request-Id header or the body), status and what it said. */
export function noteFailure({ status, message, requestId, path }) {
  if (!requestId && !(status >= 500 || status === 0)) return; // a refusal with nothing to look up is not worth reporting
  lastFailure = { status, message: String(message || "").slice(0, 300), requestId: requestId || null, path, at: new Date().toISOString() };
}

export const getLastFailure = () => lastFailure;

/** The request id a failed response carries. */
export function requestIdOf(response, body) {
  return response?.headers?.get?.("x-request-id") || (body && typeof body === "object" ? body.request_id || body.failure?.request_id : null) || null;
}
