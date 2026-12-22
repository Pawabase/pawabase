import { createContext, useContext } from "react";
import { createPortal } from "react-dom";
import { useHeaderSlot } from "@/shared/ui/headerSlot";
import { cva } from "class-variance-authority";
import { Icon } from "@/shared/components/icons";
import Art, { ArtContext, ArtIcon, artFor, guideFor } from "@/shared/components/illustrations";
import { cn } from "@/shared/ui/cn";
import { buttonClass, ChoiceStyle, InPanel } from "@/shared/ui/controls";
import { Ticker } from "@/shared/ui/motion";
import { DotSpinner, PlanetLoader } from "@/shared/ui/loader";

/* ── page frame ───────────────────────────────────────────────────────────────────────────────────────────────────── */

/**
 * The head of a page: title, a line of description, actions on the right.
 * variant "bar" (Studio): full width with a hairline under it. variant "plain" (the dashboard): sits in the page column.
 */
export function PageHead({ title, description, actions, variant = "bar", className, tab }) {
  // A tab strip above this head already says the same words. Keep the description and the actions.
  const showTitle = Boolean(title) && title !== tab;
  // In Studio the page's actions sit in the page header at the top, beside Ask Pawa, so each section brings its own buttons there.
  const slot = useHeaderSlot();
  const lifted = variant === "bar" && slot && actions ? createPortal(<div className="flex items-center gap-2" data-tour="page-actions">{actions}</div>, slot) : null;
  if (lifted && !showTitle && !description) return lifted;
  return (
    <div
      data-bleed={variant === "bar" ? "" : undefined}
      className={cn(
        "flex shrink-0 animate-fade flex-wrap items-center justify-between gap-x-6 gap-y-3",
        variant === "bar" ? "min-h-19 border-b border-line px-gutter py-[18px]" : "",
        className,
      )}
    >
      {(showTitle || description) && (
        <div className="min-w-0">
          {showTitle && <h1 className={variant === "bar" ? "text-display-sm" : "text-display-md tracking-[-0.025em]"}>{title}</h1>}
          {description && <p className={cn("max-w-[760px] text-ui leading-[1.55] text-muted", showTitle && "mt-1.5")}>{description}</p>}
        </div>
      )}
      {actions && !lifted && <div className="flex max-w-full flex-wrap items-center gap-2" data-tour="page-actions">{actions}</div>}
      {lifted}
    </div>
  );
}

/** Actions for Studio's page header, from a page that draws its own head: placed in the header, or right here where there is none. */
export function HeaderActions({ children }) {
  const slot = useHeaderSlot();
  return slot ? createPortal(<div className="flex items-center gap-2" data-tour="page-actions">{children}</div>, slot) : children;
}

/**
 * A page's content under its head and tabs: inset by the gutter, regions 16px apart, each fading up a moment after the one before.
 * `narrow` keeps forms at a readable width.
 */
export function PageBody({ children, narrow = false, className }) {
  return (
    <div className={cn("flex flex-col gap-4 px-gutter pt-4 pb-12", narrow && "w-full max-w-[808px]", stagger, className)}>
      {children}
    </div>
  );
}

/** Children fade up one after another (the landing page's reveal), capped so long pages never wait. */
export const stagger = "*:animate-enter [&>:nth-child(2)]:[animation-delay:40ms] [&>:nth-child(3)]:[animation-delay:80ms] [&>:nth-child(4)]:[animation-delay:120ms] [&>:nth-child(5)]:[animation-delay:160ms] [&>:nth-child(n+6)]:[animation-delay:200ms]";

/** A row of controls over a list: search, filters, a count, the main action at the end. */
export function Toolbar({ children, className }) {
  return <div className={cn("flex flex-wrap items-center gap-2", className)}>{children}</div>;
}

/* ── containers ───────────────────────────────────────────────────────────────────────────────────────────────────── */

/** One tone: a section is a single bordered box with its title inside it; the content sits straight on it. */
export const tray = "overflow-hidden rounded-lg border border-line bg-surface";
export const panel = "bg-transparent";

