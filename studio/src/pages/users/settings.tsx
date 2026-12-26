import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { authSettings, providers, saveAuthSettings, saveProvider, type AuthSettings, type Provider } from "@/api/auth";
import { functions } from "@/api/functions";
import { useConnection } from "@/lib/connection";
import { PROVIDERS, providerName } from "@/lib/providers";
import { useAction } from "@/lib/query";
import { Button, Card, Copyable, ErrorNote, Field, Input, Loading, Page, Password, Select, Sheet, State, Switch, Table, Tags } from "@/ui";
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
  const password = (change: Partial<AuthSettings["password"]>) => set({ password: { ...form.password, ...change } });
  const save = useAction(() => saveAuthSettings(Object.fromEntries(Object.entries(form).filter(([name, value]) => JSON.stringify(value) !== JSON.stringify(start[name as keyof AuthSettings])))), { refresh: [["auth-settings"]], done: "Saved" });
  const changed = JSON.stringify(form) !== JSON.stringify(start);
  const number = (text: string) => Number(text.replace(/\D/g, "").slice(0, 6));
  const bad = form.password.min_length < 8 || form.token_minutes < 1 || form.session_days < 1;
  const hook = (name: keyof AuthSettings["hooks"]) => ({ value: form.hooks[name] ?? "", onChange: (next: string) => set({ hooks: { ...form.hooks, [name]: next || null } }), options: [{ value: "", label: "None" }, ...(all.data?.data ?? []).map((fn) => fn.name)] });
  return (
    <>
      <Card title="Ways to sign in">
        <Switch label="Anyone can sign up" hint="Off: only you add users." checked={form.signup} onChange={(signup) => set({ signup })} />
        <div className="grid gap-3 border-t border-line pt-4 sm:grid-cols-2">
          <Switch label="Password" checked={form.methods.password} onChange={(on) => methods({ password: on })} />
          <Switch label="Email link" checked={form.methods.magic_link} onChange={(on) => methods({ magic_link: on })} />
          <Switch label="Email code" checked={form.methods.email_code} onChange={(on) => methods({ email_code: on })} />
          <Switch label="Passkey" checked={form.methods.passkey} onChange={(on) => methods({ passkey: on })} />
          <Switch label="Guest" checked={form.methods.anonymous} onChange={(on) => methods({ anonymous: on })} />
        </div>
        <div className="border-t border-line pt-4"><Switch label="Email must be confirmed before signing in" checked={form.require_verified_email} onChange={(on) => set({ require_verified_email: on })} /></div>
      </Card>
      {form.methods.password && (
        <Card title="Passwords">
          <Field label="Shortest" error={form.password.min_length < 8 && "At least 8."} className="max-w-40"><Input inputMode="numeric" value={form.password.min_length || ""} onChange={(event) => password({ min_length: number(event.target.value) })} /></Field>
          <div className="grid gap-3 sm:grid-cols-2">
            <Switch label="A capital letter" checked={form.password.uppercase} onChange={(on) => password({ uppercase: on })} />
            <Switch label="A small letter" checked={form.password.lowercase} onChange={(on) => password({ lowercase: on })} />
            <Switch label="A number" checked={form.password.number} onChange={(on) => password({ number: on })} />
            <Switch label="A symbol" checked={form.password.symbol} onChange={(on) => password({ symbol: on })} />
          </div>
        </Card>
      )}
      <Card title="Sessions">
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Token lasts (minutes)"><Input inputMode="numeric" value={form.token_minutes || ""} onChange={(event) => set({ token_minutes: number(event.target.value) })} /></Field>
          <Field label="Signed in for (days)"><Input inputMode="numeric" value={form.session_days || ""} onChange={(event) => set({ session_days: number(event.target.value) })} /></Field>
        </div>
        <Field label="Addresses people may be sent back to" hint="Your app's pages after signing in. A star stands for anything."><Tags value={form.redirect_urls} onChange={(redirect_urls) => set({ redirect_urls })} placeholder="https://app.example.com/*" /></Field>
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
  const [open, setOpen] = useState<Provider | null>(null);
  const known = Object.keys(PROVIDERS).map((name): Provider => data?.find((one) => one.name === name) ?? { name, enabled: false, client_id: null, scopes: [] });
  const all = [...known, ...(data ?? []).filter((one) => !(one.name in PROVIDERS))];
  return (
    <Card flush title="Sign in with">
      {error ? <div className="p-4"><ErrorNote error={error} /></div> : !data ? <Loading rows={4} /> : (
        <Table rows={all.sort((a, b) => Number(b.enabled) - Number(a.enabled))} id={(one) => one.name} onOpen={setOpen} columns={[
          { head: "Service", cell: (one) => <span className="font-medium">{providerName(one.name)}</span> },
          { head: "State", cell: (one) => (one.enabled ? <State tone="ok">On</State> : <State tone="quiet">Off</State>) },
          { head: "Client id", cell: (one) => <code className="text-xs text-muted">{one.client_id ?? "–"}</code> },
        ]} />
      )}
      {open && <ProviderSheet one={open} onClose={() => setOpen(null)} />}
    </Card>
  );
}
function ProviderSheet({ one, onClose }: { one: Provider; onClose: () => void }) {
  const { url } = useConnection();
  const [form, setForm] = useState({ client_id: one.client_id ?? "", client_secret: "", enabled: one.enabled || !one.client_id, scopes: one.scopes });
  const save = useAction(() => saveProvider(one.name, { ...form, client_secret: form.client_secret || undefined }), { form: true, refresh: [["providers"]], done: "Saved", after: onClose });
  const stored = one.has_secret ?? !!one.client_id;
  return (
    <Sheet title={`Sign in with ${providerName(one.name)}`} onClose={onClose} onSubmit={() => save.run()} busy={save.busy} error={save.error} disabled={form.enabled && (!form.client_id || (!form.client_secret && !stored))}>
      <Switch label="On" checked={form.enabled} onChange={(enabled) => setForm({ ...form, enabled })} />
      <Field label={`Give ${providerName(one.name)} this address`}><Copyable text={one.callback_url ?? `${url}/auth/v1/callback/${one.name}`} /></Field>
      <Field label="Client id"><Input value={form.client_id} onChange={(event) => setForm({ ...form, client_id: event.target.value.trim() })} /></Field>
      <Field label="Client secret"><Password autoComplete="new-password" placeholder={stored ? "Kept. Type to replace it." : ""} value={form.client_secret} onChange={(event) => setForm({ ...form, client_secret: event.target.value.trim() })} /></Field>
      <Field label="Scopes" optional><Tags value={form.scopes} onChange={(scopes) => setForm({ ...form, scopes })} placeholder="The usual ones" /></Field>
    </Sheet>
  );
}
