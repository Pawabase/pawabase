import { useQuery } from "@tanstack/react-query";
import { Plus } from "lucide-react";
import { useState } from "react";
import { authSettings, providers, saveAuthSettings, saveProvider, type AuthSettings, type Provider } from "@/api/auth";
import { functions } from "@/api/functions";
import { useConnection } from "@/lib/connection";
import { PROVIDERS, providerName } from "@/lib/providers";
import { useAction } from "@/lib/query";
import { Button, Card, Copyable, ErrorNote, Field, Input, Loading, Page, Password, Select, Sheet, State, Switch, Table, Tags, Textarea } from "@/ui";
import { UserTabs } from "./tabs";

export default function SignInSettings() {
  const { data, error, refetch } = useQuery(authSettings);
  return <Page narrow title="Users" tabs={<UserTabs />}>{error ? <ErrorNote error={error} retry={() => void refetch()} /> : !data ? <Loading /> : <><Form key={JSON.stringify(data)} start={data} /><Providers /></>}</Page>;
}
function Form({ start }: { start: AuthSettings }) {
  const [form, setForm] = useState(start);
  const all = useQuery(functions({ per_page: 200 }));
  const set = (change: Partial<AuthSettings>) => setForm({ ...form, ...change });
  const methods = (change: Partial<AuthSettings["methods"]>) => set({ methods: { ...form.methods, ...change } });
  const password = (change: Partial<AuthSettings["password_policy"]>) => set({ password_policy: { ...form.password_policy, ...change } });
  const save = useAction(() => saveAuthSettings(Object.fromEntries(Object.entries(form).filter(([name, value]) => JSON.stringify(value) !== JSON.stringify(start[name as keyof AuthSettings])))), { refresh: [["auth-settings"]], done: "Saved" });
  const changed = JSON.stringify(form) !== JSON.stringify(start);
  const number = (text: string) => Number(text.replace(/\D/g, "").slice(0, 6));
  const bad = form.password_policy.min_length < 6 || form.access_token_seconds < 60 || form.access_token_seconds > 86_400 || form.session_days < 1;
  const hook = (name: keyof AuthSettings["hooks"]) => ({ value: form.hooks[name] ?? "", onChange: (next: string) => set({ hooks: { ...form.hooks, [name]: next || null } }), options: [{ value: "", label: "None" }, ...(all.data?.data ?? []).map((fn) => fn.name)] });
  return (
    <>
      <Card title="Ways to sign in">
        <Switch label="Anyone can sign up" hint="Off: only you add users." checked={form.signup_enabled} onChange={(on) => set({ signup_enabled: on })} />
        <div className="grid gap-3 border-t border-line pt-4 sm:grid-cols-2">
          <Switch label="Password" checked={form.methods.password} onChange={(on) => methods({ password: on })} />
          <Switch label="Email link" checked={form.methods.magic_link} onChange={(on) => methods({ magic_link: on })} />
          <Switch label="Email code" checked={form.methods.email_code} onChange={(on) => methods({ email_code: on })} />
          <Switch label="Passkey" checked={form.methods.passkeys} onChange={(on) => methods({ passkeys: on })} />
          <Switch label="Guest" checked={form.methods.anonymous} onChange={(on) => methods({ anonymous: on })} />
        </div>
        <div className="border-t border-line pt-4"><Switch label="Email must be confirmed before signing in" checked={form.email_verification_required ?? !!form.email_ready} onChange={(on) => set({ email_verification_required: on })} /></div>
      </Card>
      {form.methods.password && (
        <Card title="Passwords">
          <Field label="Shortest" error={form.password_policy.min_length < 6 && "At least 6."} className="max-w-40"><Input inputMode="numeric" value={form.password_policy.min_length || ""} onChange={(event) => password({ min_length: number(event.target.value) })} /></Field>
          <div className="grid gap-3 sm:grid-cols-2">
            <Switch label="A capital letter" checked={form.password_policy.upper} onChange={(on) => password({ upper: on })} />
            <Switch label="A small letter" checked={form.password_policy.lower} onChange={(on) => password({ lower: on })} />
            <Switch label="A number" checked={form.password_policy.digit} onChange={(on) => password({ digit: on })} />
            <Switch label="A symbol" checked={form.password_policy.symbol} onChange={(on) => password({ symbol: on })} />
          </div>
        </Card>
      )}
      <Card title="Sessions">
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Token lasts (minutes)"><Input inputMode="numeric" value={Math.round(form.access_token_seconds / 60) || ""} onChange={(event) => set({ access_token_seconds: number(event.target.value) * 60 })} /></Field>
          <Field label="Signed in for (days)"><Input inputMode="numeric" value={form.session_days || ""} onChange={(event) => set({ session_days: number(event.target.value) })} /></Field>
        </div>
        <Field label="Your app's address" hint="Links in emails lead here."><Input type="url" placeholder="https://app.example.com" value={form.site_url} onChange={(event) => set({ site_url: event.target.value.trim() })} /></Field>
        <Field label="Other addresses people may be sent back to" hint="Each stands for itself and every page below it."><Tags value={form.redirect_urls} onChange={(redirect_urls) => set({ redirect_urls })} placeholder="https://admin.example.com" /></Field>
      </Card>
      <Card title="Second step">
        <Switch label="People can turn on a second step" checked={form.mfa.enabled} onChange={(enabled) => set({ mfa: { ...form.mfa, enabled, required: enabled && form.mfa.required } })} />
        {form.mfa.enabled && <Switch label="Codes by email count" checked={form.mfa.email} onChange={(email) => set({ mfa: { ...form.mfa, email } })} />}
        {form.mfa.enabled && <Switch label="Everyone needs one" checked={form.mfa.required} onChange={(required) => set({ mfa: { ...form.mfa, required } })} />}
      </Card>
      <Card title="Your own code">
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Before someone signs up" hint="It can refuse them."><Select {...hook("before_signup")} /></Field>
          <Field label="Before a token is made" hint="It can add facts for policies."><Select {...hook("before_token")} /></Field>
        </div>
      </Card>
      <div className="flex gap-2"><Button variant="primary" busy={save.busy} disabled={!changed || bad} onClick={() => save.run()}>Save</Button>{changed && <Button onClick={() => setForm(start)}>Undo</Button>}</div>
    </>
  );
}
function Providers() {
  const { data, error } = useQuery(providers);
  const [open, setOpen] = useState<Provider | "new" | null>(null);
  return (
    <Card flush title="Sign in with" actions={<Button icon={Plus} onClick={() => setOpen("new")}>Add another</Button>}>
      {error ? <div className="p-4"><ErrorNote error={error} /></div> : !data ? <Loading rows={4} /> : (
        <Table rows={[...data].sort((a, b) => Number(b.enabled) - Number(a.enabled))} id={(one) => one.name} onOpen={setOpen} columns={[
          { head: "Service", cell: (one) => <span className="font-medium">{providerName(one.name)}</span> },
          { head: "State", cell: (one) => (one.enabled ? <State tone="ok">On</State> : <State tone="quiet">Off</State>) },
          { head: "Client id", cell: (one) => <code className="text-xs text-muted">{one.client_id || "–"}</code> },
        ]} />
      )}
      {open && <ProviderSheet one={open === "new" ? undefined : open} onClose={() => setOpen(null)} />}
    </Card>
  );
}
/** One of the services we know, or any other that speaks OpenID Connect. */
function ProviderSheet({ one, onClose }: { one?: Provider; onClose: () => void }) {
  const { url } = useConnection();
  const [form, setForm] = useState({ name: one?.name ?? "", client_id: one?.client_id ?? "", client_secret: "", enabled: one?.enabled || !one?.client_id, scopes: one?.scopes ?? [], tenant: one?.tenant ?? "", team_id: one?.team_id ?? "", key_id: one?.key_id ?? "", issuer: one?.issuer ?? "" });
  const own = !(form.name in PROVIDERS);
  const { name, client_id, enabled, scopes } = form;
  const options = own ? { issuer: form.issuer } : name === "microsoft" ? { tenant: form.tenant || null } : name === "apple" ? { team_id: form.team_id, key_id: form.key_id } : {};
  const save = useAction(() => saveProvider(name, { client_id, enabled, scopes, client_secret: form.client_secret || undefined, ...options }), { form: true, refresh: [["providers"]], done: "Saved", after: onClose });
  const text = (field: "client_id" | "tenant" | "team_id" | "key_id" | "issuer", placeholder?: string) => <Input placeholder={placeholder} value={form[field]} onChange={(event) => setForm({ ...form, [field]: event.target.value.trim() })} />;
  const missing = !name || !client_id || (!form.client_secret && !one?.has_secret) || (own && !form.issuer) || (name === "apple" && (!form.team_id || !form.key_id));
  const secret = { placeholder: one?.has_secret ? "Kept. Type to replace it." : "", value: form.client_secret };
  return (
    <Sheet title={one ? `Sign in with ${providerName(one.name)}` : "Add another service"} onClose={onClose} onSubmit={() => save.run()} busy={save.busy} error={save.error} disabled={missing}>
      {!one && <Field label="Name" hint="Part of its address."><Input placeholder="company" value={name} onChange={(event) => setForm({ ...form, name: event.target.value.toLowerCase().replace(/[^a-z0-9-]+/g, "-") })} /></Field>}
      <Switch label="On" checked={enabled} onChange={(on) => setForm({ ...form, enabled: on })} />
      {name && <Field label="Address to give them"><Copyable text={one?.callback_url ?? `${url}/auth/v1/callback/${name}`} /></Field>}
      {own && <Field label="Issuer" hint="The address its sign-in belongs to.">{text("issuer", "https://login.example.com")}</Field>}
      <Field label="Client id">{text("client_id")}</Field>
      {name === "apple" && <div className="grid gap-4 sm:grid-cols-2"><Field label="Team id">{text("team_id")}</Field><Field label="Key id">{text("key_id")}</Field></div>}
      {name === "apple" ? <Field label="Private key"><Textarea mono rows={5} {...secret} onChange={(event) => setForm({ ...form, client_secret: event.target.value })} /></Field>
        : <Field label="Client secret"><Password autoComplete="new-password" {...secret} onChange={(event) => setForm({ ...form, client_secret: event.target.value.trim() })} /></Field>}
      {name === "microsoft" && <Field label="Directory" optional hint="Empty lets in work, school and personal accounts.">{text("tenant", "common")}</Field>}
      <Field label="Scopes" optional><Tags value={scopes} onChange={(next) => setForm({ ...form, scopes: next })} placeholder="The usual ones" /></Field>
    </Sheet>
  );
}
