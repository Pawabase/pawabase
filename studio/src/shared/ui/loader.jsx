// Pawabase's one loader, in dots, at every size: the planet gathering itself for a page or a panel, three-by-three dots
// chasing round for a button or a line of text, and a dotted strip that runs while Studio moves between pages. With reduced
// motion each stands still.
import { useEffect, useId, useState } from "react";
import { BrandMark } from "@/shared/ui/brandMark";
import { cn } from "@/shared/ui/cn";

// The mark (public/brand/mark.svg) sampled on dot grids inside its 256-unit box: u is ink, . is not. Made by
// pawabase-website/scripts/brand/build.py --loader: the large grid follows the capsule's outline, brackets and lobe; the coarse
// grids follow its silhouette. (l and g, the old mark's lower part and band, are still drawn if a map uses them.)
const LARGE = {
  pitch: 13.5,
  dot: 4.4,
  orbit: 40,
  map: [
    ".................",
    ".................",
    ".................",
    "...uuuuu.........",
    "..uuuuuuu........",
    ".uuuuuuuuuuuuuu..",
    "uuuuu.........uu.",
    "uuuu...........uu",
    "uuu.....u..u....u",
    "uuu....uu..uu...u",
    "uuu.....u.uu....u",
    ".uuu...........uu",
    "..uuu.........uu.",
    "....uuuuuuuuuuu..",
    ".................",
    ".................",
    ".................",
  ],
};
const SMALL = {
  pitch: 21,
  dot: 6.6,
  orbit: 28,
  map: [
    "...........",
    "...........",
    "..uuu......",
    ".uuuuuuuu..",
    "uuuuuuuuuuu",
    "uuuuuuuuuuu",
    "uuuuuuuuuuu",
    ".uuuuuuuuuu",
    "..uuuuuuuu.",
    "...........",
    "...........",
  ],
};

/** A steady pseudo-random number in [0, 1), so a dot's path is the same on every render. */
const noise = (n) => {
  const x = Math.sin(n * 12.9898 + 78.233) * 43758.5453;
  return x - Math.floor(x);
};

function layout({ map, pitch }) {
  const half = (map.length - 1) / 2;
  return map.flatMap((row, j) =>
    [...row].flatMap((kind, i) => {
      if (kind === ".") return [];
      const x = 128 + (i - half) * pitch;
      const y = 128 + (j - half) * pitch;
      const n = j * map.length + i;
      const out = Math.hypot(x - 128, y - 128) || 1;
      // each dot arrives from outside the planet, along its own line from the centre, a little off true
      const reach = 46 + noise(n) * 44;
      const turn = (noise(n + 99) - 0.5) * 0.9;
      const ax = (x - 128) / out, ay = (y - 128) / out;
      return [{
        kind, x, y,
        dx: (ax * Math.cos(turn) - ay * Math.sin(turn)) * reach,
        dy: (ax * Math.sin(turn) + ay * Math.cos(turn)) * reach,
        gather: ((x + y) / 512) * 0.5 + noise(n + 7) * 0.08,
        ripple: 0.25 + (out / 112) * 0.4,
      }];
    }),
  );
}

const TINY = {
  pitch: 26,
  dot: 10,
  map: [".........", ".........", ".uuuu....", "uuuuuuuu.", "uuuuuuuuu", "uuuuuuuuu", ".uuuuuuu.", ".........", "........."],
};

const GRIDS = { large: { ...LARGE, dots: layout(LARGE) }, small: { ...SMALL, dots: layout(SMALL) }, tiny: { ...TINY, dots: layout(TINY) } };
/**
 * The mark's dots at a given width in pixels, centred on (0, 0): [{ kind: "u" | "l", x, y, r }] (the band is left out). For
 * drawing the planet out of other things' dots (the fireworks' finale).
 */
export function markPoints(width) {
  const scale = width / 256;
  return GRIDS.large.dots.filter((d) => d.kind !== "g").map((d) => ({ kind: d.kind, x: (d.x - 128) * scale, y: (d.y - 128) * scale, r: LARGE.dot * scale }));
}

