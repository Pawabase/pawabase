import { redirect } from "@tanstack/react-router";
import { connect, detectSelfHosted, forgetOperator, operatorPassword, studioSession } from "@/app/core/host";

/** Studio's chrome still lists environments; a project is one, so the list holds just it. */
export function environmentsOf(runtime: { project?: { slug: string; id: string } } | undefined) {
  const project = runtime?.project;
  return project ? [{ name: project.slug, slug: project.slug, project_id: project.id, is_default: true }] : [];
}

/**
 * What every signed-in page needs: a connection to the project and its runtime, fetched again on each visit. Without the operator's
 * password (kept for the tab) it sends the person to the sign-in screen, and back to where they were once they have signed in.
 */
export async function openProject(location: { href: string }) {
  const config = await detectSelfHosted(); // whether this is the instance's own Studio, and which project
  if (!config) throw new Error("This Studio is not connected to an instance.");
  if (!operatorPassword()) throw redirect({ to: "/login", search: { next: location.href } });
  try {
    const connected = await connect(config.project);
    const answer = await studioSession();
    const session = { ...answer, gateway_url: connected.apiUrl, runtime_name: connected.name };
    return { project: config.project, session, envs: environmentsOf(session.runtime) };
  } catch (error) {
    if ((error as { status?: number }).status === 401) {
      forgetOperator();
      throw redirect({ to: "/login", search: { next: location.href } });
    }
    throw error;
  }
}
