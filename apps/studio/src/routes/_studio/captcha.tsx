import { createFileRoute } from "@tanstack/react-router";
import { SectionPage } from "@/app/routing/section-page";
import Page from "@/features/bot-protection/BotProtectionPage";

export const Route = createFileRoute("/_studio/captcha")({
  staticData: { section: "captcha" },
  component: () => <SectionPage Page={Page} />,
});
