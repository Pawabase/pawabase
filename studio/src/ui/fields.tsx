import clsx from "clsx";
import { Check, ChevronDown, Eye, EyeOff, Search, X } from "lucide-react";
import { createContext, useContext, useId, useState, type ComponentProps, type ReactNode } from "react";
import { useSettled } from "@/lib/url";
import { MenuItem, Popover } from "./popover";

const box = "w-full min-w-0 rounded-control border border-field-line bg-field text-ui text-fg transition-[border-color,box-shadow] duration-150 hover:border-field-line-hover focus:border-brand focus:outline-none focus:ring-3 focus:ring-brand/10 disabled:bg-sunken disabled:text-faint aria-invalid:border-danger";
const FieldId = createContext<string | undefined>(undefined);

export function Field({ label, hint, error, optional, children, className }: { label: ReactNode; hint?: ReactNode; error?: ReactNode; optional?: boolean; children: ReactNode; className?: string }) {
  const id = useId();
  return (
    <div className={clsx("flex min-w-0 flex-col gap-1.5", className)}>
      <label htmlFor={id} className="flex justify-between gap-2 text-ui font-medium">{label}{optional && <span className="font-normal text-faint">Optional</span>}</label>
      <FieldId value={id}>{children}</FieldId>
      {error ? <p className="text-xs text-danger">{error}</p> : hint && <p className="text-xs text-faint">{hint}</p>}
    </div>
  );
}
export function Input({ className, ...props }: ComponentProps<"input">) {
  const id = useContext(FieldId);
  return <input id={id} autoComplete="off" spellCheck={false} {...props} className={clsx(box, "h-control px-2.5", className)} />;
}
export function Textarea({ className, mono, ...props }: ComponentProps<"textarea"> & { mono?: boolean }) {
  const id = useContext(FieldId);
  return <textarea id={id} spellCheck={false} {...props} className={clsx(box, "min-h-20 resize-y px-2.5 py-2", mono && "font-mono text-xs", className)} />;
}
export function Password(props: ComponentProps<"input">) {
  const [shown, setShown] = useState(false);
  const Icon = shown ? EyeOff : Eye;
  return (
    <div className="relative">
      <Input {...props} type={shown ? "text" : "password"} className="pr-9" />
      <button type="button" aria-label={shown ? "Hide" : "Show"} onClick={() => setShown(!shown)} className="absolute inset-y-0 right-0 grid w-9 place-items-center text-faint hover:text-fg"><Icon size={15} /></button>
    </div>
  );
}
export type Choice = { value: string; label: ReactNode; hint?: ReactNode };
export function Select({ value, onChange, options, label, placeholder = "Choose…", className, disabled, invalid }: { value: string; onChange: (value: string) => void; options: (Choice | string)[]; label?: string; placeholder?: string; className?: string; disabled?: boolean; invalid?: boolean }) {
  const id = useContext(FieldId);
  const [q, setQ] = useState("");
  const all = options.map((option) => (typeof option === "string" ? { value: option, label: option } : option)) as Choice[];
  const chosen = all.find((option) => option.value === value);
  const shown = q ? all.filter((option) => `${option.value} ${typeof option.label === "string" ? option.label : ""}`.toLowerCase().includes(q.toLowerCase())) : all;
  return (
    <Popover
      label={label ?? "Choose"} width="trigger"
      trigger={(props) => (
        <button {...props} id={id} type="button" disabled={disabled} aria-label={label} aria-invalid={invalid || undefined} className={clsx(box, "flex h-control items-center justify-between gap-2 px-2.5 text-left", className)}>
          <span className={clsx("truncate", !chosen && "text-faint")}>{chosen?.label ?? (value || placeholder)}</span><ChevronDown size={14} className="shrink-0 text-faint" />
        </button>
      )}
    >
      {(close) => (
        <div role="listbox" className="flex flex-col p-1">
          {all.length > 12 && <input autoFocus placeholder="Search" value={q} onChange={(event) => setQ(event.target.value)} className="sticky top-1 z-10 mb-1 h-control-sm rounded-chip border border-line bg-float px-2 outline-none" />}
          {shown.map((option) => (
            <MenuItem key={option.value} role="option" aria-selected={option.value === value} onClick={() => { close(); setQ(""); onChange(option.value); }}>
              <span className="min-w-0 flex-1"><span className="block truncate">{option.label}</span>{option.hint && <span className="block text-xs text-faint">{option.hint}</span>}</span>
              {option.value === value && <Check size={14} />}
            </MenuItem>
          ))}
          {shown.length === 0 && <p className="px-2 py-1.5 text-faint">Nothing found</p>}
        </div>
      )}
    </Popover>
  );
}
/** A list's filter: its first choice is "any". */
export function Filter({ any, value, onChange, options, className }: { any: string; value: string; onChange: (value: string) => void; options: (Choice | string)[]; className?: string }) {
  return <div className={clsx("w-36", className)}><Select label={any} value={value} onChange={onChange} options={[{ value: "", label: any }, ...options]} /></div>;
}
export function SearchBox({ value, onChange, placeholder = "Search", className }: { value: string; onChange: (value: string) => void; placeholder?: string; className?: string }) {
  const [text, setText] = useSettled(value, onChange);
  return (
    <div className={clsx("relative w-60 max-sm:w-full", className)}>
      <Search size={14} className="pointer-events-none absolute top-[9px] left-2.5 text-faint" />
      <Input type="search" aria-label={placeholder} placeholder={placeholder} value={text} onChange={(event) => setText(event.target.value)} className="pl-8" />
    </div>
  );
}
export function Switch({ checked, onChange, label, hint, disabled }: { checked: boolean; onChange: (checked: boolean) => void; label: ReactNode; hint?: ReactNode; disabled?: boolean }) {
  return (
    <label className={clsx("flex items-start gap-3", disabled ? "opacity-55" : "cursor-pointer")}>
      <input type="checkbox" role="switch" className="peer sr-only" checked={checked} disabled={disabled} onChange={(event) => onChange(event.target.checked)} />
      <span className="relative mt-0.5 h-[18px] w-8 shrink-0 rounded-full bg-field-line transition-colors duration-150 peer-checked:bg-brand peer-focus-visible:ring-3 peer-focus-visible:ring-brand/20 after:absolute after:top-[3px] after:left-[3px] after:size-3 after:rounded-full after:bg-canvas after:transition-transform after:duration-150 peer-checked:after:translate-x-3.5" />
      <span className="min-w-0"><span className="block text-ui font-medium">{label}</span>{hint && <span className="block text-xs text-faint">{hint}</span>}</span>
    </label>
  );
}
export function Checkbox({ label, ...props }: ComponentProps<"input"> & { label: ReactNode }) {
  return <label className="flex cursor-pointer items-center gap-2 text-ui"><input type="checkbox" {...props} />{label}</label>;
}
export function Segmented<T extends string>({ value, onChange, options, label }: { value: T; onChange: (value: T) => void; options: { value: T; label: ReactNode }[]; label: string }) {
  return (
    <div role="radiogroup" aria-label={label} className="inline-flex h-control max-w-full shrink-0 gap-0.5 self-start overflow-x-auto rounded-control bg-fg/[0.06] p-0.5">
      {options.map((option) => (
        <button key={option.value} type="button" role="radio" aria-checked={option.value === value} onClick={() => onChange(option.value)} className="shrink-0 rounded-chip px-2.5 text-ui font-medium text-muted hover:text-fg aria-checked:bg-canvas aria-checked:text-fg dark:aria-checked:bg-press">{option.label}</button>
      ))}
    </div>
  );
}
/** Several short words: Enter or a comma adds one. */
export function Tags({ value, onChange, placeholder, suggest = [], label }: { value: string[]; onChange: (value: string[]) => void; placeholder?: string; suggest?: string[]; label?: string }) {
  const id = useContext(FieldId);
  const list = useId();
  const [text, setText] = useState("");
  const add = (given: string) => {
    const next = given.split(",").map((t) => t.trim()).filter((t) => t && !value.includes(t));
    if (next.length) onChange([...value, ...next]);
    setText("");
  };
  return (
    <div className={clsx(box, "flex min-h-control flex-wrap items-center gap-1 px-1 py-[3px] focus-within:border-brand focus-within:ring-3 focus-within:ring-brand/10")}>
      {value.map((tag) => (
        <span key={tag} className="inline-flex h-6 max-w-full items-center gap-1 rounded-chip bg-fg/[0.07] pr-1 pl-2 text-xs"><span className="truncate">{tag}</span><button type="button" aria-label={`Remove ${tag}`} onClick={() => onChange(value.filter((other) => other !== tag))} className="text-faint hover:text-fg"><X size={12} /></button></span>
      ))}
      <input
        id={id} aria-label={label} list={list} value={text} placeholder={value.length ? "" : placeholder} className="h-6 min-w-20 flex-1 bg-transparent px-1.5 outline-none"
        onChange={(event) => { const typed = event.target.value; if (typed.endsWith(",") || (suggest.includes(typed) && !(event.nativeEvent as InputEvent).inputType?.startsWith("insertText"))) add(typed); else setText(typed); }}
        onKeyDown={(event) => { if (event.key === "Enter" && text.trim()) { event.preventDefault(); add(text); } if (event.key === "Backspace" && !text && value.length) onChange(value.slice(0, -1)); }}
        onBlur={() => add(text)}
      />
      <datalist id={list}>{suggest.filter((s) => !value.includes(s)).map((s) => <option key={s} value={s} />)}</datalist>
    </div>
  );
}
