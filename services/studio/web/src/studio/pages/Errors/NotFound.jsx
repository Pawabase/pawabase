import Layout from "../../components/Layout";
import StatusPage from "../../../components/StatusPage";
import { projectAddress } from "../../../../studio-address.js";

/** An address in Studio that leads nowhere: inside Studio's frame, with a way back to the project's overview. */
export default function NotFound({ message }) {
  const project = projectAddress(window.location.pathname);
  const home = project ? `/${project.org}/${project.slug}` : "/";
  return (
    <Layout title="Not found">
      <StatusPage kind="not-found" fill={false} lead={message && message !== "Not found" ? message : undefined} home={home} homeLabel="Back to the project" />
    </Layout>
  );
}
