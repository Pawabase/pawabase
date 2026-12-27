import { createFileRoute } from "@tanstack/react-router";
import { SectionPage } from "@/app/routing/section-page";
import Page from "@/features/enterprise-sign-in/EnterpriseSignInPage";

export const Route = createFileRoute("/_studio/sso")({
  staticData: { section: "sso" },
  component: () => <SectionPage Page={Page} />,
});
