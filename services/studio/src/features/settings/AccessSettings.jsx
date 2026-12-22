// Who may call this environment's API from where, and the switch that puts it into maintenance.

import { Link } from "@/app/core/nav";
import { Alert, Card, Field, Loading, Switch, TagInput } from "@/shared/components/ui";
import { envHref } from "@/app/shell/Layout";
import { EnvSaveBar, useEnvSettings } from "@/features/settings/envSettings";

const BLANK_MAINTENANCE = { enabled: false, message: "", retry_after: 300, allow_secret_keys: true };

export default function AccessSettings({ env }) {
  const editor = useEnvSettings(env);
  const { draft, set } = editor;
  const maintenance = { ...BLANK_MAINTENANCE, ...(draft.maintenance || {}) };
  const setMaintenance = (values) => set({ maintenance: { ...maintenance, ...values } });
  return (
    <Loading state={editor.state}>
      {() => !editor.ready ? null : (
        <div className="flex flex-col gap-5">
          <EnvSaveBar editor={editor} />
          <Card icon="keys" title="Who can call your API" description="Applies within about 30 seconds.">
            <div className="flex flex-col gap-3">
              <Field label="Websites allowed to call it" hint="Sites that may use a publishable key from JavaScript, like https://app.example.com. Leave empty to allow any site."><TagInput value={draft.cors_origins || []} onChange={(v) => set({ cors_origins: v })} placeholder="https://app.example.com" /></Field>
              <Field label="Servers allowed to use secret keys" hint="When set, secret keys only work from these addresses or ranges. Publishable keys are not affected. Leave empty to allow any address."><TagInput value={draft.ip_allowlist || []} onChange={(v) => set({ ip_allowlist: v })} placeholder="203.0.113.7 or 10.0.0.0/8" /></Field>
              {(draft.ip_allowlist || []).length > 0 && <Alert tone="warn">Make sure your own servers are on the list before saving. Secret-key requests from anywhere else get 403 until you change it. Studio is not affected.</Alert>}
              <p className="text-ui-sm leading-normal text-muted">Limits for one key (expiry, routes, addresses) are set on <Link href={`${envHref(env, "settings")}?section=keys`} className="border-0 bg-transparent p-0 text-ui-sm whitespace-nowrap text-brand-fg hover:underline">API keys</Link>.</p>
            </div>
          </Card>
          <Card icon="clock" title="Maintenance mode" description="Tell your users you are working on things, without taking anything down.">
            <div className="flex flex-col gap-3">
              <Switch checked={maintenance.enabled} onChange={(v) => setMaintenance({ enabled: v })} label="Maintenance mode" hint="Your API answers “try again shortly” (503) instead of reaching your data." />
              {maintenance.enabled && <Alert tone="warn">Maintenance mode is on. Your users cannot reach your API.</Alert>}
              <Field label="Message" hint="What your users' apps receive."><input maxLength={300} value={maintenance.message} onChange={(e) => setMaintenance({ message: e.target.value })} placeholder="We are upgrading and will be back shortly." /></Field>
              <Field label="Ask them to retry after (seconds)" hint="Well-behaved apps wait this long before trying again."><input type="number" min={1} max={86400} value={maintenance.retry_after} onChange={(e) => setMaintenance({ retry_after: Math.min(86400, Math.max(1, Number(e.target.value) || 300)) })} /></Field>
              <Switch checked={maintenance.allow_secret_keys} onChange={(v) => setMaintenance({ allow_secret_keys: v })} label="Keep your servers working" hint="Requests with a secret key still go through, so your scripts and back office keep running." />
            </div>
          </Card>
        </div>
      )}
    </Loading>
  );
}
