import Layout from "@/app/shell/Layout";
import { selfHosted } from "@/app/core/host";
import { EmptyState } from "@/shared/components/ui";

/** What a part of Studio that needs Pawabase Cloud says on an instance you run yourself: why it is not here, not an error. */
export function CloudOnly({ title, why }) {
  return <EmptyState title={`${title} is part of Pawabase Cloud`}>{why}</EmptyState>;
}

/** The page as it is on Cloud; on a self-hosted instance, a short explanation in its place (inside Studio's frame). */
export function cloudOnly(Page, { title, why }) {
  function Gated(props) {
    if (!selfHosted()) return <Page {...props} />;
    return (
      <Layout title={title}>
        <CloudOnly title={title} why={why} />
      </Layout>
    );
  }
  Gated.displayName = `cloudOnly(${Page.displayName || Page.name || "Page"})`;
  return Gated;
}

/** Why each Cloud-only part is not here. */
export const WHY = {
  pawa: "Pawa runs on Cloud's AI service and your Cloud balance, which this instance does not connect to. Everything else in Studio works on its own.",
  agents: "Agents sign in with a Pawabase Cloud account. This instance runs on its own, so there is no account to sign in with. Call the API with its own keys instead (Settings → API keys).",
  deployments: "Cloud listens to GitHub and deploys each push. On an instance you run yourself, use pawabase functions deploy from your own pipeline.",
  backups: "Cloud keeps scheduled backups for you. On an instance you run yourself, back up the database with pg_dump on its database container and copy the files volume. If it runs on SQLite, stop it and copy its data volume.",
  usage: "Plans, limits and billing belong to Pawabase Cloud. An instance you run yourself has no plan: it uses what its own server has.",
  project: "A project's name, owner, pausing, moving and deleting are managed in Pawabase Cloud. For an instance you run yourself, they are set in its .env and compose file.",
  ai: "The builder's monthly messages are a Pawabase Cloud allowance, so there is nothing to set here.",
  updates: "Cloud updates each project's parts for you. On an instance you run yourself, pull newer images and restart the services you want updated.",
  compute: "Server size and its live metrics are a Pawabase Cloud service. Here you run the server yourself, so its size is whatever machine it is on.",
};
