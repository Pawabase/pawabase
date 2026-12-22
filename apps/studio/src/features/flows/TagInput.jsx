import { useState } from "react";
import { addTags } from "@/features/flows/lib/flowTags";

/** Tags on a flow: the ones set, each removable, and a box that takes a new one on Enter or a comma. `known` suggests tags used by other flows. */
export default function TagInput({ tags, onChange, known = [] }) {
  const [typed, setTyped] = useState("");
  const commit = () => {
    if (typed.trim()) onChange(addTags(tags, typed));
    setTyped("");
  };
  return (
    <div className="flex flex-wrap items-center gap-1.5 [&_input]:min-w-[100px] [&_input]:flex-1">
      {tags.map((tag) => (
        <span key={tag} className="inline-flex h-6 items-center gap-1 rounded-full border border-line-strong bg-surface pr-1 pl-2 text-xs whitespace-nowrap text-fg">
          {tag}
          <button type="button" aria-label={`Remove tag ${tag}`} className="cursor-pointer border-0 bg-transparent px-0.5 text-base leading-none text-faint hover:text-fg" onClick={() => onChange(tags.filter((t) => t !== tag))}>×</button>
        </span>
      ))}
      <input
        value={typed}
        list="flow-known-tags"
        placeholder={tags.length ? "Add another" : "Add a tag"}
        aria-label="Add a tag"
        onChange={(e) => setTyped(e.target.value.endsWith(",") ? (onChange(addTags(tags, e.target.value)), "") : e.target.value)}
        onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); commit(); } }}
        onBlur={commit}
      />
      <datalist id="flow-known-tags">{known.filter((t) => !tags.includes(t)).map((t) => <option key={t} value={t} />)}</datalist>
    </div>
  );
}
