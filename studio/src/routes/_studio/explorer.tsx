import { createFileRoute } from "@tanstack/react-router";
import { SectionPage } from "@/app/routing/section-page";
import { comingSoon } from "@/shared/components/ComingSoon";

const Page = comingSoon({
  title: "API reference",
  what: "Every address of your API, with examples you can run from here. Until then, Connect at the top of the page has the code to start with.",
});

export const Route = createFileRoute("/_studio/explorer")({
  staticData: { section: "explorer" },
  component: () => <SectionPage Page={Page} />,
});
