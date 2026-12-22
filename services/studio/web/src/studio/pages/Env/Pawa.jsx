import Layout from "../../components/Layout";
import Builder from "../../components/Builder";

/** Pawa: one conversation, like a chat. Apps are connected from the message box; tasks are made and managed by asking. */
export default function PawaPage({ env }) {
  return (
    <Layout title="Pawa" full>
      <Builder env={env} page />
    </Layout>
  );
}
