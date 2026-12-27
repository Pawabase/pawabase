// Asks the browser for passkeys. The options come from `begin` and `ask` on the server.

const bytes = (text) =>
  Uint8Array.from(atob(text.replace(/-/g, "+").replace(/_/g, "/")), (c) => c.charCodeAt(0));

const text = (buffer) =>
  btoa(Array.from(new Uint8Array(buffer), (byte) => String.fromCharCode(byte)).join(""))
    .replace(/\+/g, "-")
    .replace(/\//g, "_")
    .replace(/=+$/, "");

const known = (list = []) => list.map((one) => ({ ...one, id: bytes(one.id) }));

/** Whether this browser can do it at all. */
export const canUsePasskeys = () => typeof PublicKeyCredential === "function";

/** Whether passkeys can be offered in the field for the name (`autocomplete="username webauthn"`). */
export const canSuggestPasskeys = async () =>
  canUsePasskeys() &&
  (await PublicKeyCredential.isConditionalMediationAvailable?.()) === true;

/** Makes a passkey. Send the result to `add`. */
export async function makePasskey(options) {
  const made = await navigator.credentials.create({
    publicKey: {
      ...options,
      challenge: bytes(options.challenge),
      user: { ...options.user, id: bytes(options.user.id) },
      excludeCredentials: known(options.excludeCredentials),
    },
  });
  return {
    id: made.id,
    response: {
      clientDataJSON: text(made.response.clientDataJSON),
      attestationObject: text(made.response.attestationObject),
      transports: made.response.getTransports?.() ?? [],
    },
  };
}

/** Uses a passkey. Send the result to `check`. With `suggest`, it waits in the field for the name. */
export async function usePasskey(options, { suggest = false, signal } = {}) {
  const used = await navigator.credentials.get({
    mediation: suggest ? "conditional" : undefined,
    signal,
    publicKey: {
      ...options,
      challenge: bytes(options.challenge),
      allowCredentials: known(options.allowCredentials),
    },
  });
  const { clientDataJSON, authenticatorData, signature, userHandle } = used.response;
  return {
    id: used.id,
    response: {
      clientDataJSON: text(clientDataJSON),
      authenticatorData: text(authenticatorData),
      signature: text(signature),
      userHandle: userHandle ? text(userHandle) : null,
    },
  };
}
