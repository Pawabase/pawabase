/** The Pawabase loader, the same wherever it appears (the project click, Studio opening): the mark in a thin turning ring, then
 *  one line saying what is opening. With reduced motion the ring stands still. */
import { cn, PlanetLoader } from "@/shared/ui";

export default function PageLoader({ label, overlay = false }) {
  return (
    <div role="status" aria-live="polite" className={cn("grid min-h-screen place-items-center bg-canvas text-base text-muted", overlay ? "fixed inset-0 z-1000" : "relative")}>
      <div className="grid animate-enter justify-items-center gap-5">
        <PlanetLoader size={64} />
        <span className="text-ui font-medium tracking-[0.01em]">{label}</span>
      </div>
    </div>
  );
}
