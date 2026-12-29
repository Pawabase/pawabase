import { useState } from "react";
import { Card, SaveBar, useAction } from "@/shared/components/ui";
import { envPath, patch, useApi } from "@/app/core/api";

export const AUTH = { service: "auth" };

// Every field Akountz's AuthConfig reads. A page that edits some of them still sends the whole block, so nothing is dropped.
export const AUTH_DEFAULTS = {
  signup_enabled: true,
  require_email_verification: false,
  password_policy: "basic",
  password_min_length: 8,
  access_ttl: 900,
  refresh_ttl: 30 * 24 * 3600,
  magic_link_enabled: true,
  email_code_enabled: false,
  anonymous_enabled: false,
  passkeys_enabled: false,
  passkey_rp_id: "",
  mfa_enabled: true,
  site_url: "",
  redirect_urls: [],
  providers: {},
  default_roles: [],
  emails: {},
  lockout_threshold: null,
  lockout_minutes: null,
  allowed_email_domains: [],
  blocked_email_domains: [],
  max_sessions: 0,
  token_profiles: [],
  signup_form: { sign_in_with: ["email"], attributes: {}, custom: [], steps: "auto" },
  password_rules: {},
  directory: {},
  legal: {},
};

/** The environment's auth settings with a draft on top: change some fields, then save the whole block. */
export function useAuthConfig(env) {
  const state = useApi(envPath(env, "/settings"));
  const [draft, setDraft] = useState(undefined);
  const [run, busy] = useAction();
  const saved = { ...AUTH_DEFAULTS, ...(state.data?.auth || {}) };
  const value = { ...saved, ...(draft || {}) };
  const set = (values) => setDraft((current) => ({ ...(current || {}), ...values }));
  const save = async () => {
    if (await run(() => patch(envPath(env, "/settings"), { auth: value }), "Saved")) { state.reload(); setDraft(undefined); }
  };
  return { state, value, set, dirty: draft !== undefined, count: draft === undefined ? 0 : Math.max(1, Object.keys(draft).length), save, busy, discard: () => setDraft(undefined) };
}

/** The page's single Save for an auth config (see useAuthConfig): floats at the bottom center once a field changed. */
export function AuthSaveBar({ config, ...props }) {
  return <SaveBar count={config.count} busy={config.busy || !config.state.data} onSave={config.save} onDiscard={config.discard} saveLabel="Save changes" {...props} />;
}

/** A settings card for a page that edits part of the auth configuration. The page shows one Save bar for all its cards (SettingsColumn config={config}). */
export function SettingsPanel({ title, description, icon, actions, children }) {
  return (
    <Card icon={icon} title={title} description={description} actions={actions}>
      <div className="flex flex-col gap-3 [&.sm]:gap-1.5 [&.lg]:gap-5">{children}</div>
    </Card>
  );
}

/** The standard layout for settings screens: one compact centered column with even gaps and top padding. */
export function SettingsColumn({ children, className = "", config }) {
  return <div className={`flex flex-col gap-4 mx-auto flex w-full max-w-[720px] flex-col gap-3 px-4 pb-24 pt-6 max-phone:px-3 ${className}`}>{config && <AuthSaveBar config={config} />}{children}</div>;
}

/** "15 minutes", "30 days": a length of time for people. */
export function duration(seconds) {
  const s = Number(seconds) || 0;
  if (s % 86400 === 0 && s >= 86400) return `${s / 86400} day${s / 86400 === 1 ? "" : "s"}`;
  if (s % 3600 === 0 && s >= 3600) return `${s / 3600} hour${s / 3600 === 1 ? "" : "s"}`;
  if (s % 60 === 0 && s >= 60) return `${s / 60} minute${s / 60 === 1 ? "" : "s"}`;
  return `${s} second${s === 1 ? "" : "s"}`;
}

/** A readable device from a user-agent string. */
export function device(agent) {
  if (!agent) return "Unknown device";
  const browser = /Edg\//.test(agent) ? "Edge" : /Firefox\//.test(agent) ? "Firefox" : /Chrome\//.test(agent) ? "Chrome" : /Safari\//.test(agent) ? "Safari" : /curl\//.test(agent) ? "curl" : /python|httpx|requests/i.test(agent) ? "Script" : null;
  const system = /Windows/.test(agent) ? "Windows" : /Android/.test(agent) ? "Android" : /iPhone|iPad/.test(agent) ? "iOS" : /Mac OS X/.test(agent) ? "macOS" : /Linux/.test(agent) ? "Linux" : null;
  return [browser, system].filter(Boolean).join(" on ") || agent.slice(0, 40);
}

/** Two letters for an avatar. */
export const initials = (text) => (text || "?").replace(/@.*/, "").split(/[\s._-]+/).filter(Boolean).slice(0, 2).map((part) => part[0]).join("").toUpperCase() || "?";

export function Avatar({ text, src, size = 32 }) {
  if (src) return <img src={src} alt="" className="inline-block shrink-0 rounded-full object-cover border border-line-strong" style={{ width: size, height: size }} />;
  return <span className="user-avatar inline-grid place-items-center shrink-0 rounded-full bg-sunken border border-line-strong text-fg font-bold tracking-[0.02em]" style={{ width: size, height: size, fontSize: Math.round(size * 0.38) }}>{initials(text)}</span>;
}

export const DIRECTORY_DEFAULTS = {
  passwords: { max_length: 128, min_unique: 0, history: 0, max_age_days: 0, forbid_personal: false, breach_check: false },
  recovery: { enabled: true, link_minutes: 60, revoke_sessions: true, notify_change: true },
  mfa: { totp: true, email: false, backup_codes: true, backup_code_count: 10, email_code_minutes: 10, require: "off", grace_days: 0 },
  devices: { track: true, notify_new: false, remember_days: 0, max_per_user: 0 },
  api_keys: { enabled: false, max_per_user: 10, max_days: 365, scoped: true },
  avatars: { enabled: true, bucket: "avatars", max_kb: 2048 },
  machines: { enabled: false, max_machines: 25, max_keys_per_machine: 5, max_days: 365, token_minutes: 15 },
  claims: { mode: "listed" },
  organizations: { create: true, max_per_user: 0, custom_roles: true, max_custom_roles: 20, domains: true },
};

/** One directory policy section, and a setter that changes some of its fields. */
export function useSection(config, name) {
  const current = { ...DIRECTORY_DEFAULTS[name], ...((config.value.directory || {})[name] || {}) };
  const set = (values) => config.set({ directory: { ...(config.value.directory || {}), [name]: { ...current, ...values } } });
  return [current, set];
}
