import { Icon } from "@/shared/components/icons";
import { cn } from "@/shared/ui/cn";
import { LOGOS } from "@/features/connect/logos";

/** A product's mark in the current text colour; two letters when it has none. */
export function Glyph({ logo, mark, icon, size = 17, className }) {
  const art = logo && LOGOS[logo];
  if (!art && !icon && !mark) return null;
  return (
    <span className={cn("grid size-5 shrink-0 place-items-center text-muted", className)} aria-hidden="true">
      {art ? <svg viewBox="0 0 24 24" width={size} height={size} fill="currentColor"><path d={art.d} /></svg>
        : icon ? <Icon name={icon} size={size} />
        : <span className="font-mono text-3xs font-semibold tracking-tight">{mark}</span>}
    </span>
  );
}

/** A sentence whose `backticked` parts are shown as code. */
export function WithCode({ text }) {
  return text.split("`").map((part, i) => (i % 2 ? <code key={i} className="text-fg">{part}</code> : part));
}
