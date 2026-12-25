import { hasFlowrun, useEngine } from "@/app/core/engine";
import { Link } from "@/app/core/nav";
import Layout, { envHref } from "@/app/shell/Layout";
import { EmptyState, PageHead } from "@/shared/components/ui";
import { buttonClass } from "@/shared/ui/controls";

/** Functions are not built yet: the page says so, and where to do that work today. */
export default function Functions({ env }) {
  const flows = hasFlowrun(useEngine());
  return (
    <Layout title="Functions">
      <PageHead title="Functions" />
      <EmptyState title="Functions are coming soon" action={flows && <Link className={buttonClass("secondary", "md")} href={envHref(env, "flows")}>Open flows</Link>}>
        You'll be able to run your own code in this project.{flows && " Until then, a flow can answer a request, react to an event or run on a schedule."}
      </EmptyState>
    </Layout>
  );
}
