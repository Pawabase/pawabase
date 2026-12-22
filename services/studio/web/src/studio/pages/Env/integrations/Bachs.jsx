import Layout, { envHref } from "../../../components/Layout";
import { Loading, PageHead } from "../../../components/ui";
import { envPath, useApi } from "../../../lib/api";
import Setup from "./bachs/Setup";
import Workspace from "./bachs/Workspace";

/** Bachs: set it up the first time, then a workspace of tabs. */
export default function Bachs({ env }) {
  const status = useApi(envPath(env, "/integrations/bachs"));
  return (
    <Layout title="Bachs" crumbs={[<a key="i" href={envHref(env, "integrations")}>integrations</a>, "bachs"]}>
      <Loading state={status}>
        {() => (status.data?.installed ? (
          <Workspace env={env} status={status.data} reload={status.reload} />
        ) : (
          <>
            <PageHead title="Bachs" description="Accept payments and know for certain that they were paid. Everything it adds is an ordinary table, flow or route you can read and change." />
            <div className="mx-auto flex w-full max-w-[920px] flex-col gap-4">
              <Setup env={env} status={status.data} reload={status.reload} />
            </div>
          </>
        ))}
      </Loading>
    </Layout>
  );
}
