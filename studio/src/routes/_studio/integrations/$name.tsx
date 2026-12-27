import { createFileRoute } from "@tanstack/react-router";
import { SectionPage } from "@/app/routing/section-page";
import { comingSoon } from "@/shared/components/ComingSoon";

const Page = comingSoon({
  title: "Integrations",
  what: "Payments, messages and the other services you use, connected in a few clicks. Until then, functions and webhooks can reach any of them.",
});

export const Route = createFileRoute("/_studio/integrations/$name")({
  staticData: { section: "integrations" },
  loader: ({ params }) => ({ integration: params.name }),
  component: () => <SectionPage Page={Page} />,
});
