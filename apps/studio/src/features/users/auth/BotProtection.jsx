import { useState } from "react";
import { Alert, Badge, Button, Card, Choices, CodeBlock, CopyText, EmptyState, Field, Figure, Figures, PasswordField, Segmented, Sparkline, Table, TagInput, useAction, when } from "@/shared/components/ui";
import { api, del } from "@/app/core/api";
import { AUTH, SettingsColumn, SettingsPanel } from "@/features/users/auth/shared";

/** What the server uses when a setting is not stored (identity/captcha.py DEFAULTS). */
export const CAPTCHA_DEFAULTS = {
  mode: "off", provider: "pawabase", site_key: "", secret_key: "", recaptcha_version: "v3", min_score: 0.5, actions: {}, hostnames: [],
  fail_mode: "fallback", trusted_ips: [], clearance_minutes: 30, difficulty: 16, challenge_score: 35, block_score: 90, block_minutes: 15, window_minutes: 10,
};

const MODES = [
  ["off", "Off", "Nobody is ever checked."],
  ["adaptive", "Only when it looks like an attack", "People sign in as usual. A check appears for an address that keeps failing, tries many accounts or creates many."],
  ["always", "Every time", "Every protected request is checked first."],
];
const PROVIDERS = [
  ["pawabase", "Built in", "Nothing to set up and nothing for people to click: their browser does a short piece of work. Works in mobile apps too."],
  ["turnstile", "Cloudflare Turnstile", "Usually invisible. Needs a free Cloudflare account."],
  ["hcaptcha", "hCaptcha", "A checkbox, sometimes a picture puzzle."],
  ["recaptcha", "Google reCAPTCHA", "A score with no interaction (v3), or a checkbox (v2)."],
];
const KEYS_AT = {
  turnstile: "Cloudflare dashboard → Turnstile → your widget",
  hcaptcha: "hCaptcha dashboard → Sites, and Settings for the secret",
  recaptcha: "Google reCAPTCHA admin console → your site → Settings",
};
export const ACTIONS = [
  ["signup", "Creating an account", "Stops fake accounts in bulk."],
  ["signin", "Signing in with a password", "Stops password guessing and stolen-password lists."],
  ["magic_link", "Asking for a sign-in link", "Stops your project being used to send email to strangers."],
  ["email_code", "Asking for a sign-in code", "Stops your project being used to send email to strangers."],
  ["recover", "Asking for a password reset", "Stops reset emails being sent in bulk."],
  ["verify_resend", "Asking for the confirmation email again", "Stops confirmation emails being sent in bulk."],
  ["anonymous", "Starting a guest session", "Stops guest accounts being made in bulk."],
];
const PER_ACTION = [["inherit", "Same as above"], ["always", "Every time"], ["adaptive", "When suspicious"], ["off", "Never"]];
const FAIL_MODES = [
  ["fallback", "Use the built-in check instead", "People are still checked, without the provider. Recommended."],
  ["open", "Let people through", "Nobody is locked out, and nobody is checked until the provider is back."],
  ["closed", "Refuse until it is back", "Nothing gets through unchecked. People cannot sign in during the outage."],
];
// Two numbers the server uses, offered as one choice: the score that asks for a check, and the score that blocks.
export const SENSITIVITY = [
  ["relaxed", "Relaxed", "Waits for clear signs of abuse. Fewest checks.", 50, 96],
  ["balanced", "Balanced", "A check after a handful of failures. Recommended.", 35, 90],
  ["strict", "Strict", "A check at the first signs. More people will see one.", 20, 75],
];
const EFFORT = [[14, "Light"], [16, "Normal"], [18, "Heavy"]];

export const sensitivityOf = (c) => (SENSITIVITY.find(([, , , ask, block]) => ask === c.challenge_score && block === c.block_score) || [null])[0];
const isReference = (value) => typeof value === "string" && value.startsWith("secret://");
const number = (value, fallback) => (value === "" || Number.isNaN(Number(value)) ? fallback : Number(value));

/** The provider's keys being refused, or the provider being out of reach: said on every tab that cares. */
export function Health({ health }) {
  if (!health) return null;
  if (health.keys_rejected) return <Alert tone="danger">The provider rejected the secret key, so checks cannot be verified. Replace the key in Settings, save, then check the keys.</Alert>;
  if (!health.reachable) return <Alert tone="warn">The provider could not be reached a moment ago. Your choice for an outage is in force until it answers again.</Alert>;
  return null;
}

