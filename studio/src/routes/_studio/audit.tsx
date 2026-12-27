import { createFileRoute } from "@tanstack/react-router";
import { SectionPage } from "@/app/routing/section-page";
import Page from "@/features/audit/AuditPage";

export const Route = createFileRoute("/_studio/audit")({
  staticData: { section: "audit" },
  component: () => <SectionPage Page={Page} />,
});
