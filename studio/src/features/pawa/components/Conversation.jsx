import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Button, DotSpinner, Segmented, cn } from "@/shared/ui";
import { Icon } from "@/shared/components/icons";
import { usePage } from "@/app/core/nav";
import { Left, NotOnPlan, UsedUp } from "@/features/pawa/components/Allowance";
import { BuilderAvatar, useBuilderMood } from "@/features/pawa/components/BuilderAvatar";
import { Entry, Said } from "@/features/pawa/components/Entry";
import { Proposal } from "@/features/pawa/components/Changes";
import { pageAt } from "@/features/pawa/lib/pages";
import { pageHere, setMood, taken, usePawa } from "@/features/pawa/lib/state";
import { useConversation } from "@/features/pawa/lib/useConversation";
import { grouped } from "@/features/pawa/lib/words";

const MODES = [["ask", "Ask first"], ["auto", "Go ahead"], ["plan", "Only plan"]];
const HINT = {
  ask: "Shows you each change and waits for your yes.",
  auto: "Makes changes as it goes. It still asks before anything that can't be undone.",
  plan: "Looks and suggests. Changes nothing.",
};
/** On Pawa's own page, where there is nothing else to be about. */
const STARTERS = [
  "A todo app: people sign in and only see their own tasks",
  "A blog where anyone reads and authors edit their own posts",
  "Bookings for events: refuse when an event is full, and email the person",
  "Every Monday at 9:00, email me last week's new signups and orders",
];

/**
 * A conversation with Pawa, in the panel (`page` false) or on its own page. It knows what is open: the name above the message box says
 * what goes with the message, and can be left out.
 */