const still = "motion-reduce:animate-none";
/** The lower part of the mark: its warm amber, flat. */
const amber = "fill-[color-mix(in_srgb,var(--color-brand)_55%,#ffd27a)]";

/**
 * The loader: the mark, still, inside one thin ring whose orange arc turns. Nothing else moves. `size` is the ring's size in pixels;
 * the mark is half of it.
 */
export function PlanetLoader({ size = 64, className }) {
  // The mark builds itself from its own parts (the logo file, revealed through masks; nothing redrawn): the lobe swells up, the
  // capsule's outline draws round from the top, the brackets glide in from either side and settle, then it fades and starts over.
  // Ink in the text colour, so it follows the theme. Under reduced motion it stands whole. See index.css `pbf-*`.
  const id = useId().replace(/[^a-zA-Z0-9_-]/g, "");
  const part = (mask) => <g mask={`url(#${id}-${mask})`}><rect width="256" height="256" fill="currentColor" mask={`url(#${id}-s)`} /></g>;
  return (
    <span aria-hidden="true" className={cn("relative inline-grid shrink-0 place-items-center text-fg", className)} style={{ width: size, height: size }}>
      <svg viewBox="0 0 256 256" width={Math.round(size * 0.86)} height={Math.round(size * 0.86)} className="pb-form overflow-visible">
        <defs>
          <mask id={`${id}-s`} style={{ maskType: "alpha" }}><image href="/brand/mark-black.svg" width="256" height="256" /></mask>
          <mask id={`${id}-b`}>
            <rect width="256" height="256" fill="#000" />
            <circle className="pbf-lobe" cx="76" cy="125" r="64" fill="#fff" />
            <circle className="pbf-sweep" cx="145" cy="141" r="60" fill="none" stroke="#fff" strokeWidth="122" pathLength="100" strokeDasharray="100" transform="rotate(-90 145 141)" />
            <rect x="108" y="114" width="78" height="52" fill="#000" />
          </mask>
          <mask id={`${id}-l`}><rect x="106" y="112" width="38" height="56" fill="#fff" /></mask>
          <mask id={`${id}-r`}><rect x="150" y="112" width="38" height="56" fill="#fff" /></mask>
        </defs>
        {part("b")}
        <g className="pbf-left">{part("l")}</g>
        <g className="pbf-right">{part("r")}</g>
      </svg>
    </span>
  );
}

/**
 * Something small is working (a button, a line of text): a ring with a turning arc. Brand orange; `text-current` takes the colour of
 * the text around it (a primary button). `label={null}` when the words beside it already say what is happening.
 */
export function DotSpinner({ className, label = "Working" }) {
  return (
    <svg viewBox="0 0 16 16" role={label ? "status" : undefined} aria-label={label || undefined} aria-hidden={label ? undefined : true}
      className={cn("inline-block size-3.5 shrink-0 text-brand animate-[spin_0.8s_linear_infinite]", still, className)}>
      <circle cx="8" cy="8" r="6.25" fill="none" stroke="currentColor" strokeOpacity="0.22" strokeWidth="2" />
      <circle cx="8" cy="8" r="6.25" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeDasharray="11 40" />
    </svg>
  );
}

/** A hairline across the top while something loads (moving to another page): a short orange stretch that runs left to right. */
export function DotProgress({ active, className }) {
  if (!active) return null;
  return (
    <div role="progressbar" aria-label="Loading the page" className={cn("pointer-events-none relative h-0.5 animate-fade overflow-hidden", className)}>
      <div className={cn("absolute inset-y-0 left-0 w-[30%] rounded-full bg-brand shadow-[0_0_10px_var(--color-brand)] animate-hairline", still)} />
    </div>
  );
}

const quiet = () => typeof window !== "undefined" && (document.visibilityState !== "visible" || window.matchMedia?.("(prefers-reduced-motion: reduce)").matches);

/** How often the live mark plays, on one clock for the whole page, so a mark drawn again (Studio's top bar on each page) keeps the beat. */
const BEAT = 20000;
const untilBeat = () => BEAT - (performance.now() % BEAT);

