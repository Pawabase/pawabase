// Fireworks in dots, for the moments worth marking (a project ready to use). `celebrate(message)` plays the show over the page
// once and cleans up after itself; nothing plays when motion is reduced. Flat brand colours, dots only, like the loader.
//
// The show: rockets streak up at an angle trailing dots; each bursts in two shells (a wide ring of sparks with tails and a tight
// inner ring in another tone), some rays split in two at their ends, and glitter twinkles as it falls. Then the finale: dots
// stream in from every burst and gather into the Pawabase planet at the centre, which shimmers while the message shows, and
// breaks apart in one last outward burst.
import { createRoot } from "react-dom/client";
import { cn } from "@/shared/ui/cn";
import { markPoints } from "@/shared/ui/loader";

const ORANGE = "fill-brand";
const AMBER = "fill-[color-mix(in_srgb,var(--color-brand)_55%,#ffd27a)]";
const CREAM = "fill-[#ffd27a]";
const COLOURS = [ORANGE, AMBER, CREAM];
const RAYS = 26;
const INNER = 14;
const LENGTH = 5000;
const FINALE = 1.95;

const dot = "origin-center [transform-box:fill-box]";
const px = (n) => `${n.toFixed(1)}px`;
const s = (n) => `${n.toFixed(3)}s`;

/** Where the bursts go: spread across the upper part of the screen, one after another. */
function plan(width, height) {
  const count = width < 640 ? 3 : 5;
  return Array.from({ length: count }, (_, i) => ({
    x: width * (0.14 + (0.72 * (i + 0.5 + (Math.random() - 0.5) * 0.6)) / count),
    y: height * (0.14 + Math.random() * 0.24),
    at: i * 0.28 + Math.random() * 0.1,
    radius: Math.min(width, height) * (0.1 + Math.random() * 0.05),
    colour: i % COLOURS.length,
    lean: (Math.random() - 0.5) * 160,
  }));
}

function Burst({ x, y, at, radius, colour, lean, height }) {
  const rise = height - y + 20;
  const pop = at + 0.55;
  const outer = COLOURS[colour];
  const inner = COLOURS[(colour + 1) % COLOURS.length];
  return (
    <g>
      {/* the rocket: a streak of dots climbing at a slant to where it bursts */}
      {[0, 1, 2, 3, 4].map((k) => (
        <circle key={`r${k}`} cx={x} cy={y} r={3 - k * 0.5} className={cn(dot, "animate-launch fill-brand")} style={{ "--rise": px(rise), "--lx": px(lean), animationDelay: s(at + k * 0.035) }} />
      ))}
      <circle cx={x} cy={y} r={radius * 0.18} className={cn(dot, "animate-flash fill-none stroke-brand")} strokeWidth="1.5" strokeDasharray="1.5 5" strokeLinecap="round" style={{ animationDelay: s(pop) }} />
      {/* the outer shell: rays of dots, each with two sparks trailing behind; every fourth splits in two at its end */}
      {Array.from({ length: RAYS }, (_, i) => {
        const angle = (i / RAYS) * Math.PI * 2 + Math.random() * 0.12;
        const reach = radius * (0.85 + Math.random() * 0.25);
        const cos = Math.cos(angle), sin = Math.sin(angle);
        const ray = [1, 0.8, 0.62].map((part, k) => (
          <circle key={`b${i}-${k}`} cx={x} cy={y} r={k === 0 ? 3.1 : 2.1 - k * 0.4} className={cn(dot, "animate-burst", k === 2 ? inner : outer)} style={{ "--tx": px(cos * reach * part), "--ty": px(sin * reach * part), animationDelay: s(pop + k * 0.05) }} />
        ));
        const split = i % 4 === 0
          ? [-1, 1].map((side) => (
              <circle key={`c${i}${side}`} cx={x} cy={y} r="1.8" className={cn(dot, "animate-burst", CREAM)} style={{ "--tx": px(cos * reach * 1.22 - sin * side * radius * 0.2), "--ty": px(sin * reach * 1.22 + cos * side * radius * 0.2), animationDelay: s(pop + 0.2) }} />
            ))
          : null;
        // glitter: a spark left where the ray ended, twinkling as it falls
        const glitter = i % 2 === 0
          ? <circle key={`g${i}`} cx={x + cos * reach} cy={y + sin * reach} r="1.4" className={cn(dot, "animate-glitter", CREAM)} style={{ animationDelay: s(pop + 0.75 + Math.random() * 0.25) }} />
          : null;
        return [ray, split, glitter];
      })}
      {/* the inner shell: a tight ring in the other tone */}
      {Array.from({ length: INNER }, (_, i) => {
        const angle = (i / INNER) * Math.PI * 2 + Math.PI / INNER;
        return <circle key={`i${i}`} cx={x} cy={y} r="2.2" className={cn(dot, "animate-burst", inner)} style={{ "--tx": px(Math.cos(angle) * radius * 0.45), "--ty": px(Math.sin(angle) * radius * 0.45), animationDelay: s(pop + 0.08) }} />;
      })}
    </g>
  );
}

/** The finale: dots stream in from the bursts, gather into the planet, shimmer, and break apart outward. */
function Finale({ cx, cy, size, bursts, message }) {
  const points = markPoints(size);
  return (
    <g>
      {points.map((p, i) => {
        const from = bursts[i % bursts.length];
        const out = Math.hypot(p.x, p.y) || 1;
        return (
          <g key={i} className={cn(dot, "animate-converge")} style={{ "--fx": px(from.x - (cx + p.x)), "--fy": px(from.y - (cy + p.y)), "--ox": px((p.x / out) * size * 0.9), "--oy": px((p.y / out) * size * 0.9 + 30), animationDelay: s(FINALE + ((p.x + p.y) / size + 1) * 0.12 + Math.random() * 0.06) }}>
            <circle cx={cx + p.x} cy={cy + p.y} r={p.r} className={cn(dot, "animate-shimmer-dot", p.kind === "l" ? AMBER : ORANGE)} style={{ animationDelay: s(FINALE + 1.25 + (out / size) * 0.35) }} />
          </g>
        );
      })}
      {message && (
        <text x={cx} y={cy + size * 0.5 + 44} textAnchor="middle" className="animate-caption fill-fg text-display-sm font-semibold tracking-[-0.01em]" style={{ animationDelay: s(FINALE + 0.95) }}>
          {message}
        </text>
      )}
    </g>
  );
}

export function Fireworks({ width, height, message }) {
  const bursts = plan(width, height);
  const size = Math.min(240, width * 0.5, height * 0.34);
  return (
    <svg width={width} height={height} aria-hidden="true" className="pointer-events-none fixed inset-0 z-1100 overflow-visible">
      {bursts.map((b, i) => <Burst key={i} {...b} height={height} />)}
      <Finale cx={width / 2} cy={height * 0.42} size={size} bursts={bursts} message={message} />
    </svg>
  );
}

/** Play the dot fireworks over the page once, ending on the planet with `message` under it ("Shots is ready"). */
export function celebrate(message) {
  if (typeof window === "undefined" || window.matchMedia?.("(prefers-reduced-motion: reduce)").matches) return;
  const host = document.createElement("div");
  document.body.appendChild(host);
  const root = createRoot(host);
  root.render(<Fireworks width={window.innerWidth} height={window.innerHeight} message={message} />);
  setTimeout(() => {
    root.unmount();
    host.remove();
  }, LENGTH);
}
