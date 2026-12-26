import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { setUp, signIn, studioState } from "@/api/auth";
import { client, useAction } from "@/lib/query";
import { Button } from "@/ui/button";
import { Field, Input, Password } from "@/ui/fields";
import { ErrorNote, Loading } from "@/ui/layout";
import { Logo } from "@/ui/logo";

export default function SignIn() {
  const state = useQuery(studioState);
  const [form, setForm] = useState({ code: "", email: "", password: "" });
  const first = state.data?.ready === false;
  const enter = useAction(() => (first ? setUp(form.code.trim(), form.email.trim(), form.password) : signIn(form.email.trim(), form.password)), { form: true, after: () => client.setQueryData(studioState.queryKey, { ready: true }) });
  const field = (name: keyof typeof form) => ({ value: form[name], onChange: (event: { target: { value: string } }) => setForm({ ...form, [name]: event.target.value }) });
  return (
    <main className="grid h-full place-items-center overflow-y-auto p-6">
      <div className="flex w-full max-w-[340px] flex-col gap-6 pb-16">
        <Logo height={26} className="self-start" />
        {state.isPending ? <Loading rows={3} /> : state.error ? <ErrorNote error={state.error} retry={() => void state.refetch()} /> : (
          <form className="flex flex-col gap-4" onSubmit={(event) => { event.preventDefault(); enter.run(); }}>
            <h1 className="text-title">{first ? "Set up this project" : "Sign in"}</h1>
            {first && <Field label="Setup code" hint="Printed in the server's log when it started."><Input required autoFocus {...field("code")} className="font-mono" /></Field>}
            <Field label="Email"><Input type="email" required autoFocus={!first} autoComplete="username" {...field("email")} /></Field>
            <Field label="Password"><Password required minLength={first ? 10 : undefined} autoComplete={first ? "new-password" : "current-password"} {...field("password")} /></Field>
            {enter.error && <ErrorNote error={enter.error} />}
            <Button type="submit" variant="primary" busy={enter.busy}>{first ? "Create account" : "Sign in"}</Button>
          </form>
        )}
      </div>
    </main>
  );
}
