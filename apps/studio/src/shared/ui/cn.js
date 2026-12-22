import { clsx } from "clsx";
import { extendTailwindMerge } from "tailwind-merge";

/** tailwind-merge, taught the token names in src/index.css so `cn("text-ui", "text-xs")` keeps only the last size. */
const merge = extendTailwindMerge({
  extend: {
    theme: {
      text: ["3xs", "2xs", "caption", "ui-sm", "ui", "body", "heading", "title", "display-sm", "display"],
      radius: ["chip", "control", "card"],
      spacing: ["control", "control-sm", "row", "bar", "dock", "gutter", "inset", "inset-y", "section"],
      shadow: ["float", "sheet", "tray", "panel", "button", "button-primary", "nav"],
      ease: ["smooth"],
      animate: ["enter", "fade", "drop", "lift", "sheet", "pop", "rise", "letter", "settle", "roll", "grow", "turn", "breathe", "ping-soft", "spin", "gather", "ripple", "orbit", "chase", "scan", "assemble", "markout", "launch", "burst", "flash", "cell", "halo", "beat", "sheen", "flicker", "glitter", "converge", "shimmer-dot", "caption"],
      "font-weight": ["book", "medium-plus", "semibold-plus", "bold-plus"],
    },
  },
});

/** Join class names (strings, arrays, `{ class: condition }`) and let later Tailwind classes win over earlier ones. */
export function cn(...inputs) {
  return merge(clsx(inputs));
}
