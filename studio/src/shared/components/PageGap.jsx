import Layout from "@/app/shell/Layout";
import { EmptyState } from "@/shared/components/ui";

/** A page this project's database or setup leaves out: what is missing and why, inside Studio's frame. *gap* is from ``pageGap``. */
export default function PageGap({ gap }) {
  return (
    <Layout title={gap.title}>
      <EmptyState title={gap.title}>{gap.why}</EmptyState>
    </Layout>
  );
}
