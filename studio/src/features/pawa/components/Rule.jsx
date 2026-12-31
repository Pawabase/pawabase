import { useMemo } from "react";
import { useApi } from "@/app/core/api";
import { PolicyTry } from "@/features/definitions/PolicyTry";

/** A rule and who it lets in. The project's own policies are read too, because a rule may name them. */
export function Rule({ condition }) {
  const saved = useApi("/policies");
  const policies = useMemo(() => Object.fromEntries((saved.data?.data || []).map((p) => [p.name, p.condition])), [saved.data]);
  return <PolicyTry value={condition} policies={policies} />;
}
