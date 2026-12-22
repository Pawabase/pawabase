import { createFileRoute } from "@tanstack/react-router";
import { get } from "@/app/core/api";
import { SectionPage } from "@/app/routing/section-page";
import Page from "@/features/overview/OverviewPage";

export const Route = createFileRoute("/_studio/")({
  staticData: { section: "overview" },
  loader: async () => ({ overview: await get("/overview") }),
  component: () => <SectionPage Page={Page} />,
});
