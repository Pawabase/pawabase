import { createFileRoute, redirect, useRouter } from "@tanstack/react-router";
import { detectSelfHosted, selfHosted, signInOperator } from "@/app/core/host";
import OperatorLogin from "@/app/shell/OperatorLogin";

export const Route = createFileRoute("/login")({
  validateSearch: (search: Record<string, unknown>) => ({ next: typeof search.next === "string" && search.next.startsWith("/") ? search.next : "/" }),
  beforeLoad: async () => {
    if (!(await detectSelfHosted())) throw redirect({ to: "/" });
  },
  component: Login,
});

function Login() {
  const { next } = Route.useSearch();
  const router = useRouter();
  const config = selfHosted();
  return (
    <OperatorLogin
      project={config?.project}
      onSignedIn={async (password: string) => {
        await signInOperator(password);
        router.history.replace(next);
      }}
    />
  );
}
