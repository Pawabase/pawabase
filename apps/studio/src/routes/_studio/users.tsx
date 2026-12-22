import { createFileRoute } from "@tanstack/react-router";
import { SectionPage } from "@/app/routing/section-page";
import Page from "@/features/users/UsersPage";

export const Route = createFileRoute("/_studio/users")({
  staticData: { section: "users" },
  component: () => <SectionPage Page={Page} />,
});
