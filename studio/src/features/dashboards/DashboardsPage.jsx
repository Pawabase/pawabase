import Layout from "@/app/shell/Layout";
import { Dashboards } from "@/features/dashboards/Dashboards";

export default function DashboardsPage({ env }) {
  return (
    <Layout title="Dashboards">
      <Dashboards env={env} />
    </Layout>
  );
}