/**
 * How deep a container sits. Only the outermost container on a surface is a tray with a raised panel; one inside a panel (a Section
 * in a dialog, a Card in a Section) is drawn flat, with a hairline and a ruled head, so frames never stack two and three deep.
 * Dialogs set it for their body (it is already a panel).
 */
export const Nested = createContext(false);

function FlatHead({ title, description, icon, head, actions, small, ruled }) {
  return (
    <div className={cn("flex flex-wrap items-center justify-between gap-x-3 gap-y-2 px-4", ruled ? "border-b border-line py-2.5" : "pt-3 pb-1", small ? "min-h-11" : "min-h-12")}>
      {head ?? (
        <div className="flex min-w-0 items-center gap-2.5">
          {icon && <Icon name={icon} size={16} className="shrink-0 text-muted" />}
          <div className="min-w-0">
            <h3 className="text-body font-semibold tracking-[-0.01em]">{title}</h3>
            {description && <p className="mt-0.5 text-ui-sm text-muted">{description}</p>}
          </div>
        </div>
      )}
      {actions && <div className="flex shrink-0 items-center gap-2">{actions}</div>}
    </div>
  );
}

/**
 * A container, after Clerk's: a tray with its head (title, description, actions) sitting on it, and the body on a raised panel inside.
 * `head` puts other controls in the head instead of a title (a card's own tabs). `flush` drops the panel's padding (a table or a list
 * fills it edge to edge); `bleed` is the same, for a page's main list.
 */
export function Card({ title, description, icon, head, actions, children, flush, bleed, className, bodyClassName, as: Tag = "section", ...props }) {
  const edge = flush || bleed;
  // Inside a docked panel a card is a flat section: a rule above it, no rounded box.
  if (useContext(FlatSections)) return <Section title={title} description={description} icon={icon} actions={actions} flush={edge} className={className}>{children}</Section>;
  // One tone, everywhere: a hairline box with a ruled head and the content straight under it (no grey tray, no raised inner panel).
  if (true) { // eslint-disable-line no-constant-condition
    return (
      <Tag className={cn("flex min-w-0 shrink-0 flex-col overflow-hidden rounded-lg border border-line bg-surface", edge && "[&_tbody_tr:last-child>td]:border-b-0", className)} {...props}>
        {(title || head || actions) && <ChoiceStyle.Provider value="segmented"><FlatHead {...{ title, description, icon, head, actions }} ruled={edge} /></ChoiceStyle.Provider>}
        {edge ? children : <div className={cn("flex min-w-0 flex-col gap-3 px-4 py-3.5", bodyClassName)}>{children}</div>}
      </Tag>
    );
  }
  // With nothing to put on a tray, the card is the panel alone: a tray round a bare panel reads as a doubled border.
  if (!(title || head || actions)) {
    return (
      <Tag className={cn("flex min-w-0 shrink-0 flex-col", panel, edge ? "overflow-hidden" : "gap-3 px-inset pt-inset-y pb-inset", className, bodyClassName)} {...props}>
        <Nested.Provider value={true}>{children}</Nested.Provider>
      </Tag>
    );
  }
  return (
    <Tag className={cn("flex shrink-0 flex-col", tray, className)} {...props}>
      {(title || head || actions) && (
        <ChoiceStyle.Provider value="segmented">
          <div className="flex min-h-12 flex-wrap items-center justify-between gap-x-3 gap-y-2 px-[14px] pt-2.5 pb-3">
            {head ?? (
              <div className="flex min-w-0 items-center gap-2.5">
                {icon && <Icon name={icon} size={18} className="shrink-0 text-muted" />}
                <div className="min-w-0">
                  <h2 className="text-base font-semibold tracking-[-0.01em]">{title}</h2>
                  {description && <p className="mt-0.5 text-ui-sm text-muted">{description}</p>}
                </div>
              </div>
            )}
            {actions && <div className="flex shrink-0 items-center gap-2">{actions}</div>}
          </div>
        </ChoiceStyle.Provider>
      )}
      <Nested.Provider value={true}>
        {edge
          ? <div className={cn("flex min-w-0 flex-1 flex-col overflow-hidden", panel, bodyClassName)}>{children}</div>
          : <div className={cn("flex min-w-0 flex-col gap-3 px-inset pt-inset-y pb-inset", panel, bodyClassName)}>{children}</div>}
      </Nested.Provider>
    </Tag>
  );
}