/** Overview and Activity say nothing while protection is off: one way forward instead. */
export function Off({ onSetUp }) {
  return (
    <EmptyState art="policies" title="Bot protection is off" action={<Button variant="primary" onClick={onSetUp}>Set it up</Button>}>
      Nothing is being checked. Turn it on in Settings, and this page shows what it catches.
    </EmptyState>
  );
}

/** Settings: everything that changes how people are checked, and nothing that is only to look at. */
export function Settings({ config, base, health }) {
  const [run, busy] = useAction();
  const [tested, setTested] = useState(null);
  const c = { ...CAPTCHA_DEFAULTS, ...(config.value.captcha || {}) };
  const set = (values) => config.set({ captcha: { ...(config.value.captcha || {}), ...values } });
  const on = c.mode !== "off";
  const hosted = c.provider !== "pawabase";
  const keySaved = isReference(c.secret_key);
  const level = sensitivityOf(c);
  const anyAdaptive = c.mode === "adaptive" || Object.values(c.actions || {}).includes("adaptive");

  const testKeys = async () => {
    const result = await run(() => api("GET", `${base}/captcha/keys`, undefined, AUTH));
    if (result) setTested(result);
  };

  return (
    <SettingsColumn config={config}>
      <Health health={on ? health : null} />
      <SettingsPanel icon="policies" title="When to check" description="A check proves a request comes from a person's browser or app, not a script.">
        <Choices label="When to check" columns={1} value={c.mode} onChange={(mode) => set({ mode })} options={MODES.map(([v, t, h]) => [v, t, h])} />
      </SettingsPanel>

      {on && (
        <SettingsPanel icon="keys" title="How to check" description="Change this at any time: people who are signed in are not affected.">
          <Choices label="How to check" columns={1} value={c.provider} onChange={(provider) => { setTested(null); set({ provider }); }} options={PROVIDERS} />
          {hosted && (
            <>
              <div className="grid gap-3.5 min-[620px]:grid-cols-2">
                <Field label="Site key" hint="Public. Your sign-in page uses it to show the check.">
                  <input value={c.site_key} onChange={(e) => set({ site_key: e.target.value })} autoComplete="off" spellCheck={false} />
                </Field>
                <Field label="Secret key" hint={keySaved ? "Saved and encrypted. Type a new one to replace it." : "Kept encrypted. It is never shown again."}>
                  <PasswordField value={keySaved ? "" : c.secret_key} placeholder={keySaved ? "Saved" : ""} onChange={(e) => set({ secret_key: e.target.value || (config.state.data?.auth?.captcha?.secret_key ?? "") })} autoComplete="new-password" />
                </Field>
              </div>
              <p className="m-0 text-ui-sm text-muted">Find both in the {KEYS_AT[c.provider]}.</p>
              {c.provider === "recaptcha" && (
                <div className="grid gap-3.5 min-[620px]:grid-cols-2">
                  <Field label="Version"><Segmented options={[["v3", "v3 (score)"], ["v2", "v2 (checkbox)"]]} value={c.recaptcha_version} onChange={(recaptcha_version) => set({ recaptcha_version })} /></Field>
                  {c.recaptcha_version === "v3" && (
                    <Field label="Lowest score to accept" hint="0 is certainly a bot, 1 certainly a person. Google suggests 0.5.">
                      <input type="number" min={0} max={1} step={0.1} value={c.min_score} onChange={(e) => set({ min_score: Math.min(1, Math.max(0, number(e.target.value, 0.5))) })} />
                    </Field>
                  )}
                </div>
              )}
              <div className="flex flex-wrap items-center gap-2.5">
                <Button size="sm" disabled={busy || config.dirty || !keySaved} onClick={testKeys}>Check the keys</Button>
                {config.dirty && <span className="text-ui-sm text-muted">Save first, then check.</span>}
                {tested && !config.dirty && <Badge tone={tested.ok ? "green" : "red"}>{tested.message}</Badge>}
              </div>
              <Field label="If the provider cannot be reached">
                <Choices label="If the provider cannot be reached" columns={1} value={c.fail_mode} onChange={(fail_mode) => set({ fail_mode })} options={FAIL_MODES} />
              </Field>
              <Field label="Your sites" optional hint="A check solved on any other site is refused. Use *.example.com for every subdomain. Empty accepts any site.">
                <TagInput value={c.hostnames} onChange={(hostnames) => set({ hostnames })} placeholder="app.example.com" />
              </Field>
            </>
          )}
          {!hosted && (
            <Field label="Effort" hint="How much work a browser does. Heavier costs a bot more, and a slow phone about a second.">
              <Segmented options={EFFORT} value={EFFORT.some(([v]) => v === c.difficulty) ? c.difficulty : 16} onChange={(difficulty) => set({ difficulty })} />
            </Field>
          )}
        </SettingsPanel>
      )}

      {on && (
        <Card icon="users" flush title="What to protect" description="Refreshing a session, a second sign-in step and your own servers are never checked.">
          <div className="divide-y divide-line">
            {ACTIONS.map(([key, label, why]) => (
              <div key={key} className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 px-inset py-3">
                <div className="min-w-0">
                  <div className="text-ui font-medium-plus text-fg">{label}</div>
                  <div className="text-ui-sm text-muted">{why}</div>
                </div>
                <select className="w-auto min-w-[168px]" aria-label={label} value={(c.actions || {})[key] || "inherit"} onChange={(e) => {
                  const actions = { ...(c.actions || {}) };
                  if (e.target.value === "inherit") delete actions[key]; else actions[key] = e.target.value;
                  set({ actions });
                }}>
                  {PER_ACTION.map(([v, t]) => <option key={v} value={v}>{t}</option>)}
                </select>
              </div>
            ))}
          </div>
        </Card>
      )}

      {on && (
        <SettingsPanel icon="audit" title="Suspicion and blocking" description="An address that keeps going after being checked is refused for a while.">
          {anyAdaptive && (
            <Field label="How quickly to become suspicious">
              <Choices label="How quickly to become suspicious" columns={1} value={level} onChange={(next) => { const row = SENSITIVITY.find(([v]) => v === next); set({ challenge_score: row[3], block_score: row[4] }); }} options={SENSITIVITY.map(([v, t, h]) => [v, t, h])} />
            </Field>
          )}
          {anyAdaptive && !level && <p className="m-0 text-ui-sm text-muted">Custom thresholds are set through the API: a check at {c.challenge_score}, a block at {c.block_score}.</p>}
          <div className="grid gap-3.5 min-[620px]:grid-cols-2">
            <Field label="Block an address for (minutes)">
              <input type="number" min={1} max={1440} value={c.block_minutes} onChange={(e) => set({ block_minutes: number(e.target.value, 15) })} />
            </Field>
            <Field label="After a passed check, do not ask again for (minutes)" hint="0 asks every time.">
              <input type="number" min={0} max={1440} value={c.clearance_minutes} onChange={(e) => set({ clearance_minutes: number(e.target.value, 30) })} />
            </Field>
          </div>
          <Field label="Addresses that are never checked" optional hint="Your office or your own servers: an address or a range, such as 203.0.113.7 or 10.0.0.0/8.">
            <TagInput value={c.trusted_ips} onChange={(trusted_ips) => set({ trusted_ips })} placeholder="203.0.113.7" />
          </Field>
        </SettingsPanel>
      )}
    </SettingsColumn>
  );
}

