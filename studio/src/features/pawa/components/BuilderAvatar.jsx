import { useEffect, useRef, useState } from "react";
import { cn } from "@/shared/ui";
import { BrandMark } from "@/shared/ui/brandMark";

/** A thin arc turning around the avatar while it works. */
function WorkingRing() {
  return (
    <svg viewBox="0 0 40 40" aria-hidden="true" className="pointer-events-none absolute -inset-[3px] size-[calc(100%+6px)] animate-spin text-brand [animation-duration:1.4s] motion-reduce:animate-none">
      <circle cx="20" cy="20" r="18.5" fill="none" stroke="currentColor" strokeOpacity="0.15" strokeWidth="1.5" />
      <circle cx="20" cy="20" r="18.5" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeDasharray="28 88" />
    </svg>
  );
}

/** Pawa is shown as the Pawabase mark: black on light, white on dark. */
export function BuilderAvatar({ size = 24, mood = "idle", ring = false, className }) {
  return (
    <span aria-hidden="true" data-mood={mood} style={{ width: size, height: size }} className={cn("relative grid shrink-0 place-items-center", className)}>
      <BrandMark size={Math.round(size * 0.86)} alt="" />
      {ring && mood === "working" && <WorkingRing />}
    </span>
  );
}

/** What the builder is doing, as a mood: working while it runs, asking while it waits, and a short celebration when it finishes. */
export function useBuilderMood({ working, waiting, failed }) {
  const [celebrating, setCelebrating] = useState(false);
  const was = useRef(working);
  useEffect(() => {
    const finished = was.current && !working;
    was.current = working;
    if (!finished || waiting || failed) return undefined;
    setCelebrating(true);
    const timer = window.setTimeout(() => setCelebrating(false), 2600);
    return () => window.clearTimeout(timer);
  }, [working, waiting, failed]);
  if (working) return "working";
  if (waiting || failed) return "asking";
  return celebrating ? "happy" : "idle";
}
