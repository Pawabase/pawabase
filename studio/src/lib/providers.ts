export const PROVIDERS: Record<string, string> = { google: "Google", github: "GitHub", apple: "Apple", microsoft: "Microsoft", discord: "Discord" };
export const providerName = (name: string) => PROVIDERS[name] ?? (name === "email" || name === "password" ? "Email" : name);
const METHODS: Record<string, string> = { password: "Password", magic_link: "Email link", magic: "Email link", email_code: "Email code", email_verification: "Email link", recovery: "Reset link", passkey: "Passkey", anonymous: "Guest", account: "Account", admin: "Studio" };
export const methodName = (name: string) => METHODS[name] ?? providerName(name.replace(/^oauth:/, ""));
/** How someone can get in, in words. */
export const waysIn = (user: { has_password?: boolean; identities?: { provider: string }[] }) => [...(user.has_password ? ["Password"] : []), ...new Set((user.identities ?? []).map((one) => providerName(one.provider)))].join(", ") || "–";
/** What a line of someone's history is about. */
export const KINDS: Record<string, string> = {
  sign_in: "Sign-in", sign_out: "Sign-out", session_ended: "Session ended", password_changed: "Password changed", email_changed: "Email changed", mfa: "Second step", mfa_asked: "Second step asked", mfa_enabled: "Second step on", mfa_disabled: "Second step off",
  passkey_added: "Passkey added", passkey_removed: "Passkey removed", identity_linked: "Account linked", identity_unlinked: "Account unlinked",
};
export const sayKind = (kind: string) => KINDS[kind] ?? kind.replaceAll("_", " ").replace(/^./, (c) => c.toUpperCase());
