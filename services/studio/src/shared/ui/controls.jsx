import { Children, createContext, forwardRef, isValidElement, useContext, useEffect, useRef, useState } from "react";
import { cva } from "class-variance-authority";
import { Icon } from "@/shared/components/icons";
import { cn } from "@/shared/ui/cn";
import { DotSpinner } from "@/shared/ui/loader";
import { Ink, useInk } from "@/shared/ui/motion";
import { Popover } from "@/shared/ui/overlays";

/* ── Button ───────────────────────────────────────────────────────────────────────────────────────────────────────── */

/**
 * The one button. variant: primary (the page's main action, ink) · secondary (default) · ghost (toolbar and row actions) ·
 * danger (destroys something) · link (inline text). size: md (default) · sm · lg · icon · icon-sm.
 */
export const buttonVariants = cva(
  [
    "inline-flex shrink-0 select-none items-center justify-center gap-1.5 whitespace-nowrap rounded-control border type-button leading-none",
    "transition-[background-color,border-color,color,transform] duration-150 ease-smooth active:scale-[0.98]",
    "disabled:pointer-events-none disabled:opacity-45 aria-pressed:border-brand aria-pressed:text-fg",
    "[&_svg]:size-4 [&_svg]:shrink-0",
  ],
  {
    variants: {
      variant: {
        // Flat, like the website: a solid ink key, a soft tinted fill for everything else, no rings, gloss or shadows
        primary: "border-transparent bg-brand font-semibold text-on-brand hover:bg-brand-hover active:bg-brand-press",
        secondary: "border-transparent bg-fg/[0.07] text-fg hover:bg-fg/[0.11] active:bg-fg/[0.14]",
        ghost: "border-transparent bg-transparent text-muted hover:bg-hover hover:text-fg active:bg-press",
        danger: "border-transparent bg-danger-soft text-danger hover:bg-danger/20",
        link: "h-auto! border-0 bg-transparent p-0! text-brand-fg hover:underline active:scale-100",
      },
      size: {
        md: "h-control px-3",
        sm: "h-control-sm px-2.5 type-button-sm",
        lg: "h-10 px-4 text-body",
        icon: "size-control p-0",
        "icon-sm": "size-control-sm p-0",
      },
    },
    defaultVariants: { variant: "secondary", size: "md" },
  },
);

const LEGACY_VARIANT = { soft: "secondary", default: "secondary" };

/** Older call sites pass className="icon-only" or "on"; they map to size="icon" and aria-pressed. */
function legacy(variant, size, className = "") {
  const words = className.split(/\s+/);
  const iconOnly = words.includes("icon-only");
  return {
    variant: LEGACY_VARIANT[variant] || variant || "secondary",
    size: iconOnly ? (size === "sm" ? "icon-sm" : "icon") : size || "md",
    pressed: words.includes("on") ? true : undefined,
    className: words.filter((w) => w !== "icon-only" && w !== "on").join(" "),
  };
}

/** Classes for something that should look like a button but is not one (a <label> around a file input, a <Link>). */
export function buttonClass(variant, size, className = "") {
  const v = legacy(variant, size, className);
  return cn(buttonVariants({ variant: v.variant, size: v.size }), v.className);
}

/**
 * Whether a button is mid-action: `busy`, or disabled while its label reads as work in progress ("Saving…", "Exporting…"),
 * the way every busy button here already words it.
 */
function working(busy, disabled, children) {
  if (busy != null) return Boolean(busy);
  if (!disabled) return false;
  return Children.toArray(children).filter((c) => typeof c === "string").join("").trim().endsWith("…");
}

/** A button. While it works (`busy`, or a "Saving…" label on a disabled button) the dot spinner stands in for its icon. */
export const Button = forwardRef(function Button({ variant, size, className = "", type = "button", busy, children, ...props }, ref) {
  const v = legacy(variant, size, className);
  const on = working(busy, props.disabled, children);
  const content = on ? Children.toArray(children).filter((c) => !(isValidElement(c) && c.type === Icon)) : children;
  return (
    <button ref={ref} type={type} aria-pressed={props["aria-pressed"] ?? v.pressed} aria-busy={on || undefined} className={cn(buttonVariants({ variant: v.variant, size: v.size }), on && "cursor-progress opacity-100 disabled:opacity-100", v.className)} {...props}>
      {on && <DotSpinner label={null} className={v.variant === "primary" || v.variant === "danger" ? "text-current" : undefined} />}
      {content}
    </button>
  );
});

