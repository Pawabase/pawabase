import { Link } from "@/app/core/nav";
import { envHref } from "@/app/shell/Layout";
import { Badge, Loading } from "@/shared/components/ui";
import { AuthSaveBar, SettingsPanel, duration, useAuthConfig } from "@/features/users/auth/shared";

const STEPS = { auto: "Auto", single: "One page", two: "Two steps" };
const REQUIRE = { off: "Optional", encourage: "Encouraged", required: "Required" };

function SettingLink({ env, section, label, description }) {
  return (
    <Link href={`${envHref(env, "users")}?section=${section}`} className="block rounded-sm p-[10px_12px] no-underline! border border-line hover:bg-hover">
      <b className="block text-ui text-fg">{label}</b>
      <span className="mt-0.5 block text-ui-sm text-muted">{description}</span>
    </Link>
  );
}

function State({ label, on, text }) {
  return (
    <div className="flex items-center justify-between gap-3">
      <span className="text-ui text-muted">{label}</span>
      {text !== undefined ? <b className="text-ui">{text}</b> : <Badge tone={on ? "green" : ""}>{on ? "On" : "Off"}</Badge>}
    </div>
  );
}

function Change({ env, section }) {
  return <Link href={`${envHref(env, "users")}?section=${section}`} className="text-ui-sm">Change</Link>;
}

/** The whole authentication journey at a glance. Every setting here is edited on the screen that owns it; this page only reports and points. */
export default function Flow({ env }) {
  const config = useAuthConfig(env);
  const { value } = config;
  const form = value.signup_form || {};
  const providers = Object.values(value.providers || {}).filter((provider) => provider?.enabled !== false).length;
  const mfaRequire = value.directory?.mfa?.require || "off";

  return (
    <Loading state={config.state}>
      {() => (
        <div className="mx-auto flex w-full max-w-[720px] flex-col gap-3 px-4 pb-24 pt-6 max-phone:px-3">
          <AuthSaveBar config={config} />
          <SettingsPanel icon="users" title="Registration" description="Who may join, and what must happen before their first sign-in." config={config} actions={<Change env={env} section="signin" />}>
            <State label="Self-registration" on={value.signup_enabled} />
            <State label="Verify email before sign-in" on={value.require_email_verification} />
            <State label="Guest sign-in" on={!!value.anonymous_enabled} />
            <State label="Sign-up form" text={STEPS[form.steps] || STEPS.auto} />
          </SettingsPanel>

          <SettingsPanel icon="keys" title="First factor" description="The ways a person proves who they are when they sign in." config={config} actions={<Change env={env} section="signin" />}>
            <State label="Email and password" text="Always on" />
            <State label="Email sign-in link" on={!!value.magic_link_enabled} />
            <State label="Email one-time code" on={!!value.email_code_enabled} />
            <State label="Passkeys" on={!!value.passkeys_enabled} text={value.passkeys_enabled && value.passkey_rp_id ? `On · ${value.passkey_rp_id}` : undefined} />
            <State label="Social and company providers" text={providers ? `${providers} configured` : "None"} />
          </SettingsPanel>

          <SettingsPanel icon="policies" title="Second factor" description="An extra step after the first factor." config={config} actions={<Change env={env} section="mfa" />}>
            <State label="Two-step verification" on={!!value.mfa_enabled} />
            {value.mfa_enabled && <State label="Requirement" text={REQUIRE[mfaRequire] || mfaRequire} />}
          </SettingsPanel>

          <SettingsPanel icon="clock" title="Sessions" description="How long people stay signed in, and how many devices may stay active." config={config} actions={<Change env={env} section="sessions" />}>
            <State label="Access token lifetime" text={duration(value.access_ttl)} />
            <State label="Refresh token lifetime" text={duration(value.refresh_ttl)} />
            <State label="Sessions per user" text={value.max_sessions ? String(value.max_sessions) : "Unlimited"} />
          </SettingsPanel>

          <SettingsPanel icon="settings" title="Detailed controls" description="Open the specialized screens when this flow needs stricter rules." config={config}>
            <div className="flex flex-col gap-2">
              <SettingLink env={env} section="restrictions" label="Sign-up restrictions" description="Allow or block email domains." />
              <SettingLink env={env} section="passwords" label="Password policy" description="Strength, reuse, expiry and breach checks." />
              <SettingLink env={env} section="protection" label="Attack protection" description="Lock accounts after repeated failures." />
            </div>
          </SettingsPanel>
        </div>
      )}
    </Loading>
  );
}
