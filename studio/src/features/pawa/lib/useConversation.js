import { useCallback, useEffect, useRef, useState } from "react";
import { fn } from "@/app/cloud/pawabase";
import { readAgain } from "@/app/core/reads";
import { useToast } from "@/shared/ui";
import { readPages } from "@/features/pawa/lib/state";

/** While it works, how often the conversation is read. */
const POLL_MS = 700;
/** A conversation left alone this long is not picked up again by itself. It is still in the list. */
const STALE_MS = 6 * 60 * 60 * 1000;

const key = (project) => `pawabase.pawa.${project}`;
const remembered = (project) => { try { return localStorage.getItem(key(project)) || null; } catch { return null; } };
const remember = (project, id) => {
  try { id ? localStorage.setItem(key(project), id) : localStorage.removeItem(key(project)); } catch { /* lasts for this tab */ }
};

/** One conversation with Pawa: it lives on the server, so this only reads it, and sends what the person says and decides. */
export function useConversation(project) {
  const toast = useToast();
  const [info, setInfo] = useState(null);
  const [id, setId] = useState(() => remembered(project));
  const [session, setSession] = useState(null);
  const [mode, setMode] = useState("ask");
  const [saying, setSaying] = useState(""); // sent, not answered for yet
  const [busy, setBusy] = useState("");
  const made = useRef(null); // how many changes there were, to know when the page under it is out of date
  const picked = useRef(false); // the person chose this conversation, so its age does not matter
  const shown = useRef(id); // answers for a conversation no longer shown are dropped
  shown.current = id;

  const loadInfo = useCallback(() => fn("pawa.overview", { project }).then(setInfo).catch(() => setInfo((was) => was ?? { available: false, data: [] })), [project]);
  useEffect(() => { loadInfo(); }, [loadInfo]);

  const open = (next, chosen = true) => { picked.current = chosen; made.current = null; remember(project, next); setId(next); setSession(null); };

  const load = useCallback(async () => {
    if (!id) return;
    try {
      const found = await fn("pawa.show", { project, session: id });
      if (shown.current !== id) return;
      if (!picked.current && found.status === "idle" && Date.now() - new Date(found.updated_at) > STALE_MS) return open(null);
      if (made.current === null) setMode(found.mode);
      setSession(found);
    } catch (error) {
      if (error.status === 404 && shown.current === id) open(null);
    }
  }, [project, id]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { load(); }, [load]);

  const status = session?.status;
  const running = status === "running";
  useEffect(() => {
    if (!running) return undefined;
    let timer;
    let here = true;
    const again = async () => { await load(); if (here) timer = window.setTimeout(again, POLL_MS); };
    timer = window.setTimeout(again, POLL_MS);
    return () => { here = false; window.clearTimeout(timer); };
  }, [running, load]);
  // a failed run gives its message back, so what is left is read again when it ends
  useEffect(() => { if (status === "failed" || status === "idle") loadInfo(); }, [status, loadInfo]);
  // it changed something: the page underneath shows it
  useEffect(() => {
    if (!session) return;
    const count = session.changes.filter((c) => c.ok && !c.undone).length;
    if (made.current !== null && made.current !== count) readAgain();
    made.current = count;
  }, [session]);

  const attempt = async (what, work, words) => {
    if (busy) return null;
    setBusy(what);
    try {
      const answer = await work();
      if (answer?.id) setSession(answer);
      return answer ?? true;
    } catch (error) {
      toast(error.message || words, "error");
      return null;
    } finally {
      setBusy("");
    }
  };

  /** Send *words*, with the open page unless `alone`. True when it was sent. */
  const send = async (words, { page, alone = false } = {}) => {
    const message = words.trim();
    if (!message || busy || running) return false;
    setSaying(message);
    const body = { project, message, mode, ...(!alone && { page: { ...page, ...readPages() } }) };
    const answer = await attempt("send", () => (session && id ? fn("pawa.send", { ...body, session: id }) : fn("pawa.start", body)), "Pawa couldn't take that.");
    setSaying("");
    if (answer && answer.id !== id) { picked.current = true; remember(project, answer.id); setId(answer.id); }
    loadInfo();
    return Boolean(answer);
  };

  const decide = (yes, next) => attempt(next || (yes ? "yes" : "no"), async () => {
    const answer = await fn("pawa.decide", { project, session: id, decisions: Object.fromEntries((session.pending || []).map((b) => [b.id, yes])), ...(next && { mode: next }) });
    if (next) setMode(next);
    return answer;
  }, "That didn't go through.");

  return {
    info, id, session, mode, saying, busy, running, send, decide, open,
    waiting: status === "waiting" ? session.pending || [] : [],
    undo: (change) => attempt(`undo:${change}`, () => fn("pawa.undo", { project, session: id, change }), "It couldn't be undone."),
    stop: () => attempt("stop", () => fn("pawa.stop", { project, session: id }), "It couldn't be stopped."),
    forget: async (gone) => {
      if (!(await attempt(`forget:${gone}`, async () => { await fn("pawa.forget", { project, session: gone }); }, "It couldn't be deleted."))) return;
      if (gone === id) open(null);
      loadInfo();
    },
    // going to Auto while changes wait means "go ahead"
    changeMode: (next) => { if (next === "auto" && status === "waiting") decide(true, "auto"); else setMode(next); },
  };
}

