// An animated emoji (Google's Noto Animated Emoji, CC BY 4.0), drawn by lottie-web's light SVG player. The player and each animation load
// only when one is shown, so pages without one carry neither. People who ask for less motion see a still frame.
import { useEffect, useRef } from "react";

const ANIMATIONS = {
  wave: () => import("@/features/overview/assets/wave.json"),
  smile: () => import("@/features/overview/assets/smile.json"),
  grin: () => import("@/features/overview/assets/grin.json"),
  hug: () => import("@/features/overview/assets/hug.json"),
  sparkles: () => import("@/features/overview/assets/sparkles.json"),
  party: () => import("@/features/overview/assets/party.json"),
};

/** The emoji a greeting cycles through, in order: a wave first. */
export const GREETING_EMOJI = ["wave", "smile", "grin", "hug", "sparkles", "party"];

const CREDIT = "Animated emoji: Noto Emoji by Google, CC BY 4.0";

export default function AnimatedEmoji({ name, className = "" }) {
  const box = useRef(null);
  useEffect(() => {
    let animation = null;
    let gone = false;
    const still = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
    Promise.all([import("lottie-web/build/player/lottie_light"), (ANIMATIONS[name] || ANIMATIONS.wave)()])
      .then(([player, data]) => {
        if (gone || !box.current) return;
        const lottie = player.default || player;
        animation = lottie.loadAnimation({
          container: box.current,
          renderer: "svg",
          loop: !still,
          autoplay: !still,
          animationData: data.default || data,
          rendererSettings: { preserveAspectRatio: "xMidYMid meet" },
        });
        if (still) animation.goToAndStop(Math.floor(animation.totalFrames / 2), true);
      })
      .catch(() => { /* an emoji that cannot load is simply not shown */ });
    return () => {
      gone = true;
      animation?.destroy();
    };
  }, [name]);
  return <span ref={box} aria-hidden="true" title={CREDIT} className={`inline-block size-[1.15em] shrink-0 align-[-0.2em] ${className}`} />;
}
