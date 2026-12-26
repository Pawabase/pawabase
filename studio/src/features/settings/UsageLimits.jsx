import { useEffect, useState } from "react";
import { Icon } from "@/shared/components/icons";
import { Card, Loading, Segmented } from "@/shared/components/ui";
import { fn } from "@/app/cloud/pawabase";
import { envPath, useApi } from "@/app/core/api";

// Settings → Usage and limits: what the project's plan allows, measured live. Pick a group, click a line for the detail.

const GROUPS = ["Traffic", "Data", "People", "Automation", "Project"];
const number = (v) => (Number.isFinite(Number(v)) ? Number(v) : 0);
const bytes = (v) => {
  const n = number(v);
  if (n < 1024) return `${n} B`;
  const units = ["KB", "MB", "GB", "TB"];
  const i = Math.min(Math.floor(Math.log(n) / Math.log(1024)) - 1, units.length - 1);
  const scaled = n / 1024 ** (i + 1);
  return `${scaled >= 100 ? scaled.toFixed(0) : scaled.toFixed(1).replace(/\.0$/, "")} ${units[i]}`;
};
const show = (row, v) => (row.unit === "bytes" ? bytes(v) : number(v).toLocaleString());
const level = (row) => (row.percent == null ? "none" : row.percent >= 90 ? "danger" : row.percent >= 70 ? "warn" : "ok");

/** What this project may use, measured live. Pick a group, click a line for the detail. */
function Limits({ env, project }) {
  const usage = useApi(env ? envPath(env, "/plan-usage") : null, { interval: 60000 });
  const rows = usage.data?.data || [];
  const [group, setGroup] = useState("All");
  const [open, setOpen] = useState(null);
  const groups = GROUPS.filter((g) => rows.some((r) => r.group === g));
  const shown = rows.filter((r) => group === "All" || r.group === group);
  if (usage.loading && !rows.length) return <p className="text-ui-sm leading-normal text-muted">Reading usage…</p>;
  if (!rows.length) return <p className="text-ui-sm leading-normal text-muted">Usage isn't available for this environment yet.</p>;
  return (
    <div className="flex flex-col gap-3">
      <Segmented options={[["All", "All"], ...groups.map((g) => [g, g])]} value={group} onChange={(g) => { setGroup(g); setOpen(null); }} />
      <div className="flex flex-col">
        {shown.map((row) => {
          const measured = row.used != null && row.allowed > 0;
          const expanded = open === row.limit;
          return (
            <div key={row.limit} className={`group/usage [&+&]:border-t [&+&]:border-line [&>button]:grid [&>button]:min-h-[46px] [&>button]:w-full [&>button]:grid-cols-[minmax(130px,1.1fr)_minmax(80px,1fr)_minmax(110px,auto)_14px] [&>button]:items-center [&>button]:gap-4 [&>button]:rounded-chip [&>button]:px-1.5 [&>button]:text-left [&>button]:text-body [&>button]:transition-colors [&>button:hover]:bg-hover max-wide-tablet:[&>button]:grid-cols-[1fr_auto_14px] [&>button>svg]:text-faint [&>button>svg]:transition-transform [&>button>svg]:duration-200 [&.open>button>svg]:rotate-180 ${expanded ? "open" : ""}`}>
              <button type="button" aria-expanded={expanded} onClick={() => setOpen(expanded ? null : row.limit)}>
                <span className="pj-usage-name">{row.label}</span>
                <span className="h-1 overflow-hidden rounded-hair bg-press max-wide-tablet:hidden [&_i]:block [&_i]:h-full [&_i]:origin-left [&_i]:animate-grow [&_i]:rounded-hair [&_i]:bg-muted [&_i]:transition-[width] [&_i]:duration-600 [&_i]:ease-smooth [&_i.warn]:bg-warn [&_i.danger]:bg-danger">{measured && <i className={level(row)} style={{ width: `${Math.min(100, Math.max(row.used ? 2 : 0, row.percent ?? 0))}%` }} />}</span>
                <span className="text-right tabular-nums [&_em]:text-faint [&_em]:not-italic">{row.used != null ? show(row, row.used) : "—"}<em>{row.allowed ? ` / ${show(row, row.allowed)}` : " · no limit"}</em></span>
                <Icon name="chevronDown" size={13} />
              </button>
              {expanded && (
                <div className="flex animate-enter flex-wrap gap-x-5 gap-y-1 px-1.5 pb-3 text-ui-sm text-muted">
                  <span>{measured ? `${show(row, Math.max(0, row.allowed - row.used))} left` : row.allowed ? `${show(row, row.allowed)} each` : "Counted for you to see; never capped."}</span>
                  <span>{row.period ? "Resets monthly" : row.limit === "max_active_connections" ? "Measured right now" : "Total across the project"}</span>
                  {level(row) === "danger" && <a href={`/${project.organization}/billing/plans`}>Raise the limit</a>}
                </div>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}

export default function UsageLimits({ slug, env }) {
  const [project, setProject] = useState(null);
  const [error, setError] = useState(null);
  useEffect(() => { fn("projects.get", { project: slug }).then(setProject).catch(setError); }, [slug]);
  return <>
    <Loading state={{ error, data: project, loading: !project && !error }}>
      {() => !project ? null : (
        <div className="flex flex-col gap-4 mx-auto w-full max-w-[760px] flex flex-col gap-5">
          <Card icon="layers" title={`${project.plan?.name || "Free"} plan`} description="Click a line for detail." actions={<a className="border-0 bg-transparent p-0 text-ui-sm whitespace-nowrap text-brand-fg hover:underline" href={`/${project.organization}/billing/plans`}>Change plan</a>}>
            <Limits env={env} project={project} />
          </Card>
        </div>
      )}
    </Loading>
  </>;
}
