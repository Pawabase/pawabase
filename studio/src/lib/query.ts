import { keepPreviousData, QueryClient, useMutation, useQuery, type QueryKey, type UseQueryOptions, type UseQueryResult } from "@tanstack/react-query";
import { ApiError } from "@/api/http";
import { failed, toast } from "@/ui/overlay";

/** Asked again when a page is shown and what it has is old; on a clock only where a page says so, and never while its tab is hidden. */
export const client = new QueryClient({
  defaultOptions: { queries: { staleTime: 10_000, retry: (times, error) => times < 2 && !(error instanceof ApiError && error.status >= 400 && error.status < 500), refetchIntervalInBackground: false } },
});
/** A list keeps showing its last page while the next one loads. */
export const useList = <T, K extends QueryKey>(options: UseQueryOptions<T, Error, T, K>): UseQueryResult<T> => useQuery<T, Error, T, K>({ ...options, placeholderData: keepPreviousData } as UseQueryOptions<T, Error, T, K>);

/** Something a person does: what it refreshes, what it says after. With `form` its error is shown by the form, not in a note. */
export function useAction<Given = void, Got = unknown>(work: (given: Given) => Promise<Got>, { refresh = [], done, after, form }: { refresh?: QueryKey[]; done?: string | ((got: Got) => string); after?: (got: Got, given: Given) => void; form?: boolean } = {}) {
  const mutation = useMutation({
    mutationFn: work,
    onSuccess: async (got, given) => {
      if (done) toast(typeof done === "string" ? done : done(got));
      const all = Promise.all(refresh.map((queryKey) => client.invalidateQueries({ queryKey })));
      after?.(got, given);
      await all;
    },
    onError: (error) => { if (!form) failed(error); },
  });
  return { run: (given: Given) => mutation.mutate(given), busy: mutation.isPending, error: mutation.error, data: mutation.data, given: mutation.variables, reset: mutation.reset };
}