/** A square button with only an icon; the label is its tooltip and accessible name. */
export function IconButton({ icon, label, onClick, disabled, size = "icon", className }) {
  return (
    <Button variant="ghost" size={size} className={className} title={label} aria-label={label} onClick={onClick} disabled={disabled}>
      <Icon name={icon} />
    </Button>
  );
}

/** A password box with a show/hide eye. */
export function PasswordField({ id, className, ...props }) {
  const [shown, setShown] = useState(false);
  return (
    <div className="relative">
      <input id={id} type={shown ? "text" : "password"} className={cn("w-full pr-11", className)} {...props} />
      <button className="absolute top-[3px] right-1 grid size-9 place-items-center rounded-chip text-muted hover:text-fg aria-pressed:text-fg [&_svg]:size-[17px]" type="button" aria-label={shown ? "Hide password" : "Show password"} aria-pressed={shown} onClick={() => setShown(!shown)}><Icon name="eye" /></button>
    </div>
  );
}

/* ── fields ──────────────────────────────────────────────────────────────────────────────────────────────────────── */

/** Inside a form, a Segmented reads as radio options; in a toolbar or a card head it is a segmented control. */
export const ChoiceStyle = createContext("segmented");

/** True inside the big panel (overlays.jsx), whose column is far wider than a field needs: fields and field groups keep a compact width. */
export const InPanel = createContext(false);

/** A labelled control: label (and "Optional"), the control, a hint, an error. In the big panel it stays compact and centred (720px at most). */
export function Field({ label, hint, error, optional, children, className }) {
  const compact = useContext(InPanel);
  return (
    <ChoiceStyle.Provider value="radio">
      <label className={cn("flex min-w-0 flex-col gap-1.5 text-ui-sm font-medium-plus text-fg", compact && "mx-auto w-full max-w-[720px]", className)}>
        {label && (
          <span className="flex justify-between gap-2">
            <span>{label}</span>
            {optional && <span className="font-medium text-faint">Optional</span>}
          </span>
        )}
        {children}
        {hint && <span className="text-xs font-book leading-[1.45] text-muted">{hint}</span>}
        {error && <span className="text-ui-sm font-medium text-danger">{error}</span>}
      </label>
    </ChoiceStyle.Provider>
  );
}

const fieldBox = "w-full rounded-control border border-field-line bg-field text-ui text-fg transition-[border-color,box-shadow] duration-150 ease-smooth placeholder:text-faint hover:border-field-line-hover focus:border-brand focus:outline-none focus:ring-3 focus:ring-brand/15 disabled:bg-sunken disabled:text-faint";

export const Input = forwardRef(function Input({ className, ...props }, ref) {
  return <input ref={ref} className={cn(fieldBox, "h-control px-2.5", className)} {...props} />;
});

export const Textarea = forwardRef(function Textarea({ className, mono = true, ...props }, ref) {
  return <textarea ref={ref} className={cn(fieldBox, "min-h-24 resize-y px-2.5 py-2 leading-[1.55]", mono && "font-mono text-ui-sm", className)} {...props} />;
});

/** A search box: an icon and a bare input inside one bordered field. */
export function SearchInput({ value, onChange, placeholder = "Search", className, ...props }) {
  return (
    <label className={cn(fieldBox, "flex h-control items-center gap-2 px-2.5 text-faint focus-within:border-brand focus-within:ring-3 focus-within:ring-brand/15", className)}>
      <Icon name="search" size={15} />
      <input value={value} onChange={onChange} placeholder={placeholder} className="h-full min-h-0 flex-1 border-0 bg-transparent p-0 text-ui text-fg shadow-none outline-none hover:border-0 focus:ring-0 focus:shadow-none" {...props} />
    </label>
  );
}

/**
 * A bounded select: a button that opens a menu of the <option>/<optgroup> children. Native menus can cover most of the window, so
 * pickers use this instead, keeping the familiar authoring API.
 */
