import { createFileRoute } from "@tanstack/react-router";
import { get } from "@/app/core/api";
import { SectionPage } from "@/app/routing/section-page";
import Page from "@/features/flows/FlowEditorPage";

export const Route = createFileRoute("/_studio/flows/$name")({
  staticData: { section: "flows" },
  loader: async ({ params }) => {
    const [blocks, flow] = await Promise.all([get("/blocks"), params.name === "new" ? null : get(`/flows/${params.name}`)]);
    return { flow, blocks: blocks?.data ?? blocks };
  },
  component: () => <SectionPage Page={Page} />,
});