/** A group of fields inside a sheet or a card: a small head and a padded body; options in it read as radios. */
/** Inside a flat panel (the docked user panel) sections are plain blocks: a rule above each, no tinted box, no card. */
export const FlatSections = createContext(false);

export function Section({ title, description, icon, actions, children, className, flush }) {
  const inPanel = useContext(InPanel);
  if (useContext(FlatSections)) {
    return (
      <section className={cn("flex min-w-0 shrink-0 flex-col border-t border-line first:border-t-0", inPanel && "-mx-6 -mt-4 first:mt-0", className)}>
        {(title || actions) && (
          <div className={cn("flex min-h-10 items-center justify-between gap-3 pt-4 pb-2", inPanel ? "px-6" : "px-5")}>
            <div className="min-w-0">
              <h3 className="text-ui font-semibold">{title}</h3>
              {description && <p className="mt-0.5 text-ui-sm text-muted">{description}</p>}
            </div>
            {actions && <div className="flex shrink-0 items-center gap-2">{actions}</div>}
          </div>
        )}
        <div className={cn("flex min-w-0 flex-col gap-3", flush ? "" : inPanel ? "px-6 pb-5" : "px-5 pb-4")}>{children}</div>
      </section>
    );
  }
  const nested = useContext(Nested);
  // A group of fields in the big panel is a form: a compact column, centred, instead of stretching across the whole width.
  const compact = useContext(InPanel) && "mx-auto w-full max-w-[720px]";
  if (nested) {
    return (
      <section className={cn("flex min-w-0 shrink-0 flex-col overflow-hidden rounded-card border border-line", compact, className)}>
        {(title || actions) && <FlatHead {...{ title, description, icon, actions }} small ruled={flush} />}
        <ChoiceStyle.Provider value="radio">
          {flush ? children : <div className="flex min-w-0 flex-col gap-3 px-4 py-3.5">{children}</div>}
        </ChoiceStyle.Provider>
      </section>
    );
  }
  return (
    <section className={cn("flex shrink-0 flex-col", tray, compact, className)}>
      {(title || actions) && (
        <div className="flex min-h-[46px] items-center justify-between gap-3 px-[14px] pt-2.5 pb-3">
          <div className="flex min-w-0 items-center gap-2.5">
            {icon && <Icon name={icon} size={17} className="shrink-0 text-muted" />}
            <div className="min-w-0">
              <h3 className="text-body font-semibold tracking-[-0.01em]">{title}</h3>
              {description && <p className="mt-0.5 text-ui-sm text-muted">{description}</p>}
            </div>
          </div>
          {actions && <div className="flex shrink-0 items-center gap-2">{actions}</div>}
        </div>
      )}
      <ChoiceStyle.Provider value="radio">
        <Nested.Provider value={true}>
          {flush ? <div className={cn("min-w-0 overflow-hidden", panel)}>{children}</div> : <div className={cn("flex min-w-0 flex-col gap-3 px-inset py-inset-y", panel)}>{children}</div>}
        </Nested.Provider>
      </ChoiceStyle.Provider>
    </section>
  );
}

/** A label over a value, in a ruled strip of figures. */
export function Figure({ label, value, sub, tone, className }) {
  return (
    <div className={cn("flex min-w-0 flex-col gap-1 px-gutter py-[18px]", className)}>
      <span className="text-ui font-medium text-muted">{label}</span>
      <span className={cn("text-display-md leading-[1.15] font-semibold tracking-[-0.02em] tabular-nums", tone === "warn" ? "text-warn" : tone === "bad" ? "text-danger" : "text-fg")}>{value}</span>
      {sub && <span className="text-xs text-faint">{sub}</span>}
    </div>
  );
}

/** A row of Figures divided by hairlines. */
export function Figures({ children, className }) {
  return <div className={cn("grid auto-cols-fr grid-flow-col divide-x divide-line max-navigation:grid-flow-row max-navigation:grid-cols-2 max-navigation:divide-x-0", className)}>{children}</div>;
}