export function Select({ children, value, onChange, disabled = false, className, style, menuWidth = 300, "aria-label": ariaLabel, title, id }) {
  const options = [];
  const collect = (nodes, group = null) => Children.forEach(nodes, (node) => {
    if (!isValidElement(node)) return;
    if (node.type === "optgroup") {
      collect(node.props.children, node.props.label);
      return;
    }
    if (node.type !== "option") return;
    const raw = node.props.value ?? node.props.children ?? "";
    options.push({ value: String(raw), label: node.props.children, group, disabled: !!node.props.disabled });
  });
  collect(children);
  const current = options.find((option) => option.value === String(value ?? ""));
  let lastGroup;
  return (
    <Popover
      label={ariaLabel || title || "Choose an option"}
      width={menuWidth}
      className={cn("w-full min-w-0", className)}
      wrapperStyle={style}
      trigger={(props) => (
        <button
          {...props}
          ref={props.ref}
          id={id}
          type="button"
          disabled={disabled}
          title={title}
          aria-label={ariaLabel}
          className={cn(fieldBox, "flex h-control min-w-0 items-center justify-between overflow-hidden pl-2.5 text-left aria-expanded:border-brand aria-expanded:ring-3 aria-expanded:ring-brand/15 disabled:cursor-not-allowed disabled:opacity-55")}
          style={style}
        >
          <span className="min-w-0 flex-1 truncate">{current?.label ?? "Choose…"}</span>
          <span className="grid w-8 shrink-0 place-items-center self-stretch text-muted"><Icon name="chevronDown" size={14} /></span>
        </button>
      )}
    >
      {({ close }) => (
        <div className="flex min-h-0 flex-col gap-px overflow-y-auto p-1.5" role="listbox" aria-label={ariaLabel || title}>
          {options.map((option, index) => {
            const heading = option.group && option.group !== lastGroup ? option.group : null;
            lastGroup = option.group;
            const selected = option.value === String(value ?? "");
            return (
              <div key={`${option.group || ""}:${option.value}:${index}`} className="contents">
                {heading && <div className="px-2 pt-2 pb-1 text-2xs font-semibold text-faint">{heading}</div>}
                <MenuItem
                  role="option"
                  aria-selected={selected}
                  disabled={option.disabled}
                  className={cn(selected && "bg-press")}
                  onClick={() => {
                    close();
                    onChange?.({ target: { value: option.value }, currentTarget: { value: option.value } });
                  }}
                >
                  <span className="min-w-0 flex-1 truncate">{option.label}</span>
                  {selected && <Icon name="check" size={14} className="shrink-0 text-brand" />}
                </MenuItem>
              </div>
            );
          })}
        </div>
      )}
    </Popover>
  );
}

/** One row in a menu or a listbox. */
export const MenuItem = forwardRef(function MenuItem({ className, tone, role = "menuitem", ...props }, ref) {
  return (
    <button
      ref={ref}
      type="button"
      role={role}
      className={cn(
        "flex min-h-8 w-full items-center gap-2 rounded-chip border-0 bg-transparent px-2 py-1.5 text-left text-ui text-fg transition-colors duration-150",
        "hover:bg-hover focus-visible:bg-hover focus-visible:outline-none disabled:cursor-not-allowed disabled:opacity-45 [&_svg]:size-[15px] [&_svg]:text-muted",
        tone === "danger" && "text-danger [&_svg]:text-danger",
        className,
      )}
      {...props}
    />
  );
});

/* ── switch, segmented, choices ───────────────────────────────────────────────────────────────────────────────────── */

/** On or off. The knob travels, and stretches while pressed. */
export function Switch({ checked, onChange, label, hint, size, disabled }) {
  const small = size === "sm";
  return (
    <label className={cn("group/switch relative flex items-start gap-3", disabled ? "cursor-not-allowed opacity-55" : "cursor-pointer")}>
      <input type="checkbox" className="sr-only" checked={!!checked} disabled={disabled} onChange={(e) => onChange(e.target.checked)} />
      <span
        className={cn(
          "relative mt-px shrink-0 rounded-full bg-line-strong transition-colors duration-260 ease-smooth group-has-checked/switch:bg-fg",
          "group-has-focus-visible/switch:outline-2 group-has-focus-visible/switch:outline-offset-2 group-has-focus-visible/switch:outline-brand-line",
          small ? "h-[19px] w-8" : "h-[22px] w-[38px]",
        )}
      >
        <span
          className={cn(
            "absolute top-[3px] left-[3px] rounded-full bg-white transition-[translate,width,background-color] duration-260 ease-smooth group-has-checked/switch:bg-canvas",
            small ? "size-[13px] group-has-checked/switch:translate-x-[13px]" : "size-4 group-has-checked/switch:translate-x-4 group-active/switch:w-5 group-has-checked/switch:group-active/switch:translate-x-3",
          )}
        />
      </span>
      {(label || hint) && (
        <span className="flex flex-col gap-px text-body font-semibold">
          {label}
          {hint && <span className="text-xs font-book leading-[1.45] text-muted">{hint}</span>}
        </span>
      )}
    </label>
  );
}

/**
 * One choice among a few short options. In a toolbar or card head: a segmented control whose thumb glides to the choice. Inside a
 * Field, Section or Sheet: a row of radio options. `options` are values or [value, label] pairs.
 */
