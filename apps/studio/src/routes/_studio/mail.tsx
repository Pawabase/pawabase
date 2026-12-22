import { createFileRoute } from "@tanstack/react-router";
import { SectionPage } from "@/app/routing/section-page";
import Page from "@/features/mail/MailPage";

export const Route = createFileRoute("/_studio/mail")({
  staticData: { section: "mail" },
  component: () => <SectionPage Page={Page} />,
});
