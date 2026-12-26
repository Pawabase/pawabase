import { redirect } from "@tanstack/react-router";
import { connect, detectSelfHosted, forgetOperator, onCloud, operatorPassword, studioSession } from "@/app/core/host";
import { projectAddress } from "@/app/core/address";
import { engineOf } from "@/app/core/engine";
import { setPlan } from "@/app/core/plan";
import { enterOrg, getSession, onSession } from "@/app/cloud/pawabase";
import { isSignedOut, signInAgain } from "@/app/shell/StatusPage";

/** Studio's chrome still lists environments; a project is one, so the list holds just it. */
export function environmentsOf(runtime: { project?: { slug: string; id: string } } | undefined) {
  const project = runtime?.project;
  return project ? [{ name: project.slug, slug: project.slug, project_id: project.id, is_default: true }] : [];
}

let signedInTo: string | null = null; // the organization this tab has entered

/** On Cloud: the person is signed in to the dashboard (its session is shared), the address names the organization and project. */
async function openCloudProject() {
  const address = projectAddress(window.location.pathname);
  if (!address) {
    window.location.replace("/");
    return new Promise<never>(() => {});
  }
  if (!getSession()) {
    signInAgain();
    return new Promise<never>(() => {});
  }
  if (signedInTo === null) onSession((session) => { if (!session) signInAgain(); }); // signed out in another tab, or it could not be renewed
  if (signedInTo !== address.org) {
    try {
      await enterOrg(address.org);
      signedInTo = address.org;
    } catch (error) {
      if (isSignedOut(error)) signInAgain();
      else window.location.replace("/orgs");
      return new Promise<never>(() => {});
    }
  }
  let connected;
  try {
    connected = await connect(address.slug);
  } catch (error) {
    if (isSignedOut(error)) {
      signInAgain();
      return new Promise<never>(() => {});
    }
    throw error;
  }
  // From here it is the project's server that answers. When it refuses (401), the person is still signed in to Cloud: sending them to
  // the sign-in page would only bring them back here, for ever. The error page says what happened instead (`OpenFailed`).
  const answer = await studioSession();
  setPlan(answer.plan);
  const engine = await engineOf(answer);
  const session = { ...answer, engine, gateway_url: connected.apiUrl, runtime_name: connected.name };
  return { project: address.slug, session, envs: environmentsOf(session.runtime) };
}

/**
 * What every signed-in page needs: a connection to the project and its runtime, fetched again on each visit. On Cloud the person is already signed
 * in to the dashboard. On an instance's own Studio, without the operator's password (kept for the tab) it sends the person to the sign-in screen,
 * and back to where they were once they have signed in.
 */
export async function openProject(location: { href: string }) {
  if (onCloud) return openCloudProject();
  const config = await detectSelfHosted(); // whether this is the instance's own Studio, and which project
  if (!config) throw new Error("This Studio is not connected to an instance.");
  if (!operatorPassword()) throw redirect({ to: "/login", search: { next: location.href } });
  try {
    const connected = await connect(config.project);
    const answer = await studioSession();
    setPlan(answer.plan);
    const engine = await engineOf(answer);
    const session = { ...answer, engine, gateway_url: connected.apiUrl, runtime_name: connected.name };
    return { project: config.project, session, envs: environmentsOf(session.runtime) };
  } catch (error) {
    if ((error as { status?: number }).status === 401) {
      forgetOperator();
      throw redirect({ to: "/login", search: { next: location.href } });
    }
    throw error;
  }
}
