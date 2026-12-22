import { useMemo } from "react";
import { type ErrorComponentProps, Outlet, createFileRoute, useMatches, useRouter, useRouterState } from "@tanstack/react-router";
import { PageProvider } from "@/app/core/nav";
import { ArtContext } from "@/shared/components/illustrations";
import { ErrorBoundary } from "@/app/routing/boundaries";
import { FrameSlot, StudioFrame } from "@/app/shell/Layout";
import PageLoader from "@/app/shell/PageLoader";
import StatusPage, { kindOf } from "@/app/shell/StatusPage";
import { openProject } from "@/app/routing/session";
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

/** The project could not be opened at all: a page of its own, with Try again. */
function OpenFailed({ error }: ErrorComponentProps) {
  const router = useRouter();
  const kind = kindOf(error);
  return (
    <StatusPage
      kind={kind}
      error={error}
      title={kind === "error" ? "Studio couldn't open this project" : undefined}
      lead={kind === "error" ? "Something went wrong while connecting to it. Your project and its data are safe." : undefined}
      onRetry={() => router.invalidate()}
      home="/"
      homeLabel="Try again"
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
  return (
    <PageProvider value={page}>
      <ArtContext.Provider value={page.props.section}>
        <StudioFrame />
        <FrameSlot>
          <ErrorBoundary resetKey={page.key}>
            <Outlet />
          </ErrorBoundary>
        </FrameSlot>
      </ArtContext.Provider>
    </PageProvider>
  );
}

export { Unavailable };
