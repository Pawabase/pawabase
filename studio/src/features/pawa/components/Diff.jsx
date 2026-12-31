import { useMemo, useState } from "react";
import { Button, cn } from "@/shared/ui";
import { highlight } from "@/shared/ui/code";
import { counted, folded, lines } from "@/features/pawa/lib/diff";

const LONG = 24; // lines shown before "Show all"
const languageOf = (path) => (path.endsWith(".json") ? "json" : path.endsWith(".sql") ? "sql" : "ts");

/** One file as it would change: the lines that go and come, with a few around them. A new file is shown as it is. */
export function FileDiff({ path, was, code }) {
  const [all, setAll] = useState(false);
  const { shown, count, fresh } = useMemo(() => {
    const every = lines(was || "", code || "");
    return { shown: was ? folded(every) : every, count: counted(every), fresh: !was };
  }, [was, code]);
  const cut = all ? shown : shown.slice(0, LONG);
  return (
    <div className="overflow-hidden rounded-control bg-panel shadow-panel">
      <div className="flex items-center gap-2 border-b border-line px-3 py-1.5 text-xs">
        <span className="min-w-0 flex-1 truncate font-mono text-fg">{path}</span>
        {shown.length === 0 ? <span className="text-faint">No difference</span> : fresh ? <span className="text-faint">New, {shown.length} {shown.length === 1 ? "line" : "lines"}</span>
          : <span className="tabular-nums"><span className="text-ok">+{count.added}</span> <span className="text-danger">−{count.removed}</span></span>}
      </div>
      {shown.length > 0 && (
        <pre className="m-0 max-h-[420px] overflow-auto py-1.5 font-mono text-xs leading-relaxed text-fg">
          <code className="block w-max min-w-full">
            {cut.map(([sign, line], i) => (sign === "…"
              ? <span key={i} className="block bg-sunken px-3 py-0.5 text-faint">{line} unchanged</span>
              : (
                <span key={i} className={cn("block px-3 whitespace-pre", !fresh && sign === "+" && "bg-ok-soft", sign === "-" && "bg-danger-soft")}>
                  {!fresh && <span aria-hidden="true" className="mr-2 inline-block w-2 text-faint select-none">{sign}</span>}
                  {highlight(languageOf(path), line)}{line ? "" : " "}
                </span>
              )))}
          </code>
        </pre>
      )}
      {shown.length > LONG && <Button size="sm" variant="ghost" className="w-full rounded-none border-t border-line" onClick={() => setAll(!all)}>{all ? "Show less" : `Show all ${shown.length} lines`}</Button>}
    </div>
  );
}

/** Every file of a piece of code, beside what it was. */
export function CodeDiff({ code, was }) {
  return <div className="flex flex-col gap-1.5">{Object.entries(code || {}).map(([path, text]) => <FileDiff key={path} path={path} was={was?.[path]} code={text} />)}</div>;
}