/* ── badges and states ────────────────────────────────────────────────────────────────────────────────────────────── */

/** A small label. tone: neutral (default) · ok · warn · danger · info · brand. `dot` adds a status dot; `pulse` makes it breathe. */
export const badgeVariants = cva(
  "inline-flex items-center gap-[5px] whitespace-nowrap rounded-full px-2 py-px text-caption font-medium-plus transition-colors duration-260 ease-smooth",
  {
    variants: {
      tone: {
        neutral: "bg-sunken text-muted",
        ok: "bg-ok-soft text-ok",
        warn: "bg-warn-soft text-warn",
        danger: "bg-danger-soft text-danger",
        info: "bg-info-soft text-info",
        brand: "bg-brand-soft text-brand-fg",
        outline: "border border-line bg-sunken text-muted",
      },
    },
    defaultVariants: { tone: "neutral" },
  },
);

const BADGE_TONES = ["neutral", "ok", "warn", "danger", "info", "brand", "outline"];
const TONE_ALIAS = { green: "ok", red: "danger", yellow: "warn", blue: "info", brand: "brand", lavender: "outline", sky: "outline", mint: "outline", peach: "outline", rose: "outline", butter: "outline" };
const STATUS_TONES = new Set(["ok", "warn", "danger", "info"]);

/** `tone` may be a token (ok, danger, …), an older colour word (green, red, …), or include "moving" / "state". */
export function Badge({ tone, dot, pulse, className, children }) {
  const words = String(tone || "").split(/\s+/).filter(Boolean);
  const named = words.map((w) => TONE_ALIAS[w] || w).find((w) => BADGE_TONES.includes(w)) || "neutral";
  const moving = pulse || words.includes("moving");
  const withDot = (dot ?? STATUS_TONES.has(named)) && named !== "ok";
  return (
    <span className={cn(badgeVariants({ tone: named }), words.includes("state") && "animate-settle", className)}>
      {withDot && <span className={cn("size-1.5 shrink-0 rounded-full bg-current", moving && "animate-[breathe_1.6s_ease-in-out_infinite,ping-soft_1.6s_ease-out_infinite]")} />}
      {children}
    </span>
  );
}

const STATUS = {
  succeeded: "ok", completed: "ok", delivered: "ok", accepted: "ok", ok: "ok", sent: "ok", active: "info",
  running: "info", queued: "info", retrying: "warn", pending: "warn", suppressed: "warn",
  failed: "danger", error: "danger", dead: "danger", revoked: "danger", rejected: "danger",
};
const MOVING = new Set(["running", "queued", "retrying", "pending", "provisioning", "deploying", "connecting", "starting", "restoring", "creating"]);

/** A state as a badge. Keyed on the value, so a change of state plays its entrance again; states still in progress pulse. */
export function Status({ value }) {
  return <Badge key={String(value)} tone={STATUS[value] || "neutral"} dot={!!STATUS[value]} pulse={MOVING.has(value)} className="animate-settle">{value ?? "—"}</Badge>;
}

const PROJECT_STATE = {
  creating: ["bg-brand animate-[breathe_1.6s_ease-in-out_infinite,ping-soft_1.6s_ease-out_infinite] text-brand", "Creating"],
  running: ["bg-ok", "Running"],
  paused: ["bg-faint", "Paused"],
  failed: ["bg-danger", "Failed"],
};

/** A project's state as a dot and a word, keyed so that Creating → Running is seen, not just repainted. */
export function ProjectState({ state }) {
  const [dot, label] = PROJECT_STATE[state] || ["bg-faint", state || "Unknown"];
  return (
    <span key={state} className={cn("inline-flex animate-settle items-center gap-[7px] whitespace-nowrap text-ui", state === "paused" ? "text-muted" : "text-fg")}>
      {state !== "running" && <span className={cn("size-[7px] shrink-0 rounded-full", dot)} />}{label}
    </span>
  );
}

/* ── messages ─────────────────────────────────────────────────────────────────────────────────────────────────────── */

