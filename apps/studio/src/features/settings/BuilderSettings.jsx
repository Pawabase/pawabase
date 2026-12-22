import { useEffect, useState } from "react";
import { Card, Loading, Switch, useAction } from "@/shared/components/ui";
import { fn } from "@/app/cloud/pawabase";

const naira = (kobo) => `₦${Math.round((kobo || 0) / 100).toLocaleString()}`;
const count = (n) => (n == null ? "No limit" : Number(n).toLocaleString());

function Row({ label, hint, children }) {
  return (
    <div className="flex items-baseline justify-between gap-4 py-1.5">
      <span className="text-ui text-muted">{label}{hint && <span className="block text-xs text-faint">{hint}</span>}</span>
      <span className="text-right text-ui text-fg tabular-nums">{children}</span>
    </div>
  );
}

/** Settings → AI builder: what the plan includes, what this month used, and extra messages paid from the balance. */
export default function BuilderSettings({ slug, env }) {
  const [project, setProject] = useState(null);
  const [usage, setUsage] = useState(null);
  const [error, setError] = useState(null);
  const [run] = useAction();

  const load = async () => {
    try {
      const [detail, overview] = await Promise.all([fn("projects.get", { project: slug }), fn("pawa.overview", { project: slug }).catch(() => null)]);
      setProject(detail);
      setUsage(overview?.plan || null);
    } catch (e) { setError(e); }
  };
  useEffect(() => { load(); }, [slug, env]); // eslint-disable-line react-hooks/exhaustive-deps

  return (
    <Loading state={{ error, data: project, loading: !project && !error }}>
      {() => !project ? null : <Body project={project} usage={usage} slug={slug} run={run} reload={load} />}
    </Loading>
  );
}

export function Body({ project, usage, slug, run, reload }) {
  const builder = project.builder || {};
  const included = builder.included || 0;
  const on = !!project.settings?.builder_extra;
  const plans = `/${project.organization}/billing/plans`;
  const extra = usage?.extra;

  if (!included) {
    return (
      <div className="mx-auto flex w-full max-w-[760px] flex-col gap-5">
        <Card icon="sparkle" title="AI builder" description="Builds tables, access rules, flows and routes from a description in plain words.">
          <p className="m-0 text-ui text-muted">The builder isn't part of the {project.plan?.name || "Free"} plan. It comes with every paid plan.</p>
          <a className="text-ui text-brand-fg hover:underline" href={plans}>Choose a plan</a>
        </Card>
      </div>
    );
  }

  return (
    <div className="mx-auto flex w-full max-w-[760px] flex-col gap-5">
      <Card icon="sparkle" title="This month" description={`What the ${project.plan?.name} plan includes for this project, and what it has used. It starts again on the 1st.`}>
        <Row label="Messages included">{count(usage?.allowed ?? included)}</Row>
        <Row label="Used">{count(usage?.used ?? 0)}</Row>
        <Row label="Left">{count(usage?.left ?? included)}</Row>
        {on && <Row label="Extra messages used" hint={`${naira(builder.extra_price)} each, from the balance`}>{count(extra?.used ?? 0)}</Row>}
        <p className="m-0 pt-1 text-xs text-faint">A new conversation and each message after it count as one. Approving or undoing changes doesn't.</p>
      </Card>

      <Card icon="bolt" title="Extra messages" description="Keep building after the plan's messages run out, paid from your organization's balance.">
        <Switch
          checked={on}
          onChange={(next) => run(() => fn("projects.configure", { project: slug, builder_extra: next }), next ? "Extra messages on" : "Extra messages off").then((ok) => ok && reload())}
          label="Keep building after the allowance"
          hint={`Each message past the plan's costs ${naira(builder.extra_price)} from the balance (${naira(builder.balance)} now). They stop when the balance runs out, and at ${count(builder.extra_max)} a month.`}
        />
        {on && builder.balance <= 0 && (
          <p className="m-0 text-ui-sm text-muted">
            The balance is empty, so no extra messages can be sent. <a className="text-brand-fg hover:underline" href={`/${project.organization}/billing?buy=500000`}>Buy credits</a>
          </p>
        )}
      </Card>
    </div>
  );
}