export default function Conversation({ env, page = false, title, actions }) {
  const { props: { studioProject: project, section }, url } = usePage();
  const talk = useConversation(project);
  const { info, session, mode, busy, running, waiting, saying } = talk;
  const pawa = usePawa(); // also draws again when the open page changes what it says
  const [text, setText] = useState("");
  const [history, setHistory] = useState(false);
  const [without, setWithout] = useState(null); // the page left out, by its name
  const box = useRef(null);
  const list = useRef(null);
  const low = useRef(true); // the end of the conversation is in view, so it keeps following

  const around = useMemo(() => pageAt({ section, title, url }), [section, title, url]);
  const here = page ? null : { ...around, ...pageHere() };
  const alone = page || without === here.label;

  const events = useMemo(() => grouped(session?.events || []), [session?.events]);
  const end = events.at(-1);
  const plan = info?.plan;
  const notOnPlan = plan?.included === false;
  const usedUp = !notOnPlan && plan?.left === 0 && !(plan.extra?.on && plan.extra.left > 0);
  const blocked = info?.available === false || notOnPlan || usedUp;
  const empty = !events.length && !saying;
  const mood = useBuilderMood({ working: running || busy === "send", waiting: waiting.length > 0, failed: session?.status === "failed" });
  useEffect(() => { setMood(mood); return () => setMood("idle"); }, [mood]);

  const send = async (words) => {
    low.current = true;
    setHistory(false);
    const typed = text;
    if (words === text) setText("");
    if (!(await talk.send(words, { page: around.page, alone })) && words === typed) setText(typed);
  };
  // a button somewhere in Studio asked something
  useEffect(() => {
    if (!pawa.ask || !info) return;
    const { message, send: straight } = pawa.ask;
    taken();
    if (straight && !blocked && !running && !waiting.length) send(message);
    else { setText(message); box.current?.focus(); }
  }, [pawa.ask, info]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (pawa.open || page) box.current?.focus({ preventScroll: true }); }, [pawa.open, page, history]);

  useLayoutEffect(() => { if (low.current && list.current) list.current.scrollTop = list.current.scrollHeight; }, [events, waiting.length, saying, running, history]);
  useLayoutEffect(() => { // the message box grows with what is typed
    if (!box.current) return;
    box.current.style.height = "auto";
    box.current.style.height = `${Math.min(box.current.scrollHeight, 220)}px`;
  }, [text]);

  const asks = running || busy || waiting.length || blocked || text ? [] : end?.type === "assistant" && end.next?.length ? end.next : empty ? (page ? STARTERS : here.asks) : [];
  const column = page && "mx-auto w-full max-w-[760px]";

  return (
    <div className="flex h-full min-h-0 w-full flex-col">
      <header className="flex h-12 flex-none items-center gap-1 border-b border-line pr-2 pl-4">
        <BuilderAvatar size={20} mood={mood} ring className="mr-1.5" />
        <h2 className="m-0 min-w-0 flex-1 truncate text-ui font-semibold">{history ? "Conversations" : session?.title || "Pawa"}</h2>
        <Button size="icon-sm" variant="ghost" onClick={() => setHistory(!history)} title="Earlier conversations" aria-label="Earlier conversations" aria-pressed={history}><Icon name="clock" size={15} /></Button>
        <Button size="icon-sm" variant="ghost" onClick={() => { talk.open(null); setHistory(false); box.current?.focus(); }} title="New conversation" aria-label="New conversation"><Icon name="plus" size={15} /></Button>
        {actions}
      </header>

      {history ? <History talk={talk} column={column} onOpen={(id) => { low.current = true; talk.open(id); setHistory(false); }} /> : (
        <div ref={list} role="log" aria-label="Conversation" onScroll={({ currentTarget: at }) => { low.current = at.scrollHeight - at.scrollTop - at.clientHeight < 60; }} className="min-h-0 flex-1 overflow-auto overscroll-contain">
          <div className={cn("flex min-h-full flex-col gap-3.5 px-4 py-4", column)}>
            {info?.available === false && <p className="m-0 rounded-card bg-control px-3 py-2.5 text-ui-sm text-muted">Pawa isn't switched on yet.</p>}
            {info?.available && notOnPlan && <NotOnPlan />}
            {empty && !blocked && (
              <div className="mt-auto flex flex-col gap-1.5">
                <p className="m-0 text-title font-semibold tracking-[-0.01em] text-fg">{page ? "What should we build?" : "How can I help?"}</p>
                <p className="m-0 text-ui-sm leading-[1.55] text-muted">{page ? "Say it in plain words. Pawa builds it in this project and shows you each change." : "Ask about what is open, or say what to build or change."}</p>
              </div>
            )}
            {events.map((event, i) => <Entry key={i} event={event} last={i === events.length - 1} running={running} changes={session.changes} onUndo={talk.undo} busy={busy} />)}
            {saying && <Said text={saying} waiting />}
            {(running && end?.type !== "steps") || busy === "send" ? <div className="flex items-center gap-2 text-ui-sm text-muted"><DotSpinner label={null} />Thinking</div> : null}
            {waiting.map((batch) => <Proposal key={batch.id} batch={batch} busy={busy} onDecide={talk.decide} />)}
            {session?.status === "failed" && session.error && end?.type !== "error" && <div className="rounded-card bg-danger-soft px-3 py-2 text-ui-sm text-danger">{session.error}</div>}
            {usedUp && <UsedUp plan={plan} env={env} />}
            {asks.length > 0 && (
              <div className="flex flex-col items-start gap-1.5" aria-label="Suggestions">
                {asks.map((ask) => <Button key={ask} size="sm" className="h-auto max-w-full py-1.5 text-left whitespace-normal" onClick={() => send(ask)}>{ask}</Button>)}
              </div>
            )}
          </div>
        </div>
      )}

      <form onSubmit={(e) => { e.preventDefault(); send(text); }} className={cn("flex-none px-3 pb-3", page && "pb-6", column)}>
        <div className="flex flex-col gap-2 rounded-lg border border-field-line bg-field p-2 focus-within:border-line-hover">
          {!page && !blocked && (
            <div className="flex min-w-0 items-center gap-2 pl-1 text-xs text-faint">
              <span className={cn("min-w-0 truncate", alone && "line-through")}>Looking at {here.label}</span>
              <Button size="sm" variant="link" className="shrink-0 text-xs text-muted" onClick={() => setWithout(alone ? null : here.label)}>{alone ? "Add back" : "Leave out"}</Button>
            </div>
          )}
          <textarea
            ref={box}
            value={text}
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); if (!running) send(text); } }}
            rows={2}
            disabled={blocked}
            aria-label="Message to Pawa"
            placeholder={waiting.length ? "Or say what to do instead" : session ? "What next?" : page ? "Describe what you want to build" : "Ask or build something"}
            className="min-h-10 w-full resize-none border-0 bg-transparent px-1 font-sans text-ui leading-[1.55] text-fg shadow-none outline-none placeholder:text-faint hover:border-0 focus:border-0 focus:shadow-none focus:ring-0 focus-visible:shadow-none focus-visible:outline-none"
          />
          <div className="flex items-center gap-2">
            <span title={HINT[mode]}><Segmented appearance="tabs" options={MODES} value={mode} onChange={talk.changeMode} /></span>
            <span className="min-w-0 flex-1 truncate text-right"><Left plan={plan} env={env} /></span>
            {running
              ? <Button size="sm" busy={busy === "stop"} onClick={talk.stop}>Stop</Button>
              : <Button type="submit" size="icon-sm" variant="primary" busy={busy === "send"} disabled={!text.trim() || Boolean(busy) || blocked} aria-label="Send"><Icon name="arrowUp" size={14} /></Button>}
          </div>
        </div>
        {empty && !blocked && <p className="m-0 mt-1.5 px-1 text-xs text-faint">{HINT[mode]}</p>}
      </form>
    </div>
  );
}

function History({ talk, column, onOpen }) {
  const all = talk.info?.data || [];
  return (
    <div className={cn("flex min-h-0 flex-1 flex-col gap-px overflow-auto p-2", column)}>
      {all.length === 0 && <p className="m-0 p-2 text-ui-sm text-muted">No conversations yet.</p>}
      {all.map((s) => (
        <div key={s.id} className={cn("group/row flex items-center rounded-control hover:bg-hover", s.id === talk.id && "bg-press")}>
          <Button variant="ghost" className="h-auto min-w-0 flex-1 flex-col items-start gap-0.5 py-2 text-left hover:bg-transparent" onClick={() => onOpen(s.id)}>
            <span className="w-full truncate text-ui text-fg">{s.title || "Untitled"}</span>
            <span className="text-xs font-normal text-faint">{new Date(s.updated_at).toLocaleString([], { dateStyle: "medium", timeStyle: "short" })}</span>
          </Button>
          <Button size="icon-sm" variant="ghost" className="mr-1.5 opacity-0 group-hover/row:opacity-100 focus-visible:opacity-100" busy={talk.busy === `forget:${s.id}`} onClick={() => { if (confirm("Delete this conversation? What it built stays.")) talk.forget(s.id); }} title="Delete" aria-label={`Delete ${s.title || "conversation"}`}><Icon name="trash" size={13} /></Button>
        </div>
      ))}
    </div>
  );
}