/** A message in the flow of the page. tone: info · ok · warn · error. */
export const alertVariants = cva("rounded-card border px-3.5 py-[11px] text-ui leading-normal [&_a]:underline", {
  variants: {
    tone: {
      info: "border-info/25 bg-info-soft text-info",
      ok: "border-ok/25 bg-ok-soft text-ok",
      warn: "border-warn/25 bg-warn-soft text-warn",
      error: "border-danger/25 bg-danger-soft text-danger",
      neutral: "border-line-strong bg-surface text-muted",
    },
  },
  defaultVariants: { tone: "info" },
});

export function Alert({ tone = "info", className, children, ...props }) {
  return <div role={tone === "error" ? "alert" : "status"} className={cn(alertVariants({ tone }), "animate-enter", className)} {...props}>{children}</div>;
}

export function ErrorNote({ error, className }) {
  if (!error) return null;
  return <Alert tone="error" className={className}>{error.message || String(error)}</Alert>;
}

/* ── loading and empty ────────────────────────────────────────────────────────────────────────────────────────────── */

/** The small "Beta" mark beside the logo: a dashed pill with a four-dot mark (the last dot dimmed: not finished yet) and the word in mono capitals. Still. */
export function BetaBadge({ className }) {
  return (
    <span title="Pawabase is in beta" className={cn("inline-flex h-[19px] shrink-0 select-none items-center gap-1.5 rounded-full border border-dashed border-brand-line bg-brand-soft pr-2 pl-1.5 font-mono text-3xs leading-none font-semibold uppercase tracking-[0.14em] text-brand-fg", className)}>
      <svg aria-hidden="true" viewBox="0 0 8 8" className="size-2 fill-brand">
        <circle cx="1.7" cy="1.7" r="1.2" /><circle cx="6.3" cy="1.7" r="1.2" /><circle cx="1.7" cy="6.3" r="1.2" /><circle cx="6.3" cy="6.3" r="1.2" opacity="0.4" />
      </svg>
      Beta
    </span>
  );
}

/** Something small is loading: the dot spinner (nine dots, one chasing round). */
export function Spinner({ className, label = "Loading" }) {
  return <DotSpinner label={label} className={cn("size-4", className)} />;
}

/**
 * A region is loading: the Pawabase planet gathering itself in dots, centred in about the height the content will take
 * (`rows` lines of it), so the page does not jump when the content arrives.
 */
export function Skeleton({ rows = 4, className }) {
  return (
    <div role="status" aria-label="Loading" className={cn("grid place-items-center px-gutter py-5", className)} style={{ minHeight: Math.max(96, rows * 30 + 24) }}>
      <PlanetLoader size={44} />
    </div>
  );
}

/** The scene for an empty list or page: `art` (a scene or section name), or the page you are on. */
function useArtKind(art) {
  const section = useContext(ArtContext);
  return artFor(art || section);
}

/** An empty list inside a container: the page's scene, small and without its floating values, and a line. */
export function Empty({ children, art, className }) {
  const kind = useArtKind(art);
  return (
    <div className={cn("flex animate-fade flex-col items-center justify-center gap-3 px-6 pt-6 pb-8 text-center", className)}>
      <div className="w-full max-w-[340px]"><Art kind={kind} compact /></div>
      <div className="max-w-[420px] text-ui leading-[1.55] text-muted">{children}</div>
    </div>
  );
}

/**
 * A page or section with nothing in it yet: the page's scene, a title, a line, the action, a link to the docs and, with `guide` (or your own
 * `steps`), three numbered steps that say what comes next. `art` picks the scene; `docs={false}` hides the docs link.
 */
