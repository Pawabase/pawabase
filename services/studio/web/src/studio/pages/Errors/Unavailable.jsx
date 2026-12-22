import Layout from "../../components/Layout";
import StatusPage, { kindOf } from "../../../components/StatusPage";
import { projectAddress } from "../../../../studio-address.js";

/** A page whose data could not be loaded: inside Studio's frame, with Try again. */
export default function Unavailable({ message, status }) {
  const project = projectAddress(window.location.pathname);
  const home = project ? `/${project.org}/${project.slug}` : "/";
  const error = { message, status };
  const kind = kindOf(error);
  return (
    <Layout title="Unavailable">
      <StatusPage
        kind={kind === "error" ? "unavailable" : kind}
        error={error}
        fill={false}
        lead={kind === "offline" ? undefined : "This part of your project could not be loaded just now. Your data is safe; try again in a moment."}
        home={home}
        homeLabel="Back to the project"
      />
    </Layout>
  );
}
