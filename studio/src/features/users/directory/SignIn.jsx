import { Field, Loading, Segmented, Switch } from "@/shared/components/ui";
import { AuthSaveBar, SettingsPanel, useAuthConfig } from "@/features/users/auth/shared";

const IDENTIFIERS = [["email", "Email"], ["username", "Username"], ["phone", "Phone number"]];
const DEFAULT_FORM = { sign_in_with: ["email"], attributes: {}, custom: [], locked: [], claims: [], steps: "auto" };

/** How people register and which identifiers they sign in with. */
export default function SignIn({ env }) {
  const config = useAuthConfig(env);
  const { value, set } = config;
  const form = { ...DEFAULT_FORM, ...(value.signup_form || {}) };
  const setForm = (values) => set({ signup_form: { ...form, ...values } });
  const identifiers = form.sign_in_with || ["email"];
  const toggle = (key) => {
    if (key === "email") return;
    const next = identifiers.includes(key) ? identifiers.filter((i) => i !== key) : [...identifiers, key];
    setForm({ sign_in_with: IDENTIFIERS.map(([k]) => k).filter((k) => k === "email" || next.includes(k)) });
  };
  return (
    <Loading state={config.state}>
      {() => (
        <div className="mx-auto flex w-full max-w-[720px] flex-col gap-3 px-4 pb-24 pt-6 max-phone:px-3">
          <AuthSaveBar config={config} />
          <SettingsPanel icon="keys" title="Ways to sign in" description="What people can use on your sign-in page. A password always works; switch on the others you want to offer." config={config}>
            <Switch checked={!!value.magic_link_enabled} onChange={(v) => set({ magic_link_enabled: v })} label="Sign-in link" hint="Offer “email me a link” on the sign-in page." />
            <Switch checked={!!value.email_code_enabled} onChange={(v) => set({ email_code_enabled: v })} label="Email code" hint="Offer “email me a code”: six digits to type. It works where links do not, such as in-app browsers and mail previews." />
            <Switch checked={!!value.passkeys_enabled} onChange={(v) => set({ passkeys_enabled: v })} label="Passkeys" hint="Sign in with a fingerprint, face or device PIN, with no password. People add a passkey once they are signed in." />
            {value.passkeys_enabled && (
              <Field label="Passkey domain" optional hint={value.site_url || value.passkey_rp_id ? "Defaults to the domain of your site address. Set it only to share passkeys across subdomains." : "A passkey belongs to one domain. Set your site address under Domains first, or name the domain here."}>
                <input value={value.passkey_rp_id || ""} onChange={(e) => set({ passkey_rp_id: e.target.value.trim().toLowerCase() })} placeholder="example.com" />
              </Field>
            )}
            <Switch checked={!!value.anonymous_enabled} onChange={(v) => set({ anonymous_enabled: v })} label="Guest sign-in" hint="Let someone start with no details and become a real account later. A guest nobody has used for 30 days is removed." />
          </SettingsPanel>

          <SettingsPanel icon="enter" title="Sign in with" description="Which identifiers a person can type on the sign-in page. Email is always collected, because verification and recovery go there." config={config}>
            <div className="flex flex-col gap-3 [&.sm]:gap-1.5 [&.lg]:gap-5">
              {IDENTIFIERS.map(([key, label]) => (
                <label key={key} className="cursor-pointer [&_input]:size-3.5 [&_input]:accent-brand [label&]:flex [label&]:items-center [label&]:gap-2 [label&]:text-fg [label&]:text-ui">
                  <input type="checkbox" checked={identifiers.includes(key)} disabled={key === "email"} onChange={() => toggle(key)} />
                  <span>{label}{key === "email" ? " (always)" : ""}</span>
                </label>
              ))}
              <p className="text-xs font-book text-muted leading-[1.45]" style={{ margin: 0 }}>A username or phone number you allow for sign-in becomes required at sign-up and must be unique.</p>
            </div>
          </SettingsPanel>

          <SettingsPanel icon="users" title="Registration" config={config}>
            <Switch checked={value.signup_enabled} onChange={(v) => set({ signup_enabled: v })} label="Self-registration" hint="Anyone may create an account. Turn off to create people yourself or by invitation." />
            <Switch checked={value.require_email_verification} onChange={(v) => set({ require_email_verification: v })} label="Verify email before sign-in" hint="A new account must open the link in its confirmation email first." />
            <Field label="Sign-up form layout" hint="Two steps puts the account on the first screen and the rest on the second. Auto does that when more than two details are asked.">
              <Segmented options={[["auto", "Auto"], ["single", "One page"], ["two", "Two steps"]]} value={form.steps} onChange={(v) => setForm({ steps: v })} />
            </Field>
          </SettingsPanel>
        </div>
      )}
    </Loading>
  );
}
