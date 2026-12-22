import Layout from "@/app/shell/Layout";
import Builder from "@/features/pawa/components/Builder";

/** Pawa: one conversation, like a chat. Apps are connected from the message box; tasks are made and managed by asking. */
export default function PawaPage({ env }) {
  return (
    <Layout title="Pawa" full>
      <Builder env={env} page />
    </Layout>
  );
}