export const RANGES = [[24, "24 hours"], [168, "7 days"]];

/** Whether anything at all has been checked in the range: forms are checked even while auth protection is off. */
export const hasActivity = (data) => Boolean(data && Object.values(data.stats?.totals || {}).some((n) => n > 0));

/** Overview: what the checks did, in numbers. Nothing here can be changed. */
export function Overview({ data, hours, onHours }) {
  const { totals, series, by_action: byAction } = data.stats;
  const asked = totals.challenged + totals.failed;
  const range = (RANGES.find(([value]) => value === hours) || RANGES[0])[1].toLowerCase();
  return (
    <SettingsColumn>
      <Health health={data.health} />
      <Card icon="pulse" flush title={`Last ${range}`} description={data.health.counting === "shared" ? undefined : "Counted on this server only."} actions={<Segmented options={RANGES} value={hours} onChange={onHours} />}>
        <Figures>
          <Figure label="Checks asked" value={asked.toLocaleString()} />
          <Figure label="Passed" value={totals.passed.toLocaleString()} sub={totals.cleared ? `${totals.cleared.toLocaleString()} more were not asked again` : undefined} />
          <Figure label="Failed" value={totals.failed.toLocaleString()} tone={totals.failed ? "warn" : undefined} />
          <Figure label="Blocked" value={totals.blocked.toLocaleString()} tone={totals.blocked ? "bad" : undefined} />
        </Figures>
        <div className="border-t border-line px-inset pt-3 pb-2">
          <div className="mb-1 text-ui-sm text-muted">Checks asked and requests blocked, by hour</div>
          <Sparkline values={series.map((row) => row.challenged + row.failed + row.blocked)} height={56} />
        </div>
      </Card>
      <Card icon="users" flush title="By action">
        <Table
          rows={[...ACTIONS.map(([key, label]) => ({ key, label, ...byAction[key] })), ...(byAction.forms ? [{ key: "forms", label: "Your forms", ...byAction.forms }] : [])]}
          columns={[
            { label: "Action", render: (row) => row.label },
            { label: "Asked", render: (row) => <span className="tabular-nums">{(row.challenged + row.failed).toLocaleString()}</span> },
            { label: "Passed", render: (row) => <span className="tabular-nums">{row.passed.toLocaleString()}</span> },
            { label: "Failed", render: (row) => <span className="tabular-nums">{row.failed ? <Badge tone="yellow">{row.failed.toLocaleString()}</Badge> : 0}</span> },
            { label: "Blocked", render: (row) => <span className="tabular-nums">{row.blocked ? <Badge tone="red">{row.blocked.toLocaleString()}</Badge> : 0}</span> },
          ]}
        />
      </Card>
      <Forms forms={data.stats.forms} />
    </SettingsColumn>
  );
}

