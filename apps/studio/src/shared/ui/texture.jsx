// The website's texture, for the product: icons drawn in lit dots, as the website draws its shield. Flat colour only:
// dots are on or off, never a gradient.
import { useId } from "react";
import { LineIcon } from "@/shared/components/icons";
import { cn } from "@/shared/ui/cn";

/**
 * An icon drawn in lit dots, the way the website draws its shield: the icon's outline, thickened, shows a grid of
 * orange dots through it, fading out toward the bottom.
 */
export function DotGlyph({ icon, size = 64, pitch = 3.5, fade = true, className }) {
  const id = useId().replace(/[^a-zA-Z0-9]/g, "");
  return (
    <svg
      width={size}
      height={size}
      viewBox={`0 0 ${size} ${size}`}
      aria-hidden="true"
      className={cn("shrink-0 text-brand", fade && "mask-[linear-gradient(to_bottom,#000_35%,transparent_100%)]", className)}
    >
      <defs>
        <pattern id={`${id}d`} width={pitch} height={pitch} patternUnits="userSpaceOnUse">
          <circle cx={pitch / 2} cy={pitch / 2} r={pitch * 0.32} fill="currentColor" />
        </pattern>
        <mask id={`${id}m`} maskUnits="userSpaceOnUse" x="0" y="0" width={size} height={size}>
          <g style={{ color: "#fff" }}>
            <LineIcon name={icon} size={size} strokeWidth={3.2} />
          </g>
        </mask>
      </defs>
      <rect width={size} height={size} fill={`url(#${id}d)`} mask={`url(#${id}m)`} />
    </svg>
  );
}