export function Segmented({ options, value, onChange, appearance, className }) {
  const inherited = useContext(ChoiceStyle);
  const style = appearance || inherited;
  const ink = useInk(value);
  const items = options.map((o) => (Array.isArray(o) ? o : [o, o]));
  if (style === "radio") {
    return (
      <div role="radiogroup" className={cn("flex flex-wrap gap-2", className)}>
        {items.map(([v, label]) => (
          <button
            key={String(v)}
            type="button"
            role="radio"
            aria-checked={value === v}
            onClick={() => onChange(v)}
            className={cn(
              "inline-flex h-control items-center gap-2 rounded-control border border-field-line bg-field pr-3 pl-2.5 text-ui font-medium text-fg transition-colors duration-150",
              "hover:border-field-line-hover aria-checked:border-brand aria-checked:bg-brand-soft aria-checked:font-medium-plus",
              "before:size-3.5 before:shrink-0 before:rounded-full before:border-[1.5px] before:border-field-line-hover aria-checked:before:border-brand aria-checked:before:bg-[radial-gradient(circle,var(--color-brand)_0_3.5px,transparent_4px)]",
            )}
          >
            {label}
          </button>
        ))}
      </div>
    );
  }
  return (
    <div ref={ink} role="radiogroup" className={cn("group/ink relative inline-flex h-control max-w-full shrink-0 items-stretch gap-0.5 self-start overflow-x-auto rounded-control border border-line-strong bg-sunken p-0.5 scrollbar-none", className)}>
      {items.map(([v, label]) => (
        <button
          key={String(v)}
          type="button"
          role="radio"
          aria-checked={value === v}
          onClick={() => onChange(v)}
          className={cn(
            "relative z-10 shrink-0 whitespace-nowrap rounded-chip px-2.5 text-ui-sm font-medium-plus text-muted transition-colors duration-150 hover:text-fg aria-checked:font-semibold aria-checked:text-fg",
            "aria-checked:bg-surface aria-checked:ring-1 aria-checked:ring-line-strong group-data-[ink=on]/ink:aria-checked:bg-transparent group-data-[ink=on]/ink:aria-checked:ring-0 disabled:opacity-50",
          )}
        >
          {label}
        </button>
      ))}
      <Ink className="top-0.5 bottom-0.5 z-0 rounded-chip bg-surface ring-1 ring-line-strong" />
    </div>
  );
}

/** One choice among options that each need a line of explanation: a bordered grid, one cell per option. */
export function Choices({ options, value, onChange, columns = 2, label }) {
  return (
    <div role="radiogroup" aria-label={label} className={cn("grid gap-px overflow-hidden rounded-card border border-line-strong bg-line-strong", columns === 2 ? "grid-cols-2 max-mobile:grid-cols-1" : "grid-cols-1")}>
      {options.map(([v, text, hint]) => {
        const on = value === v;
        return (
          <button key={String(v)} type="button" role="radio" aria-checked={on} onClick={() => onChange(v)} className={cn("flex min-w-0 items-start gap-3 border-0 px-3.5 py-3 text-left transition-colors duration-150 focus-visible:-outline-offset-2", on ? "bg-press" : "bg-canvas hover:bg-hover")}>
            <span className={cn("mt-0.5 grid size-4 shrink-0 place-items-center rounded-full border", on ? "border-brand" : "border-line-hover")}>
              {on && <span className="size-2 animate-settle rounded-full bg-brand" />}
            </span>
            <span className="min-w-0">
              <span className="block text-ui font-medium-plus text-fg">{text}</span>
              {hint && <span className="mt-0.5 block text-ui-sm leading-[1.45] text-muted">{hint}</span>}
            </span>
          </button>
        );
      })}
    </div>
  );
}

/* ── composite inputs ─────────────────────────────────────────────────────────────────────────────────────────────── */