/** Each of the application's own forms, by the name its widget gives. */
function Forms({ forms }) {
  const rows = Object.entries(forms || {}).map(([name, counts]) => ({ name, ...counts }));
  if (!rows.length) return null;
  return (
    <Card icon="flows" flush title="Your forms" description="Forms that use the widget, by the action each one names.">
      <Table
        rows={rows}
        columns={[
          { label: "Form", render: (row) => <code>{row.name}</code> },
          { label: "Passes issued", render: (row) => <span className="tabular-nums">{row.passed.toLocaleString()}</span> },
          { label: "Failed", render: (row) => <span className="tabular-nums">{row.failed ? <Badge tone="yellow">{row.failed.toLocaleString()}</Badge> : 0}</span> },
          { label: "Blocked", render: (row) => <span className="tabular-nums">{row.blocked ? <Badge tone="red">{row.blocked.toLocaleString()}</Badge> : 0}</span> },
        ]}
      />
    </Card>
  );
}

const STEPS = [
  ["script", "Any website"],
  ["sdk", "JavaScript SDK"],
  ["auth", "Sign-in forms"],
];
const SERVERS = [["curl", "curl"], ["node", "Node"], ["python", "Python"]];

/** Copy-paste setup for the application's own forms: the widget in the page, the check on the server. */
export function Install({ gatewayUrl }) {
  const api = (gatewayUrl || "https://your-api.example.com").replace(/\/$/, "");
  const [where, setWhere] = useState("script");
  const [server, setServer] = useState("curl");
  const page = {
    script: `<script src="${api}/auth/v1/captcha/widget.js?apikey=YOUR_PUBLISHABLE_KEY" async defer></script>

<form action="/contact" method="post">
  <input name="email" type="email" required>
  <div class="pawabase-captcha" data-action="contact"></div>
  <button>Send</button>
</form>`,
    sdk: `import { createClient } from "@pawabase/client";

const pawabase = createClient({ url: "${api}", apiKey: "YOUR_PUBLISHABLE_KEY" });

// Earn a pass, then send it with the request your page makes.
const { pass } = await pawabase.captcha.protect("contact");
await fetch("/api/contact", {
  method: "POST",
  headers: { "content-type": "application/json" },
  body: JSON.stringify({ email, message, captcha: pass }),
});`,
    auth: `// Sign-up and sign-in are protected on the server: no widget code needed.
// The SDK solves the built-in check by itself. With Turnstile, hCaptcha or reCAPTCHA,
// give it a way to show the provider's widget:
const pawabase = createClient({
  url: "${api}",
  apiKey: "YOUR_PUBLISHABLE_KEY",
  auth: { captcha: { getToken: (check) => showProviderWidget(check) } },
});`,
  }[where];
  const verify = {
    curl: `curl -X POST ${api}/auth/v1/captcha/siteverify \\
  -H "apikey: YOUR_SECRET_KEY" \\
  -H "content-type: application/json" \\
  -d '{"response": "THE_PASS", "action": "contact", "remoteip": "VISITOR_IP"}'`,
    node: `import { createClient } from "@pawabase/client";

const pawabase = createClient({ url: "${api}", apiKey: process.env.PAWABASE_SECRET_KEY });

const result = await pawabase.captcha.verify(body["pawabase-captcha-response"], {
  action: "contact",
  remoteip: request.ip,
});
if (!result.success) return reply.status(400).send("Failed the security check");`,
    python: `import httpx

result = httpx.post(
    "${api}/auth/v1/captcha/siteverify",
    headers={"apikey": os.environ["PAWABASE_SECRET_KEY"]},
    json={"response": form["pawabase-captcha-response"], "action": "contact", "remoteip": client_ip},
).json()
if not result["success"]:
    raise PermissionError("Failed the security check")`,
  }[server];
  return (
    <SettingsColumn>
      <Card icon="code" title="1. Add the check to your page" description={where === "auth" ? "Sign-up, sign-in, links and resets use your settings by themselves." : "It runs in the background and puts a pass in the form. Name each form with data-action."}>
        <Segmented options={STEPS} value={where} onChange={setWhere} />
        <CodeBlock code={page} label="page setup" />
        {where === "script" && (
          <p className="m-0 text-ui-sm text-muted">
            The pass arrives as the field <code>pawabase-captcha-response</code>. Add <code>data-execution="submit"</code> to check only when the form is sent, or <code>data-size="invisible"</code> to show nothing.
          </p>
        )}
      </Card>
      {where !== "auth" && (
        <Card icon="keys" title="2. Check the pass on your server" description="With a secret key, never in the browser. Each pass works once, for five minutes, for the form it was earned on.">
          <Segmented options={SERVERS} value={server} onChange={setServer} />
          <CodeBlock code={verify} label="server check" />
          <div className="grid gap-x-6 gap-y-1.5 rounded-control border border-line bg-sunken px-3.5 py-3 text-ui-sm min-[620px]:grid-cols-[auto_1fr]">
            <code>success</code><span className="text-muted">Whether the pass is good. Refuse the form when it is not.</span>
            <code>score</code><span className="text-muted">0 (certainly automated) to 1 (certainly a person). Ask for more, or review, below a level you choose.</span>
            <code>error-codes</code><span className="text-muted">Turnstile's codes, so code written for Turnstile reads it: timeout-or-duplicate, action-mismatch, invalid-input-response.</span>
          </div>
        </Card>
      )}
      <Card icon="link" title="Address">
        <div className="flex min-w-0 flex-wrap items-center justify-between gap-x-4 gap-y-1 rounded-control border border-line bg-sunken px-3 py-2">
          <span className="text-ui-sm text-muted">Your API</span>
          <CopyText text={api} label="API address" className="min-w-0 font-mono text-ui-sm" />
        </div>
        <p className="m-0 text-ui-sm text-muted">Your publishable and secret keys are under API keys. A form's widget works whether or not sign-in protection is on.</p>
      </Card>
    </SettingsColumn>
  );
}

