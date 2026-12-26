import clsx from "clsx";
import { LoaderCircle, type LucideIcon } from "lucide-react";
import type { ComponentProps } from "react";

export type Variant = "primary" | "secondary" | "ghost" | "danger";
const LOOK: Record<Variant, string> = {
  primary: "bg-brand text-on-brand hover:bg-brand-hover",
  secondary: "bg-fg/[0.07] text-fg hover:bg-fg/[0.11]",
  ghost: "text-muted hover:bg-hover hover:text-fg",
  danger: "bg-danger/10 text-danger hover:bg-danger/[0.17]",
};
export function buttonClass(variant: Variant = "secondary", small = false, icon = false) {
  return clsx(
    "inline-flex shrink-0 select-none items-center justify-center gap-1.5 whitespace-nowrap rounded-control text-ui font-medium transition-colors duration-150 disabled:pointer-events-none disabled:opacity-45 [&_svg]:shrink-0",
    small ? "h-control-sm" : "h-control", icon ? (small ? "w-control-sm" : "w-control") : small ? "px-2.5" : "px-3", LOOK[variant],
  );
}
type Props = ComponentProps<"button"> & { variant?: Variant; small?: boolean; busy?: boolean; icon?: LucideIcon };
export function Button({ variant, small, busy, icon: Icon, className, children, disabled, ...props }: Props) {
  return (
    <button type="button" {...props} disabled={disabled || busy} aria-busy={busy || undefined} className={clsx(buttonClass(variant, small), className)}>
      {busy ? <LoaderCircle size={15} className="animate-spin" /> : Icon && <Icon size={15} />}
      {children}
    </button>
  );
}
export function IconButton({ icon: Icon, label, small, className, busy, ...props }: Omit<Props, "icon" | "children"> & { icon: LucideIcon; label: string }) {
  return (
    <button type="button" title={label} aria-label={label} {...props} disabled={props.disabled || busy} className={clsx(buttonClass(props.variant ?? "ghost", small, true), className)}>
      {busy ? <LoaderCircle size={15} className="animate-spin" /> : <Icon size={15} />}
    </button>
  );
}
