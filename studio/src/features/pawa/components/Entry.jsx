import { useState } from "react";
import { Button, DotSpinner, cn } from "@/shared/ui";
import { Icon } from "@/shared/components/icons";
import { Made } from "@/features/pawa/components/Changes";
import { Draft } from "@/features/pawa/components/Draft";
import { Reply, inline } from "@/features/pawa/components/Reply";
import { nounOf } from "@/features/pawa/lib/words";

/** What the person said. A long message (an error pasted in, say) is cut until it is opened. */
export function Said({ text, page, waiting }) {
  const [all, setAll] = useState(false);
  const long = text.length > 600 || text.split("\n").length > 10;
  const about = page?.function?.name || page?.policy?.name || page?.table?.name;
  return (
    <div className={cn("flex flex-col items-end gap-1", waiting && "opacity-60")}>
      <div className="max-w-[85%] rounded-lg bg-control px-3 py-2 text-ui leading-[1.55] break-words whitespace-pre-wrap text-fg">
        {long && !all ? `${text.split("\n").slice(0, 10).join("\n").slice(0, 600)}…` : text}
        {long && <Button size="sm" variant="link" className="mt-1 block" onClick={() => setAll(!all)}>{all ? "Show less" : "Show all"}</Button>}
      </div>
      {about && <span className="text-xs text-faint">about {about}</span>}
    </div>
  );
}

/** What it looked at, in one line. While it works the line is what it does now; afterwards it opens to the whole list. */
function Steps({ steps, now }) {
  const [open, setOpen] = useState(false);
  if (now) return <div className="flex min-w-0 items-center gap-2 text-ui-sm text-muted"><DotSpinner label={null} /><span className="truncate">{steps.at(-1)}</span></div>;
  if (steps.length === 1) return <div className="truncate text-ui-sm text-faint">{steps[0]}</div>;
  return (
    <div>
      <Button size="sm" variant="ghost" className="-ml-2 text-faint" aria-expanded={open} onClick={() => setOpen(!open)}>{steps.at(-1)}, and {steps.length - 1} more<Icon name={open ? "chevronUp" : "chevronDown"} size={12} /></Button>
      {open && <ol className="mt-1 mb-0 flex list-none flex-col gap-1 border-l border-line p-0 pl-3 text-ui-sm text-muted">{steps.map((step, i) => <li key={i} className="break-words">{step}</li>)}</ol>}
    </div>
  );
}

export function Entry({ event, last, running, changes, onUndo, busy }) {
  switch (event.type) {
    case "user": return <Said text={event.text} page={event.page} />;
    case "assistant": return <Reply text={event.text} />;
    case "note": return event.text ? <p className="m-0 text-ui leading-[1.6] break-words text-fg/90">{inline(event.text)}</p> : null;
    case "steps": return <Steps steps={event.steps} now={last && running} />;
    case "draft": return <Draft event={event} />;
    case "change": {
      const change = changes.find((c) => c.id === event.change);
      return <Made change={{ ...event, ...change, id: event.change }} busy={busy === `undo:${event.change}`} onUndo={() => onUndo(event.change)} />;
    }
    case "decision": return <p className="m-0 text-ui-sm text-faint">You said {event.approved ? "yes" : "no"}{event.summary ? <>: {inline(event.summary)}</> : "."}</p>;
    case "undone": return <p className="m-0 text-ui-sm text-faint">Undid {nounOf(event.kind)} {event.name}</p>;
    case "stopped": return <p className="m-0 text-ui-sm text-faint">You stopped it here</p>;
    case "error": return <div className="rounded-card bg-danger-soft px-3 py-2 text-ui-sm break-words text-danger">{event.text}</div>;
    default: return null;
  }
}
