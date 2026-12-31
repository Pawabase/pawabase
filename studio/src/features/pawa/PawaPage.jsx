import { cloudOnly, WHY } from "@/shared/components/CloudOnly";
import Layout from "@/app/shell/Layout";
import Conversation from "@/features/pawa/components/Conversation";

/** Pawa with the whole page to itself: the same conversation as in its panel. */
function PawaPage({ env }) {
  return (
    <Layout title="Pawa" full>
      <Conversation env={env} page />
    </Layout>
  );
}

export default cloudOnly(PawaPage, { title: "Pawa", why: WHY.pawa });
