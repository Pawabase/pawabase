import { useMemo, useState } from "react";
import { Icon } from "@/shared/components/icons";
import { cn, Popover } from "@/shared/ui";

/** How many tags the list shows before the rest are reached by searching. */
const SHOWN = 30;

/**
 * Filter by tag without a wall of chips: one button opens a searchable list (most used first, capped, so ten tags or a thousand
 * look the same), and the chosen tags sit beside it as removable pills. ``counts`` is ``[{ tag, count }]``.
 */
export default function TagFilter({ counts, chosen, onToggle, onClear }) {
  const [find, setFind] = useState("");
  const matches = useMemo(() => {
    const word = find.trim().toLowerCase();
    return counts.filter(({ tag }) => !word || tag.includes(word));
  }, [counts, find]);
  if (counts.length === 0) return null;
  return (
    <>
      <Popover
        label="Filter by tag"
        width={260}
        maxHeight={380}
        trigger={(props) => (
          <button
            type="button"
            {...props}
            className={cn("inline-flex h-control cursor-pointer items-center gap-1.5 rounded-control border bg-transparent px-2.5 text-ui text-muted transition-colors duration-150 hover:bg-hover hover:text-fg aria-expanded:bg-hover", chosen.length ? "border-brand text-brand-fg" : "border-line")}
          >
            <Icon name="tag" size={14} />Tags{chosen.length > 0 && <b className="font-semibold">{chosen.length}</b>}<Icon name="chevronDown" size={13} className="text-faint" />
          </button>
        )}
      >
        {() => (
          <div className="flex max-h-[360px] flex-col">
            <div className="relative flex items-center border-b border-line p-2 [&>svg]:pointer-events-none [&>svg]:absolute [&>svg]:left-4 [&>svg]:text-faint [&_input]:pl-8">
              <Icon name="search" size={14} />
              <input autoFocus value={find} onChange={(e) => setFind(e.target.value)} placeholder={`Find among ${counts.length} tags`} aria-label="Find a tag" />
            </div>
            <ul className="m-0 min-h-0 flex-1 list-none overflow-y-auto p-1">
              {matches.slice(0, SHOWN).map(({ tag, count }) => (
                <li key={tag}>
                  <label className="flex cursor-pointer items-center gap-2 rounded-control px-2 py-1.5 text-ui text-fg hover:bg-hover [&_input]:size-3.5 [&_input]:accent-brand">
                    <input type="checkbox" checked={chosen.includes(tag)} onChange={() => onToggle(tag)} />
                    <span className="min-w-0 flex-1 truncate">{tag}</span>
                    <span className="text-xs text-faint">{count}</span>
                  </label>
                </li>
              ))}
              {matches.length === 0 && <li className="px-2 py-3 text-ui-sm text-muted">No tag called “{find}”.</li>}
              {matches.length > SHOWN && <li className="px-2 py-2 text-xs text-faint">{matches.length - SHOWN} more: type to narrow the list.</li>}
            </ul>
            {chosen.length > 0 && <button type="button" onClick={onClear} className="cursor-pointer border-0 border-t border-line bg-transparent px-3 py-2 text-left text-ui-sm text-muted hover:text-fg">Clear tags</button>}
          </div>
        )}
      </Popover>
      {chosen.map((tag) => (
        <span key={tag} className="inline-flex h-7 items-center gap-1 rounded-full border border-brand bg-brand-soft pr-1 pl-2.5 text-xs text-brand-fg">
          {tag}
          <button type="button" aria-label={`Remove ${tag} filter`} onClick={() => onToggle(tag)} className="cursor-pointer border-0 bg-transparent px-1 text-base leading-none text-brand-fg">×</button>
        </span>
      ))}
    </>
  );
}
