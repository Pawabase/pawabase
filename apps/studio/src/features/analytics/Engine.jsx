import { useMemo } from "react";
import Chart from "@/shared/components/Chart";
import { Loading } from "@/shared/components/ui";
import { useTW } from "@/features/traffic/api";
import { Pane, Stack } from "@/features/analytics/Pane";
import { bytes, Measure, ms, Strip } from "@/features/analytics/shared";

const plain = (v) => (v == null ? "–" : v >= 100 ? Math.round(v).toLocaleString() : v.toFixed(1));
const perSecond = (v) => `${plain(v)}/s`;
const percentage = (v) => (v == null ? "–" : `${v.toFixed(1)}%`);
const micros = (v) => (v == null ? "–" : ms(v / 1000));
const rate = (v) => `${bytes(v)}/s`;

/** What each engine is, how to read each figure, and which metrics draw the page. */
const ENGINES = {
  postgres: {
    title: "Postgres",
    strip: [["Connections", "postgres.connections", plain], ["Commits", "postgres.xact_commit_per_s", perSecond], ["Cache hits", "postgres.cache_hit_percent", percentage], ["Size", "postgres.size_bytes", bytes]],
    panes: [
      ["Connections", "postgres.connections", plain, "Open connections to the database. Behind the pooler this stays small however many clients there are."],
      ["Transactions", "postgres.xact_commit_per_s", perSecond, "Committed per second."],
      ["Reads from memory", "postgres.cache_hit_percent", percentage, "Pages found in memory instead of read from disk. Lower than 95% means the database needs more memory."],
      ["Rows returned", "postgres.tup_returned_per_s", perSecond, "Rows the database looked at to answer queries."],
      ["Rows written", "postgres.tup_inserted_per_s", perSecond, "New rows per second."],
      ["Rows changed", "postgres.tup_updated_per_s", perSecond, "Updated rows per second."],
      ["Rolled back", "postgres.xact_rollback_per_s", perSecond, "Transactions that were cancelled or failed."],
      ["Deadlocks", "postgres.deadlocks_per_s", perSecond, "Two transactions waiting on each other. Should be zero."],
      ["Database size", "postgres.size_bytes", bytes, "Everything this project stores."],
    ],
  },
  pgbouncer: {
    title: "PgBouncer",
    strip: [["Transactions", "pgbouncer.xacts_per_s", perSecond], ["Queries", "pgbouncer.queries_per_s", perSecond], ["Waiting for a connection", "pgbouncer.wait_us", micros], ["New clients", "pgbouncer.logins_per_s", perSecond]],
    panes: [
      ["Transactions", "pgbouncer.xacts_per_s", perSecond, "Transactions passed to the database per second."],
      ["Queries", "pgbouncer.queries_per_s", perSecond, "Queries per second."],
      ["Wait for a connection", "pgbouncer.wait_us", micros, "How long a client waits for a free database connection. Anything steady above a few milliseconds means the pool is too small."],
      ["Transaction time", "pgbouncer.xact_us", micros, "How long a transaction takes, start to finish."],
      ["Query time", "pgbouncer.query_us", micros, "How long a query takes."],
      ["New clients", "pgbouncer.logins_per_s", perSecond, "Clients connecting per second."],
      ["Data in", "pgbouncer.bytes_in_per_s", rate, "Sent by services to the database."],
      ["Data out", "pgbouncer.bytes_out_per_s", rate, "Sent by the database back to services."],
    ],
  },
};

const lineOf = (state) => (state.data?.lines?.[0]?.points || []).map((p) => ({ t: p.t, v: p.avg, peak: p.max }));
const last = (points) => (points.length ? points[points.length - 1].v : null);

function One({ env, minutes, source, name, title, format, note }) {
  const state = useTW(env, "/v1/metrics", { minutes, name, service: source });
  const points = useMemo(() => lineOf(state), [state.data]);
  const top = points.reduce((m, p) => Math.max(m, p.peak ?? p.v ?? 0), 0);
  return (
    <Measure title={title} value={format(last(points))} note={points.length ? `Highest ${format(top)}` : "No readings yet"}>
      <Chart data={points} series={[{ key: "v", label: title, color: "var(--color-brand)", type: "area" }]} stepSeconds={state.data?.step_seconds} format={format} height={100} bare />
      {note ? <p className="sr-only">{note}</p> : null}
    </Measure>
  );
}

/** Postgres or PgBouncer on its own page: what it is doing now, how that has moved, and the lines it wrote. */
export default function Engine({ env, minutes, source, onFind }) {
  const engine = ENGINES[source];
  const probe = useTW(env, "/v1/metrics", { minutes, name: engine.strip[0][1], service: source });
  const strip = engine.strip.map(([label, name, format]) => ({ label, name, format }));
  return (
    <Loading state={probe}>
      {(data) => {
        const ready = (data.lines?.[0]?.points || []).length > 0;
        return (
          <Stack>
            <div className="md:col-span-6"><StripOf env={env} minutes={minutes} source={source} items={strip} /></div>
            {!ready && <p className="md:col-span-6 m-0 text-ui text-muted">Readings appear about 15 seconds after the {engine.title} is up.</p>}
            <Pane className="md:col-span-6" title="Over time" description={`How ${engine.title} has been doing over this period.`} flush>
              {engine.panes.map(([title, name, format, note]) => <One key={name} env={env} minutes={minutes} source={source} name={name} title={title} format={format} note={note} />)}
            </Pane>
            <Pane className="md:col-span-6" bodyClass="flex items-center justify-between gap-3 py-4">
              <span className="text-ui text-muted">Everything {engine.title} wrote.</span>
              <button type="button" onClick={() => onFind(`service:${source}`)} className="cursor-pointer border-0 bg-transparent text-ui text-muted hover:text-fg">Open in Logs</button>
            </Pane>
          </Stack>
        );
      }}
    </Loading>
  );
}

/** The headline figures, each read from its own metric. */
function StripOf({ env, minutes, source, items }) {
  const a = useTW(env, "/v1/metrics", { minutes, name: items[0].name, service: source });
  const b = useTW(env, "/v1/metrics", { minutes, name: items[1].name, service: source });
  const c = useTW(env, "/v1/metrics", { minutes, name: items[2].name, service: source });
  const d = useTW(env, "/v1/metrics", { minutes, name: items[3].name, service: source });
  const states = [a, b, c, d];
  return <Strip items={items.map((item, i) => ({ label: item.label, value: item.format(last(lineOf(states[i]))) }))} />;
}
