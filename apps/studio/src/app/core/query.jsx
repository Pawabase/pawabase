import { QueryClient, useMutation, useQueryClient } from "@tanstack/react-query";
import { Loading, useTask, useToast } from "@/shared/dashboard/ui";

export const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false, refetchOnWindowFocus: false, staleTime: 5_000 } } });

/** Studio's <Loading> for a react-query result. */
export function Q({ query, empty, children }) {
  return <Loading state={{ loading: query.isPending, data: query.data, error: query.error }} empty={empty}>{children}</Loading>;
}

/**
 * A mutation that toasts its outcome and refreshes the queries named in `invalidate`. While it runs it is a task in the tray (after
 * a moment, so quick ones stay quiet); `label` names it there, as text or `(vars) => text`.
 */
export function useDo(fn, { success, invalidate = [], then, label } = {}) {
  const toast = useToast();
  const track = useTask();
  const client = useQueryClient();
  return useMutation({
    mutationFn: (vars) => track(typeof label === "function" ? label(vars) : label, () => fn(vars)),
    onSuccess: (result, vars) => {
      if (success) toast(typeof success === "function" ? success(result, vars) : success);
      invalidate.forEach((key) => client.invalidateQueries({ queryKey: key }));
      then?.(result, vars);
    },
    onError: (error) => {
      toast(error.message || "Something went wrong", "error");
      // Not enough credits for a server, a bigger size, a replica or more storage: open Billing with "Buy credits" set to what is needed.
      const org = window.location.pathname.split("/").filter(Boolean)[0];
      if (error.code === "credits_needed" && error.details?.buy && org) {
        window.setTimeout(() => { window.location.href = `/${org}/billing?buy=${error.details.buy}`; }, 1200);
      }
    },
  });
}
