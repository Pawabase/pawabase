import { useEffect, useRef, useState } from "react";
import { cn } from "@/shared/ui";
import { BrandMark } from "@/shared/ui/brandMark";

/**
 * The builder's face: a character in goggles, animated by switching between poses of the same drawing (public/builder/*.png,
 * heads aligned). It never bounces: it holds still, and while it works a thin arc turns around it. A mood says what it is doing:
 *
 *   idle     resting, with a curious glance now and then
 *   hello    waving
 *   working  thinking and building, in turn
 *   asking   curious: it is waiting for a yes
 *   happy    thumbs up
 */
export const POSES = ["rest", "wave", "think", "work", "happy", "curious"];

const still = () => typeof window !== "undefined" && window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;

/** Each mood as steps of [pose, milliseconds], played round; a single step holds. */
const SCRIPT = {
  idle: [["rest", 11000], ["curious", 1400]],
  hello: [["wave", 1000]],
  working: [["think", 1200], ["work", 1200]],
  asking: [["curious", 1000]],
  happy: [["happy", 1000]],
};

export function useMoodPose(mood) {
  const [step, setStep] = useState(0);
  useEffect(() => { setStep(0); }, [mood]);
  const script = SCRIPT[mood] || SCRIPT.idle;
  const [pose, hold] = script[step % script.length];
  useEffect(() => {
    if (script.length < 2 || still()) return undefined;
    const timer = window.setTimeout(() => setStep((s) => s + 1), hold);
    return () => window.clearTimeout(timer);
  }, [script, step, hold]);
  return pose;
}

/** A thin arc turning around the avatar while it works: motion that says "busy" without moving the face. */
function WorkingRing() {
  return (
    <svg viewBox="0 0 40 40" aria-hidden="true" className="pointer-events-none absolute -inset-[3px] size-[calc(100%+6px)] animate-spin text-brand [animation-duration:1.4s] motion-reduce:animate-none">
      <circle cx="20" cy="20" r="18.5" fill="none" stroke="currentColor" strokeOpacity="0.15" strokeWidth="1.5" />
      <circle cx="20" cy="20" r="18.5" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeDasharray="28 88" />
    </svg>
  );
}

export function BuilderAvatar({ size = 24, mood = "idle", ring = false, className }) {
  // Pawa is shown as the Pawabase mark (ink: black on light, white on dark), not a character; the arc still turns while it works.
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

/** A mood that waves hello for a moment on arrival, then settles into `after`. */
export function useGreeting(after = "idle", ms = 2200) {
  const [greeting, setGreeting] = useState(true);
  useEffect(() => {
    const timer = window.setTimeout(() => setGreeting(false), ms);
    return () => window.clearTimeout(timer);
  }, [ms]);
  return greeting ? "hello" : after;
}