/** A list of short strings edited as chips. Enter or comma adds one. */
export function TagInput({ value = [], onChange, placeholder = "Type and press Enter", suggestions = [] }) {
  const [draft, setDraft] = useState("");
  const input = useRef(null);
  const add = (text) => {
    const items = text.split(",").map((t) => t.trim()).filter(Boolean).filter((t) => !value.includes(t));
    if (items.length) onChange([...value, ...items]);
    setDraft("");
  };
  const open = suggestions.filter((s) => !value.includes(s));
  return (
    <div className="flex flex-col gap-1.5">
      <div className={cn(fieldBox, "flex min-h-control cursor-text flex-wrap items-center gap-1.5 px-1.5 py-[3px] focus-within:border-brand focus-within:ring-3 focus-within:ring-brand/15")} onClick={() => input.current?.focus()}>
        {value.map((t) => (
          <span key={t} className="inline-flex animate-settle items-center gap-1 rounded-chip bg-brand-soft py-0.5 pr-1 pl-2.5 font-mono text-ui-sm font-semibold text-brand-fg">
            {t}
            <button type="button" className="grid size-[18px] place-items-center rounded-full opacity-70 hover:bg-press hover:opacity-100" onClick={() => onChange(value.filter((x) => x !== t))} aria-label={`Remove ${t}`}><Icon name="x" size={12} /></button>
          </span>
        ))}
        <input
          ref={input}
          value={draft}
          placeholder={value.length ? "" : placeholder}
          className="h-6 min-h-0 w-auto min-w-[120px] flex-1 border-0 bg-transparent px-1 py-0 shadow-none focus:ring-0 focus:shadow-none"
          onChange={(e) => (e.target.value.endsWith(",") ? add(e.target.value) : setDraft(e.target.value))}
          onKeyDown={(e) => {
            if (e.key === "Enter") { e.preventDefault(); add(draft); }
            if (e.key === "Backspace" && !draft && value.length) onChange(value.slice(0, -1));
          }}
          onBlur={() => draft && add(draft)}
        />
      </div>
      {open.length > 0 && (
        <div className="flex flex-wrap gap-1.5">
          {open.map((s) => <button type="button" key={s} className="rounded-chip border border-line px-2.5 py-0.5 text-xs font-semibold text-muted hover:border-brand hover:text-brand-fg" onClick={() => onChange([...value, s])}>+ {s}</button>)}
        </div>
      )}
    </div>
  );
}

/** A string → string map edited as rows. */
export function KeyValue({ value = {}, onChange, keyLabel = "Key", valueLabel = "Value", addLabel = "Add row" }) {
  const [rows, setRows] = useState(() => Object.entries(value || {}));
  const commit = (next) => {
    setRows(next);
    onChange(Object.fromEntries(next.filter(([k]) => k.trim())));
  };
  return (
    <div className="flex flex-col gap-2">
      {rows.map(([k, v], i) => (
        <div key={i} className="flex animate-enter items-center gap-2">
          <Input className="min-w-0 flex-1" value={k} placeholder={keyLabel} onChange={(e) => commit(rows.map((r, j) => (j === i ? [e.target.value, r[1]] : r)))} />
          <Input className="min-w-0 flex-1" value={typeof v === "string" ? v : JSON.stringify(v)} placeholder={valueLabel} onChange={(e) => commit(rows.map((r, j) => (j === i ? [r[0], e.target.value] : r)))} />
          <IconButton icon="trash" label="Remove" onClick={() => commit(rows.filter((_, j) => j !== i))} />
        </div>
      ))}
      <AddRow onClick={() => setRows([...rows, ["", ""]])}>{addLabel}</AddRow>
    </div>
  );
}

/** The dashed "add another" row under a list of editable rows. */
export function AddRow({ children, className, ...props }) {
  return (
    <button type="button" className={cn("flex items-center justify-center gap-1.5 rounded-control border-[1.5px] border-dashed border-line-strong p-2.5 text-ui font-semibold text-muted transition-colors duration-150 hover:border-brand hover:bg-brand-soft hover:text-brand-fg [&_svg]:size-4", className)} {...props}>
      <Icon name="plus" />{children}
    </button>
  );
}

/** A JSON text area that reports whether its content parses. */
export function JsonInput({ value, onChange, rows = 10, placeholder }) {
  const [text, setText] = useState(() => (value === undefined ? "" : JSON.stringify(value, null, 2)));
  const [invalid, setInvalid] = useState(false);
  useEffect(() => {
    try {
      if (JSON.stringify(JSON.parse(text || "null")) !== JSON.stringify(value ?? null)) {
        setText(value === undefined ? "" : JSON.stringify(value, null, 2));
      }
    } catch {
      /* keep the user's half-typed text */
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [JSON.stringify(value)]);
  return (
    <>
      <Textarea
        rows={rows}
        aria-invalid={invalid || undefined}
        className="aria-invalid:border-danger"
        value={text}
        placeholder={placeholder}
        spellCheck={false}
        onChange={(e) => {
          setText(e.target.value);
          try {
            const parsed = e.target.value.trim() ? JSON.parse(e.target.value) : null;
            setInvalid(false);
            onChange(parsed);
          } catch {
            setInvalid(true);
          }
        }}
      />
      {invalid && <span className="text-ui-sm font-medium text-danger">Not valid JSON yet.</span>}
    </>
  );
}
