import { Select, Badge, Button, Loading } from "@/shared/components/ui";
import { Icon } from "@/shared/components/icons";
import { Link } from "@/app/core/nav";
import { envPath, useApi } from "@/app/core/api";
import { envHref } from "@/app/shell/Layout";
import { AuthSaveBar, SettingsColumn, useAuthConfig } from "@/features/users/auth/shared";

// Every message the sign-in system sends, grouped by where a person meets it.
const GROUPS = [
  {
    title: "Signing up and signing in",
    messages: [
      ["verify", "Confirm your email", "Right after sign-up, when email confirmation is on.", "mail"],
      ["magic", "Sign-in link", "When someone asks for a link instead of typing a password.", "link"],
      ["email_code", "Sign-in code", "When someone asks for a code to type instead of a link.", "keys"],
    ],
  },
  {
    title: "Passwords and security",
    messages: [
      ["recovery", "Reset your password", "When someone says they forgot their password.", "refresh"],
      ["password_changed", "Password changed", "After a password is changed, as a safety notice.", "secrets"],
      ["mfa_code", "Verification code", "The code for a two-step sign-in sent by email.", "keys"],
      ["new_device", "New sign-in", "When an account is signed in to from a device it has not used.", "terminal"],
    ],
  },
  {
    title: "Account and team",
    messages: [
      ["email_change", "Confirm a new address", "When someone changes the email on their account.", "mail"],
      ["invite", "Invitation", "When a person is invited to an organization.", "send"],
    ],
  },
];

/** Which message uses Pawabase's own wording, and which uses one of the project's mail templates. */
export default function EmailTemplates({ env }) {
  const config = useAuthConfig(env);
  const templates = useApi(`${envPath(env)}/mail-templates`);
  const published = (templates.data?.data || []).filter((t) => (t.status || "published") !== "draft" || t.html || t.text);
  const emails = config.value.emails || {};
  const chosen = (kind) => emails[kind]?.template || "";
  const choose = (kind, name) => {
    const { template: _drop, ...rest } = emails[kind] || {};
    config.set({ emails: { ...emails, [kind]: name ? { ...rest, template: name } : rest } });
  };
  const custom = GROUPS.flatMap((g) => g.messages).filter(([kind]) => chosen(kind)).length;

  return (
    <Loading state={config.state}>
      {() => (
        <SettingsColumn config={config}>
          <div className="flex items-center gap-3 rounded-card border border-line-strong bg-surface px-3.5 py-3 text-ui text-muted [&>svg]:flex-none [&>svg]:text-muted [&_p]:flex-1 [&_p]:leading-normal [&_b]:text-fg">
            <Icon name="mail" size={16} />
            <p>
              {published.length
                ? <>Each message uses Pawabase's own wording unless you pick one of your <b>{published.length}</b> published mail template{published.length === 1 ? "" : "s"}. {custom > 0 && <>{custom} use{custom === 1 ? "s" : ""} your own.</>}</>
                : <>Every message uses Pawabase's own wording. To change one, make a template in Mail and publish it; it will appear here.</>}
            </p>
            <Link href={envHref(env, "mail")}><Button size="sm">{published.length ? "Open Mail" : "Make a template"}</Button></Link>
          </div>

          {GROUPS.map((group) => (
            <section key={group.title} className="mt-3 flex flex-col gap-2 [&_h3]:mx-0.5 [&_h3]:text-xs [&_h3]:font-semibold [&_h3]:tracking-normal [&_h3]:text-muted">
              <h3>{group.title}</h3>
              <div className="overflow-hidden rounded-card border border-line-strong bg-surface">
                {group.messages.map(([kind, label, sentWhen, icon]) => {
                  const name = chosen(kind);
                  const missing = name && !published.some((t) => t.name === name);
                  return (
                    <div key={kind} className="grid grid-cols-[32px_minmax(0,1fr)_220px] items-center gap-3.5 px-inset py-3.5 max-phone:grid-cols-[32px_minmax(0,1fr)] [&+&]:border-t [&+&]:border-line">
                      <span className="grid size-8 place-items-center rounded-control border border-line bg-sunken text-muted"><Icon name={icon} size={16} /></span>
                      <div className="min-w-0 [&_p]:mt-[3px] [&_p]:text-ui-sm [&_p]:leading-[1.45] [&_p]:text-muted">
                        <div className="flex flex-wrap items-center gap-2 [&_b]:text-body [&_b]:font-semibold"><b>{label}</b>{missing ? <Badge tone="red">Template missing, using default</Badge> : name ? <Badge tone="brand">Your template</Badge> : <Badge>Default</Badge>}</div>
                        <p>{sentWhen}</p>
                      </div>
                      <div className="min-w-0 max-phone:col-start-2">
                        <Select value={name} onChange={(e) => choose(kind, e.target.value)} aria-label={`Template for ${label}`} menuWidth={240}>
                          <option value="">Pawabase default</option>
                          {published.map((t) => <option key={t.name} value={t.name}>{t.name}</option>)}
                          {missing && <option value={name}>{name} (not found)</option>}
                        </Select>
                      </div>
                    </div>
                  );
                })}
              </div>
            </section>
          ))}
        </SettingsColumn>
      )}
    </Loading>
  );
}