/** Activity: who is blocked now, and the latest refusals. Unblocking is the only thing to do here. */
export function Activity({ data, busy, onUnblock }) {
  return (
    <SettingsColumn>
      <Card icon="secrets" flush title="Blocked now" description={data.blocked.length ? `${data.blocked.length} address${data.blocked.length === 1 ? "" : "es"}` : undefined}>
        <Table
          rows={data.blocked}
          empty="No address is blocked."
          columns={[
            { label: "Address", render: (row) => <code>{row.address}</code> },
            { label: "Until", render: (row) => when(new Date(row.until * 1000).toISOString()) },
            { label: "", render: (row) => <Button size="sm" disabled={busy} onClick={() => onUnblock(row.address)}>Unblock</Button> },
          ]}
        />
      </Card>
      <Card icon="audit" flush title="Recent refusals" description="At most one line a minute for each address.">
        <Table
          rows={data.recent.slice(0, 50)}
          empty="Nothing has been refused."
          columns={[
            { label: "When", render: (e) => <span className="whitespace-nowrap">{when(e.at)}</span> },
            { label: "What", render: (e) => (ACTIONS.find(([key]) => key === e.method) || [null, e.method])[1] },
            { label: "Why", render: (e) => <span className="text-ui-sm text-muted">{e.reason}</span> },
            { label: "Address", render: (e) => <code>{e.ip || "—"}</code> },
          ]}
        />
      </Card>
    </SettingsColumn>
  );
}

/** Unblocking an address, for the Activity tab. */
export async function unblockAddress(base, address) {
  return del(`${base}/captcha/blocks/${address}`, AUTH);
}
