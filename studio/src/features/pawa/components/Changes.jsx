import { useState } from "react";
import { Button, cn } from "@/shared/ui";
import { Link } from "@/app/core/nav";
import { Icon } from "@/shared/components/icons";
import { inline } from "@/features/pawa/components/Reply";
import { CodeDiff } from "@/features/pawa/components/Diff";
import { Rule } from "@/features/pawa/components/Rule";
import { DONE, VERB, iconOf, nounOf, placeOf, readLine } from "@/features/pawa/lib/words";

const group = "px-3 py-2";
const label = "mb-1 block text-xs text-faint";

/** What a change contains: its columns, then who may use its API, then anything else. */
function ChangeLines({ lines, failed }) {
  if (!lines?.length) return null;
  const read = failed ? lines.map((text) => ({ kind: "note", text })) : lines.map(readLine);
  const columns = read.filter((l) => l.kind === "column");
  const api = read.filter((l) => l.kind === "api");
  const rest = read.filter((l) => l.kind === "note" || l.kind === "warning");
  return (
    <div className="divide-y divide-line rounded-control bg-panel shadow-panel">
      {columns.length > 0 && (
        <div className={group}>
          <span className={label}>Columns</span>
          <ul className="m-0 flex list-none flex-col gap-1 p-0">
            {columns.map((c, i) => (
              <li key={i} className="flex items-baseline gap-2 text-ui-sm">
                <span className={cn("min-w-0 font-mono text-xs break-words", c.sign === "-" ? "text-faint line-through" : "text-fg")}>{c.name}</span>
                {c.sign === "~" && <span className="text-xs text-faint">changed</span>}
                <span className="ml-auto shrink-0 text-right text-xs text-muted">{c.sign === "-" ? "removed" : c.type}</span>
                {c.extra && c.sign !== "-" && <span className="max-w-[45%] text-right text-xs break-words text-faint">{c.extra}</span>}
              </li>
            ))}
          </ul>
        </div>
      )}
      {api.length > 0 && (
        <div className={group}>
          <span className={label}>API access</span>
          <dl className="m-0 grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-1 text-ui-sm">
            {api.map((a, i) => (
              <div key={i} className="contents">
                <dt className="text-muted capitalize">{a.op}</dt>
                <dd className={cn("m-0 text-right break-words", a.who === "off" ? "text-faint" : "text-fg")}>{a.who}</dd>
              </div>
            ))}
          </dl>
        </div>
      )}
      {rest.length > 0 && (
        <ul className={cn(group, "m-0 flex list-none flex-col gap-1 text-ui-sm")}>
          {rest.map((l, i) => <li key={i} className={cn("break-words whitespace-pre-wrap", failed ? "text-danger" : l.kind === "warning" ? "text-warn" : "text-muted")}>{l.text}</li>)}
        </ul>
      )}
    </div>
  );
}

function Name({ change, words }) {
  const place = change.ok && !change.undone && !["delete", "run"].includes(change.action) && placeOf(change.kind, change.name);
  return (
    <span className="min-w-0 flex-1 truncate text-ui-sm">
      <span className="text-muted">{words} </span>
      {place ? <Link href={place} className="font-medium-plus text-fg no-underline hover:underline">{change.name}</Link> : <b className="font-medium-plus text-fg">{change.name}</b>}
    </span>
  );
}

const card = "shrink-0 overflow-hidden rounded-card border border-edge bg-surface p-[3px]";

/** One change it made: what, and Undo. What it contains opens under it; a change that failed says why at once. */
export function Made({ change, onUndo, busy }) {
  const failed = !change.ok;
  const [open, setOpen] = useState(failed);
  const more = change.lines?.length > 0;
  const noun = nounOf(change.kind);
  return (
    <div className={cn(card, failed && "border-danger/30")}>
      <div className="flex min-h-8 items-center gap-2 pr-1 pl-2">
        <Icon name={failed ? "x" : iconOf(change.kind)} size={14} className={cn("shrink-0", failed ? "text-danger" : "text-muted")} />
        <Name change={change} words={failed ? `Couldn't ${(VERB[change.action] || "change").toLowerCase()} ${noun}` : `${DONE[change.action]} ${noun}`} />
        {change.undone ? <span className="pr-2 text-xs text-faint">Undone</span>
          : !failed && change.can_undo && <Button size="sm" variant="ghost" busy={busy} onClick={onUndo} title="Put it back as it was">Undo</Button>}
        {more && <Button size="icon-sm" variant="ghost" aria-expanded={open} aria-label={open ? "Hide what changed" : "Show what changed"} onClick={() => setOpen(!open)}><Icon name={open ? "chevronUp" : "chevronDown"} size={13} /></Button>}
      </div>
      {open && more && <div className="mt-[3px]"><ChangeLines lines={change.lines} failed={failed} /></div>}
    </div>
  );
}

/** Changes waiting for a yes: each with its columns, its code beside what is there now, or who its rule lets in. */
export function Proposal({ batch, onDecide, busy }) {
  const forGood = batch.changes.filter((c) => c.for_good);
  const alone = batch.changes.length === 1;
  return (
    <section aria-label="Waiting for your yes" className="rounded-lg border border-line-strong bg-canvas p-3">
      <p className="m-0 text-ui leading-snug font-medium-plus text-fg">{inline(batch.summary || "Proposed changes")}</p>
      <div className="mt-2.5 flex flex-col gap-2">{batch.changes.map((change, i) => <Proposed key={i} change={change} opened={alone} />)}</div>
      {forGood.length > 0 && <p className="mt-2.5 mb-0 text-ui-sm text-danger">{forGood.length === batch.changes.length ? "This can't be undone." : `${forGood.map((c) => c.name).join(", ")}: this part can't be undone.`}</p>}
      <div className="mt-3 flex flex-wrap items-center gap-1.5">
        <Button size="sm" variant={forGood.length ? "danger" : "primary"} busy={busy === "yes"} disabled={Boolean(busy)} onClick={() => onDecide(true)}>{alone ? "Make this change" : `Make ${batch.changes.length} changes`}</Button>
        <Button size="sm" variant="ghost" busy={busy === "no"} disabled={Boolean(busy)} onClick={() => onDecide(false)}>No</Button>
        <Button size="sm" variant="ghost" className="ml-auto" busy={busy === "auto"} disabled={Boolean(busy)} onClick={() => onDecide(true, "auto")} title="Make these, and stop asking in this conversation">Yes to everything</Button>
      </div>
    </section>
  );
}

function Proposed({ change, opened }) {
  const code = change.code && Object.keys(change.code).length > 0;
  const more = code || change.condition || change.lines?.length > 0;
  const [open, setOpen] = useState(opened || !code);
  return (
    <div className={card}>
      <div className="flex min-h-8 items-center gap-2 pr-1 pl-2">
        <Icon name={iconOf(change.kind)} size={14} className="shrink-0 text-muted" />
        <Name change={change} words={`${VERB[change.action]} ${nounOf(change.kind)}`} />
        {more && <Button size="icon-sm" variant="ghost" aria-expanded={open} aria-label={open ? "Hide what changes" : "Show what changes"} onClick={() => setOpen(!open)}><Icon name={open ? "chevronUp" : "chevronDown"} size={13} /></Button>}
      </div>
      {open && more && (
        <div className="mt-[3px] flex flex-col gap-1.5">
          <ChangeLines lines={change.lines} />
          {code && <CodeDiff code={change.code} was={change.was} />}
          {change.condition && <Rule condition={change.condition} />}
        </div>
      )}
    </div>
  );
}
