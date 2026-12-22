// Pieces of the top bar that are about a person: their face, and the call to add money.
import { useState } from "react";
import { Icon } from "@/shared/components/icons";
import { cn } from "@/shared/ui/cn";

/** One or two letters for a person: the first letters of their first two names, else the start of their email. */
export function initials(name, email) {
  const words = String(name || "").trim().split(/\s+/).filter(Boolean);
  if (words.length) return (words.length > 1 ? words[0][0] + words[1][0] : words[0].slice(0, 2)).toUpperCase();
  return String(email || "?").slice(0, 1).toUpperCase();
}

/** A person's face: their picture (from Google or GitHub) when they have one, else their initials, in a round, hairline-ringed frame.
 *  A picture that fails to load falls back to the initials. `size` in pixels. */
/** An organization's or project's square: its first letter on the neutral surface, like the rest of the bar. */
export function NameTile({ name, seed, size = 22, className }) {
  const letter = (String(name || seed || "?").trim()[0] || "?").toUpperCase();
  return (
    <span aria-hidden="true" className={cn("inline-grid shrink-0 place-items-center border border-line-strong bg-sunken font-semibold text-fg select-none", className)}
      style={{ width: size, height: size, fontSize: Math.max(10, Math.round(size * 0.44)), borderRadius: size >= 40 ? 10 : 6 }}>
      {letter}
    </span>
  );
}

export function Avatar({ name, email, src, size = 28, className }) {
  const [broken, setBroken] = useState(null);
  const showing = src && broken !== src;
  return (
    <span
      aria-hidden="true"
      className={cn("inline-grid shrink-0 place-items-center overflow-hidden rounded-[28%] bg-fg font-semibold tracking-[-0.02em] text-canvas select-none", className)}
      style={{ width: size, height: size, fontSize: Math.max(10, Math.round(size * 0.4)) }}
    >
      {showing
        ? <img src={src} alt="" width={size} height={size} referrerPolicy="no-referrer" loading="lazy" decoding="async" draggable={false} className="size-full object-cover" onError={() => setBroken(src)} />
        : initials(name, email)}
    </span>
  );
}

/**
 * The invitation to upgrade, for people on the Free plan: one clean orange button with a soft pass of light every few seconds, a bolt
 * that flickers and an arrow that slides in when you reach for it. Still when motion is reduced.
 */
export function UpgradeButton({ label = "Upgrade", className, ...props }) {
  return (
    <button
      type="button"
      className={cn(
        "group/up relative inline-flex h-8 shrink-0 cursor-pointer items-center gap-1.5 overflow-hidden rounded-control border border-brand bg-brand pr-3 pl-2.5 text-ui-sm font-semibold text-on-brand transition-colors duration-200 hover:border-brand-hover hover:bg-brand-hover active:bg-brand-press",
        className,
      )}
      {...props}
    >
      <span aria-hidden="true" className="pointer-events-none absolute inset-y-0 left-0 w-5 animate-sheen bg-white/30 motion-reduce:hidden" />
      <Icon name="bolt" size={14} className="relative group-hover/up:animate-flicker motion-reduce:animate-none" />
      <span className="relative">{label}</span>
      <Icon name="chevronRight" size={13} className="relative -ml-1 w-0 -translate-x-1 opacity-0 transition-all duration-200 group-hover/up:ml-0 group-hover/up:w-[13px] group-hover/up:translate-x-0 group-hover/up:opacity-100" />
    </button>
  );
}
