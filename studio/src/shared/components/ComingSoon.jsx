import Layout from "@/app/shell/Layout";
import { EmptyState } from "@/shared/components/ui";

/** A page that is on its way: what it will be, in the page's place. Take the wrapper off its route, and its "Soon" in the sidebar (`PAGE_STAGE`), when it is ready. */
export function comingSoon({ title, what }) {
  return function Soon() {
    return (
      <Layout title={title}>
        <EmptyState title={`${title}: coming soon`}>{what}</EmptyState>
      </Layout>
    );
  };
}