/**
 * The Pawabase mark that comes alive once in a while: every twenty seconds (and on hover) it dissolves into dots that fly back
 * together into the planet, then the mark returns. Still when motion is reduced or the tab is hidden.
 */
export function LiveMark({ size = 24, title = "Pawabase", className }) {
  const [play, setPlay] = useState(0);
  useEffect(() => {
    let timer;
    const next = () => {
      timer = setTimeout(() => {
        if (!quiet()) setPlay((n) => Math.abs(n) + 1);
        next();
      }, untilBeat() + 20);
    };
    next();
    return () => clearTimeout(timer);
  }, []);
  useEffect(() => {
    if (play <= 0) return undefined;
    const timer = setTimeout(() => setPlay((n) => -Math.abs(n)), 1800);
    return () => clearTimeout(timer);
  }, [play]);
  const on = play > 0;
  return (
    <span className={cn("relative inline-grid shrink-0 place-items-center", className)} style={{ width: size, height: size }} onMouseEnter={() => !on && !quiet() && setPlay((n) => Math.abs(n) + 1)}>
      <BrandMark key={`m${play}`} size={size} alt={title} className={cn(on && "animate-markout")} />
      {on && (
        <svg key={`d${play}`} viewBox="-14 -14 284 284" width={size} height={size} aria-hidden="true" className="pointer-events-none absolute inset-0 overflow-visible">
          {GRIDS.tiny.dots.filter((d) => d.kind !== "g").map((d) => (
            <circle
              key={`${d.x},${d.y}`}
              cx={d.x}
              cy={d.y}
              r={GRIDS.tiny.dot}
              className={cn("origin-center animate-assemble [transform-box:fill-box]", d.kind === "l" ? amber : "fill-brand")}
              style={{ "--dx": `${(d.dx * 1.4).toFixed(1)}px`, "--dy": `${(d.dy * 1.4).toFixed(1)}px`, animationDelay: `${(d.gather * 0.6).toFixed(3)}s` }}
            />
          ))}
        </svg>
      )}
    </span>
  );
}

/**
 * Something is being set up (a new project's address): a small field of dots, like an activity graph, lighting up in a wave
 * that runs left to right, each dot to its own strength. Still, it shows the strengths without the wave.
 *
 * With `progress` (0 to 1) it is also a progress bar: the columns done so far are lit solid, left to right, and only the
 * columns still to come keep shimmering.
 */
export function SetupCells({ rows = 3, columns = 24, label = "Being set up", progress, className }) {
  const pitch = 5;
  const done = progress == null ? 0 : Math.round(Math.min(1, Math.max(0, progress)) * columns);
  return (
    <svg role={progress == null ? "status" : "progressbar"} aria-label={label} aria-valuenow={progress == null ? undefined : Math.round(progress * 100)} aria-valuemin={progress == null ? undefined : 0} aria-valuemax={progress == null ? undefined : 100}
      width={columns * pitch} height={rows * pitch} viewBox={`0 0 ${columns * pitch} ${rows * pitch}`} className={cn("inline-block shrink-0 align-middle", className)}>
      <title>{label}</title>
      {Array.from({ length: rows * columns }, (_, n) => {
        const peak = 0.35 + noise(n + 31) * 0.65;
        const column = n % columns, row = Math.floor(n / columns);
        const lit = column < done;
        return (
          <circle
            key={n}
            cx={column * pitch + pitch / 2}
            cy={row * pitch + pitch / 2}
            r="1.25"
            className={cn("fill-brand transition-opacity duration-700", lit ? "" : cn("animate-cell", still))}
            style={lit ? { opacity: 0.95, transitionDelay: `${(row * 0.08 + column * 0.02).toFixed(2)}s` } : { "--peak": peak.toFixed(2), opacity: (peak * 0.6).toFixed(2), animationDelay: `${(column * 0.06 + row * 0.12 + noise(n) * 0.2).toFixed(3)}s` }}
          />
        );
      })}
    </svg>
  );
}
