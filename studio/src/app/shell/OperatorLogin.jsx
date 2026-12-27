import { useState } from "react";
import { Button } from "@/shared/ui";

/** The password screen of a self-hosted Studio: the operator password is the instance's ADMIN_PASSWORD, checked by the studio service. */
export default function OperatorLogin({ project, onSignedIn }) {
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(event) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      await onSignedIn(password);
    } catch (failure) {
      setError(failure.message || "Could not sign in.");
      setBusy(false);
    }
  }

  return (
    <main className="grid min-h-screen place-items-center bg-canvas px-gutter">
      <form onSubmit={submit} className="w-full max-w-sm space-y-4">
        <div>
          <h1 className="type-page-title text-fg">Studio</h1>
          <p className="type-caption mt-1">{project}</p>
        </div>
        <label className="block">
          <span className="type-label text-fg">Operator password</span>
          <input type="password" autoFocus autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} className="mt-2 h-control w-full rounded-control border border-line-strong bg-surface px-3 type-ui text-fg" />
        </label>
        {error && <p role="alert" className="type-caption text-danger">{error}</p>}
        <Button variant="primary" type="submit" className="w-full" busy={busy} disabled={!password || busy}>Open Studio</Button>
        <p className="type-caption">It is the ADMIN_PASSWORD in this instance's .env.</p>
      </form>
    </main>
  );
}