export function EmptyState({ title, children, action, secondary, hint, art, guide = false, steps, docs, framed = false, className }) {
  const kind = useArtKind(art);
  // A section can share another's picture but keep its own guide (Enterprise sign-in draws the organizations scene).
  const known = guideFor(art) || guideFor(kind);
  const link = docs === false ? null : docs || known?.docs;
  const shown = steps || (guide && known?.steps) || null;
  return (
    <div className={cn("flex animate-fade flex-col items-center px-6 pt-6 pb-10 text-center", framed && "rounded-card border border-line bg-surface", className)}>
      <div className="w-full max-w-[560px] animate-settle [animation-delay:60ms]"><Art kind={kind} /></div>
      {title && <h2 className="mt-5 text-display-md leading-[1.15] font-semibold tracking-[-0.025em] text-fg max-phone:text-display-sm">{title}</h2>}
      {children && <div className="mt-3 max-w-[540px] text-heading leading-[1.6] text-muted">{children}</div>}
      {hint && <code className="mt-4 inline-flex items-center gap-2 rounded-control border border-line bg-sunken px-3 py-1.5 text-xs text-muted">{hint}</code>}
      {(action || secondary || link) && (
        <div className="mt-6 flex flex-wrap justify-center gap-2.5 [&>a]:h-10 [&>a]:px-4 [&>a]:text-body [&>button]:h-10 [&>button]:px-4 [&>button]:text-body">
          {action}
          {secondary}
          {link && <a href={link} target="_blank" rel="noreferrer" className={buttonClass("secondary")}>Read the docs<ArtIcon name="external" size={15} /></a>}
        </div>
      )}
      {shown && <Steps steps={shown} />}
    </div>
  );
}

/** Three numbered steps under an empty page: an icon, a number, a title and a line each. */
function Steps({ steps }) {
  return (
    <ol className="mt-10 grid w-full max-w-[980px] list-none grid-cols-3 gap-2.5 p-0 text-left max-tablet:grid-cols-1">
      {steps.map(([icon, title, text], i) => (
        <li key={title} className="flex flex-col gap-3 rounded-xl border border-[var(--art-card-edge)] bg-[image:var(--art-card-face)] p-6 shadow-[inset_0_1px_0_var(--art-card-lit)]">
          <div className="flex items-center justify-between">
            <span className="grid size-11 place-items-center rounded-lg border border-[var(--art-edge)] bg-[image:var(--art-face)] text-muted shadow-[var(--art-lift),var(--art-groove)]"><ArtIcon name={icon} size={18} /></span>
            <span className="font-mono text-ui-sm text-faint">{String(i + 1).padStart(2, "0")}</span>
          </div>
          <b className="mt-4 text-heading font-semibold text-fg">{title}</b>
          <p className="m-0 text-ui leading-[1.55] text-muted">{text}</p>
        </li>
      ))}
    </ol>
  );
}

/** Loading, error and empty states around a useApi()-style `state`. */
export function Loading({ state, children, empty }) {
  if (state.error) return <div className="p-4"><ErrorNote error={state.error} /></div>;
  if (state.loading && !state.data) return <Skeleton />;
  const rows = state.data?.data ?? state.data;
  if (empty && Array.isArray(rows) && rows.length === 0) return typeof empty === "string" ? <Empty>{empty}</Empty> : empty;
  return children(state.data);
}

/** A figure in a ruled strip of tiles (icon, value, label). */
export function Tile({ icon, value, label, compact, className }) {
  return (
    <div className={cn("relative flex min-h-0 animate-enter flex-col gap-1 border-r border-line px-4 py-3.5 text-left last:border-r-0", compact && "flex-row items-center gap-3.5 px-inset py-4", className)}>
      {icon && <span className="grid place-items-center text-muted"><Icon name={icon} size={24} /></span>}
      <div className="flex flex-col gap-0.5">
        <b className="text-display-sm leading-[1.1] font-semibold tracking-[-0.02em] text-fg tabular-nums"><Ticker value={value} /></b>
        <span className="text-ui-sm font-medium text-muted">{label}</span>
      </div>
    </div>
  );
}

/** An icon in a small rounded square, beside a name in a list. */
export function IconTile({ icon, size = "md", tone = "neutral", className }) {
  const box = { lg: "size-9 rounded-control", md: "size-[30px] rounded-control", sm: "size-[26px] rounded-control" }[size];
  return (
    <span className={cn("inline-flex shrink-0 items-center justify-center bg-sunken text-muted", box, tone === "brand" && "border border-line-strong text-brand-fg", className)}>
      <Icon name={icon} size={size === "lg" ? 19 : size === "sm" ? 14 : 16} />
    </span>
  );
}
