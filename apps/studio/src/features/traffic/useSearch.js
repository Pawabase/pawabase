import { useCallback, useContext, useEffect, useRef, useState } from "react";
import { Refresh, tw } from "@/features/traffic/api";

/** A searched list that refreshes from the top and grows downwards. A refresh keeps what "Load older" already brought. */
export function useSearch(env, path, params, paused) {
  const [state, setState] = useState({ data: [], next: null, facets: null, error: null, loading: true });
  const { live } = useContext(Refresh);
  const key = JSON.stringify([env, path, params]);
  const run = useRef(0);
  const older = useRef(false);
  const load = useCallback(async (before) => {
    const mine = before ? run.current : ++run.current;
    try {
      const answer = await tw(env, path, { params: { ...params, limit: 100, before } });
      if (mine !== run.current) return;
      if (before) older.current = true;
      setState((now) => ({ data: before ? [...now.data, ...answer.data] : answer.data, next: answer.next, facets: answer.facets || (before ? now.facets : null), error: null, loading: false }));
    } catch (error) {
      if (mine === run.current) setState((now) => ({ ...now, error, loading: false }));
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);
  useEffect(() => {
    older.current = false;
    setState((now) => ({ ...now, loading: true }));
    load();
    if (!live || paused) return undefined;
    const timer = setInterval(() => { if (!older.current) load(); }, 3000);
    return () => clearInterval(timer);
  }, [load, live, paused]);
  return { ...state, more: () => load(state.next) };
}
