import Layout from "@/app/shell/Layout";
import { EmptyState, PageHead } from "@/shared/components/ui";

/** Functions are not built yet: the page says so. */
export default function Functions() {
  return (
    <Layout title="Functions">
      <PageHead title="Functions" />
      <EmptyState title="Functions are coming soon">You'll be able to write your own code and run it in this project.</EmptyState>
    </Layout>
  );
}
