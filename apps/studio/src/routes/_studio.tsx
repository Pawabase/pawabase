import { useMemo } from "react";
import { type ErrorComponentProps, Outlet, createFileRoute, useMatches, useRouter, useRouterState } from "@tanstack/react-router";
import { PageProvider } from "@/app/core/nav";
import { pageGap } from "@/app/core/engine";
import { ErrorBoundary } from "@/app/routing/boundaries";
import { FrameSlot, StudioFrame } from "@/app/shell/Layout";
import PageLoader from "@/app/shell/PageLoader";
import StatusPage, { kindOf } from "@/app/shell/StatusPage";
import { openProject } from "@/app/routing/session";
import { onCloud } from "@/app/core/host";
import { changed } from "@/app/core/reads";
import { projectAddress } from "@/app/core/address";
import PageGap from "@/shared/components/PageGap";
import NotFound from "@/app/errors/NotFound";
import Unavailable from "@/app/errors/Unavailable";

/**
 * Everything behind the operator's sign-in: the frame (top bar, sidebar, terminal, guide) is mounted once and stays, and each page's
 * content goes into its slot. Opening a project happens here, before any page's own data is asked for.
 */
export const Route = createFileRoute("/_studio")({
  beforeLoad: ({ location }) => openProject(location),
  pendingMs: 0,
  pendingMinMs: 500,
  pendingComponent: () => <PageLoader label="Opening your project" />,
  errorComponent: OpenFailed,
  notFoundComponent: () => <NotFound />,
  component: StudioLayout,
});

/** Why a project refuses a session that was made a moment ago. Already expired means two clocks disagree. */
function refusedLead(error: unknown) {
  if (/expired/i.test(`${(error as { code?: string }).code} ${(error as Error).message}`))
    return "You're still signed in. The project says your session has already expired, so its clock and Cloud's don't match. If Cloud runs on your computer, set your computer's clock and try again.";
  return "You're still signed in, but the project didn't accept your session. Try again in a minute.";
}

/** The project could not be opened at all: a page of its own, with Try again. */
function OpenFailed({ error }: ErrorComponentProps) {
  const router = useRouter();
  const kind = kindOf(error);
  const refused = Number((error as { status?: number }).status) === 401; // by the project's server: the person is still signed in to Cloud
  const org = onCloud ? projectAddress(window.location.pathname)?.org : undefined;
  return (
    <StatusPage
      kind={kind}
      error={error}
      title={refused ? "This project refused the connection" : kind === "error" ? "Studio couldn't open this project" : undefined}
      lead={refused ? refusedLead(error) : kind === "error" ? "Something went wrong while connecting to it. Your project and its data are safe." : undefined}
      onRetry={() => { changed(); router.invalidate(); }}
      home={org ? `/${org}/projects` : "/"}
      homeLabel={org ? "Back to projects" : "Reload"}
    />
  );
}

function StudioLayout() {
  const { project, session, envs } = Route.useRouteContext();
  const matches = useMatches();
  const url = useRouterState({ select: (state) => state.location.href });
  const leaf = matches[matches.length - 1];
  const page = useMemo(() => {
    const data = (leaf?.loaderData ?? {}) as Record<string, unknown>;
    const section = leaf?.staticData?.section;
    const kind = leaf?.staticData?.kind ?? null;
    return { url, key: leaf?.id ?? url, props: { ...session, studioProject: project, envs, env: project, section, kind, ...data } };
  }, [session, project, envs, leaf, url]);
  const gap = pageGap(page.props.section, page.props.engine);
  return (
    <PageProvider value={page}>
      <StudioFrame />
      <FrameSlot>
        <ErrorBoundary resetKey={page.key}>
          {gap ? <PageGap gap={gap} /> : <Outlet />}
        </ErrorBoundary>
      </FrameSlot>
    </PageProvider>
  );
}

export { Unavailable };
