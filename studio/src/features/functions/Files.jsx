import { useState } from "react";
import { Button, cn, IconButton, Input } from "@/shared/components/ui";

/** The file a function starts from. On the server it is `source`; the others are `files`. */
export const MAIN = "index.ts";

const NAME = /^[\w.\-[\]$]+(\/[\w.\-[\]$]+)*\.(ts|tsx|js|mjs|cjs|json)$/;

/** What is wrong with *path* as a new file beside *paths*, or nothing. */
function wrong(path, paths) {
  if (!NAME.test(path) || path.split("/").some((part) => part.startsWith("."))) return "Use a name like lib/mail.ts";
  if (path === MAIN || path === "index.js" || paths.includes(path)) return "That name is taken";
  return "";
}

/** A box for a file's name, with what is wrong under it. Enter keeps it, Escape leaves. */
function Name({ from = "", paths, onDone }) {
  const [path, setPath] = useState(from);
  const problem = path && path !== from ? wrong(path, paths) : "";
  const keep = () => onDone(path && path !== from && !problem ? path : null);
  return (
    <div className="px-2 py-1">
      <Input autoFocus value={path} aria-label="File name" placeholder="lib/mail.ts" className="h-7 font-mono text-xs"
        onChange={(e) => setPath(e.target.value.trim())} onBlur={keep}
        onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); if (!problem) keep(); } if (e.key === "Escape") onDone(null); }} />
      {problem && <p className="m-0 pt-1 text-2xs text-danger">{problem}</p>}
    </div>
  );
}

/** A function's files: pick one, add, rename or remove. The main one stays. */
export default function Files({ paths, open, broken, onOpen, onAdd, onRename, onRemove }) {
  const [naming, setNaming] = useState(null); // "" for a new file, or the path being renamed
  const done = (path) => {
    if (path) naming ? onRename(naming, path) : onAdd(path);
    setNaming(null);
  };
  return (
    <nav aria-label="Files" className="flex w-[196px] flex-none flex-col overflow-auto border-r border-line py-1 max-tablet:max-h-32 max-tablet:w-full max-tablet:border-r-0 max-tablet:border-b">
      <div className="flex items-center justify-between px-3 py-1">
        <span className="text-ui-sm text-muted">Files</span>
        <IconButton icon="plus" label="New file" size="icon-sm" onClick={() => setNaming("")} />
      </div>
      {[MAIN, ...paths].map((path) => naming === path ? <Name key={path} from={path} paths={paths} onDone={done} /> : (
        <div key={path} className={cn("group flex items-center gap-1 pr-2 hover:bg-hover", open === path && "bg-hover")}>
          <Button variant="ghost" size="sm" aria-current={open === path} onClick={() => onOpen(path)} onDoubleClick={() => path !== MAIN && setNaming(path)} title={path === MAIN ? "The function starts here" : "Double-click to rename"}
            className={cn("min-w-0 flex-1 shrink justify-start bg-transparent! font-mono text-xs", broken.includes(path) ? "text-danger" : open === path && "text-fg")}><span className="truncate">{path}</span></Button>
          {path !== MAIN && <IconButton icon="trash" label={`Remove ${path}`} size="icon-sm" className="opacity-0 group-hover:opacity-100 focus-visible:opacity-100"
            onClick={() => confirm(`Remove ${path}? It is gone from the function when you deploy.`) && onRemove(path)} />}
        </div>
      ))}
      {naming === "" && <Name paths={paths} onDone={done} />}
    </nav>
  );
}
