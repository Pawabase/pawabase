import { useEffect, useState } from "react";
import { Alert, Button, Card, Field, Loading, Select, Switch, useAction } from "@/shared/components/ui";
import { fn } from "@/app/cloud/pawabase";

const NAMES = { idhub: "Sign-in", tablo: "Database API", storage_api: "Files", realtime: "Realtime", functions: "Functions", mail: "Mail", control: "Control", logs: "Logs", gateway: "Gateway", deploy: "Server setup" };
const LEVELS = [
  ["security", "Security fixes only"],
  ["patch", "Fixes (patch versions)"],
  ["minor", "Fixes and new features"],
  ["all", "Everything that is safe"],
];
const label = (part) => NAMES[part] || part;

function Row({ part }) {
  return (
    <div className="flex items-baseline justify-between gap-4 py-1.5">
      <span className="text-ui text-muted">{label(part.part)}</span>
      <span className="text-right text-ui tabular-nums text-fg">
        {part.installed}
        {!part.current && <span className="text-faint"> → {part.latest}{part.security ? " (security)" : ""}</span>}
      </span>
    </div>
  );
}

/** Settings → Updates (Cloud): the versions this project runs, what is newer, and how it updates itself. Studio is not listed: it comes with Cloud. */
export default function UpdatesSettings({ slug, env }) {
  const [state, setState] = useState(null);
  const [error, setError] = useState(null);
  const [run, busy] = useAction();

  const load = async () => {
    try { setState(await fn("updates.status", { project: slug })); setError(null); } catch (e) { setError(e); }
  };
  useEffect(() => { load(); }, [slug, env]); // eslint-disable-line react-hooks/exhaustive-deps

  const save = (changes, done) => run(() => fn("updates.set_policy", { project: slug, ...changes }), done).then((ok) => ok && load());
  const update = (parts) => run(() => fn("updates.apply", { project: slug, ...(parts ? { parts } : {}) }), "Updated").then(() => load());

  return (
    <Loading state={{ error, data: state, loading: !state && !error }}>
      {() => {
        if (!state) return null;
        const { policy, parts, last } = state;
        const newer = parts.filter((p) => !p.current);
        const tooOld = newer.some((p) => p.too_old);
        return (
          <div className="mx-auto flex w-full max-w-[760px] flex-col gap-5">
            {tooOld && <Alert tone="warn">Update needed: some parts are too far behind to keep going automatically. Update now to bring them up to date step by step.</Alert>}
            <Card icon="refresh" title="Installed" description="What this project runs. Updates replace one part at a time and keep the project answering while they do.">
              {parts.map((p) => <Row key={p.part} part={p} />)}
              {newer.some((p) => p.blocked) && <p className="m-0 pt-1 text-xs text-faint">{newer.find((p) => p.blocked).blocked}</p>}
              <div className="flex items-center gap-2 pt-2">
                <Button variant="primary" disabled={busy || !newer.length} onClick={() => update()}>{newer.length ? "Update now" : "Up to date"}</Button>
              </div>
              {last && !last.ok && <p className="m-0 pt-1 text-ui-sm text-muted">The last update of {label(last.failed?.part)} did not work and was put back. Nothing was lost.</p>}
            </Card>
            <Card icon="bolt" title="Automatic updates" description="Pawabase checks for new versions every hour. Updates that change the database in a way older versions cannot use always wait for you.">
              <Switch checked={!!policy.auto} onChange={(next) => save({ auto: next }, next ? "Automatic updates on" : "Automatic updates off")} label="Update automatically" hint="Off: new versions are shown here and you update when you choose." />
              {policy.auto && (
                <>
                  <Field label="What to update" hint="Larger changes always ask first.">
                    <Select value={policy.level} onChange={(e) => save({ level: e.target.value }, "Saved")}>
                      {LEVELS.map(([value, text]) => <option key={value} value={value}>{text}</option>)}
                    </Select>
                  </Field>
                  <Field label="Update around" hint="Updates start in this hour (UTC). Security fixes also wait for it.">
                    <Select value={policy.hour ?? ""} onChange={(e) => save({ hour: e.target.value === "" ? null : Number(e.target.value) }, "Saved")}>
                      <option value="">Any time</option>
                      {Array.from({ length: 24 }, (_, h) => <option key={h} value={h}>{String(h).padStart(2, "0")}:00</option>)}
                    </Select>
                  </Field>
                </>
              )}
            </Card>
          </div>
        );
      }}
    </Loading>
  );
}
