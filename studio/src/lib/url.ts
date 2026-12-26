import { useNavigate, useSearch } from "@tanstack/react-router";
import { useCallback, useEffect, useRef, useState } from "react";

/** Filters and the open tab live in the address, so a page can be shared and the back button works. Changing a filter goes back to page one. */
export function useUrl() {
  const all = useSearch({ strict: false }) as Record<string, string | undefined>;
  const navigate = useNavigate();
  const set = useCallback((changes: Record<string, string | number | null | undefined>) => {
    void navigate({
      to: ".", replace: true,
      search: ((old: Record<string, string>) => {
        const next: Record<string, string> = { ...old };
        if (!("page" in changes)) delete next.page;
        for (const [name, value] of Object.entries(changes)) { if (value === null || value === undefined || value === "") delete next[name]; else next[name] = String(value); }
        return next;
      }) as never,
    });
  }, [navigate]);
  return { all, set, page: Math.max(1, Number(all.page) || 1), get: (name: string) => all[name] ?? "" };
}
/** Text that settles a moment after the last key. */
export function useSettled(value: string, onSettle: (value: string) => void, wait = 300) {
  const [text, setText] = useState(value);
  const told = useRef(value);
  useEffect(() => { if (value !== told.current) { told.current = value; setText(value); } }, [value]);
  useEffect(() => {
    if (text === told.current) return;
    const timer = setTimeout(() => { told.current = text; onSettle(text); }, wait);
    return () => clearTimeout(timer);
  }, [text, wait, onSettle]);
  return [text, setText] as const;
}
