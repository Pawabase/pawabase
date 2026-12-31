import { useEffect, useState } from "react";
import { Alert, Button, Card, Field, Loading, Select, Switch, useAction } from "@/shared/components/ui";
import { fn } from "@/app/cloud/pawabase";

const NAMES = { pawabase: "Pawabase", idhub: "Sign-in", tablo: "Database API", storage_api: "Files", realtime: "Realtime", functions: "Functions", mail: "Mail", control: "Control", logs: "Logs", gateway: "Gateway", deploy: "Server setup" };
const LEVELS = [
  ["security", "Security fixes only"],
  ["patch", "Every patch: fixes only"],
  ["minor", "Every minor version: fixes and new features"],
  ["all", "Everything, including major versions"],
];
const EVERY = [
  ["release", "As soon as one is out"],
  ["day", "At most once a day"],
  ["week", "At most once a week"],
  ["month", "At most once a month"],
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
  const update = () => run(() => fn("updates.apply", { project: slug }), "Updated").then(() => load());
  const upgrade = (version) =>
    confirm(`Move to Postgres ${version}? Your project stops answering while its data is copied, from a minute to much longer for a large database. It cannot be moved back.`) &&
    run(() => fn("updates.postgres", { project: slug, version }), `Now on Postgres ${version}`).then(() => load());

  return (
    <Loading state={{ error, data: state, loading: !state && !error }}>
      {() => {
        if (!state) return null;
        const { policy, parts, last, postgres, stops } = state;
        const newer = parts.filter((p) => !p.current);
        const tooOld = newer.some((p) => p.too_old);
        return (
          <div className="mx-auto flex w-full max-w-[760px] flex-col gap-5">
            {tooOld && <Alert tone="warn">Update needed: some parts are too far behind to keep going automatically. Update now to bring them up to date step by step.</Alert>}
            <Card icon="refresh" title="Installed" description="What this project runs. The new version starts beside the old one and takes over once it is healthy, so nothing goes down.">
              {parts.map((p) => <Row key={p.part} part={p} />)}
              {newer.some((p) => p.blocked) && <p className="m-0 pt-1 text-xs text-faint">{newer.find((p) => p.blocked).blocked}</p>}
              {stops && <p className="m-0 pt-1 text-ui-sm text-muted">This project's server was made before updates without downtime, so it cannot be updated in place. New projects can.</p>}
              <div className="flex items-center gap-2 pt-2">
                <Button variant="primary" disabled={busy || stops || !newer.length} onClick={update}>{newer.length ? "Update now" : "Up to date"}</Button>
              </div>
              {last && !last.ok && <p className="m-0 pt-1 text-ui-sm text-muted">The last update of {label(last.failed?.part)} did not work, so the version before it kept running.</p>}
            </Card>
            <Card icon="bolt" title="Automatic updates" description="New versions are looked for every hour. One marked as breaking always waits for you.">
              <Switch checked={!!policy.auto} onChange={(next) => save({ auto: next }, next ? "Automatic updates on" : "Automatic updates off")} label="Update automatically" hint="Off: new versions are shown here and you update when you choose." />
              {policy.auto && (
                <>
                  <Field label="What to install" hint="Anything larger waits until you press Update now.">
                    <Select value={policy.level} onChange={(e) => save({ level: e.target.value }, "Saved")}>
                      {LEVELS.map(([value, text]) => <option key={value} value={value}>{text}</option>)}
                    </Select>
                  </Field>
                  <Field label="How often" hint="Security fixes do not wait for the next week or month.">
                    <Select value={policy.every} onChange={(e) => save({ every: e.target.value }, "Saved")}>
                      {EVERY.map(([value, text]) => <option key={value} value={value}>{text}</option>)}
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
            {postgres && (
              <Card icon="database" title="Postgres" description="Never moved by itself. Unlike a Pawabase update, this stops the project while your data is copied.">
                <p className="m-0 text-ui text-muted">Your project is on Postgres {postgres.installed}.</p>
                {!!postgres.newer.length && (
                  <div className="flex items-center gap-2 pt-2">
                    {postgres.newer.map((version) => <Button key={version} disabled={busy} onClick={() => upgrade(version)}>Move to Postgres {version}</Button>)}
                  </div>
                )}
              </Card>
            )}
          </div>
        );
      }}
    </Loading>
  );
}
