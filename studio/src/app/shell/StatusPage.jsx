// What the dashboard and Studio show instead of a page: a page that does not exist, a failure, being offline, the server having trouble,
// or no access. One drawing in the website's dotted texture, a heading, a line, and a way forward. It works with or without the router
// (Studio has none), so its links are plain links.
import { useEffect, useId, useState } from "react";
import { buttonClass, cn } from "@/shared/ui";
import { LogoMark } from "@/shared/dashboard/Logo";
import { ThemeToggle } from "@/shared/dashboard/ThemeToggle";
import { getLastFailure, openSupport, supportMailto } from "@/app/cloud/support";

/** Which screen an error deserves. `401` is not here: a lost session goes straight to the sign-in page (see `isSignedOut`). */
export function kindOf(error) {
  const status = Number(error?.status ?? NaN);
  if (status === 0 || (typeof navigator !== "undefined" && navigator.onLine === false) || /failed to fetch|network|load failed|cannot reach/i.test(String(error?.message || ""))) return "offline";
  if (status === 404) return "not-found";
  if (status === 403) return "forbidden";
  if (status >= 500) return "unavailable";
  return "error";
}

/** The session is gone: the only thing to do is to sign in again. */
export const isSignedOut = (error) => Number(error?.status) === 401;

/** Send the browser to the sign-in page, coming back here afterwards. */
export function signInAgain() {
  const next = window.location.pathname + window.location.search;
  if (["/login", "/signup"].includes(window.location.pathname)) return;
  window.location.replace(`/login?next=${encodeURIComponent(next)}`);
}

const TEXT = {
  "not-found": {
    title: "This page doesn't exist",
    lead: "The address may be mistyped, or the page has moved.",
  },
  error: {
    title: "Something went wrong",
    lead: "This page ran into a problem while loading. Your projects and data are safe.",
  },
  offline: {
    title: "Can't reach Pawabase",
    lead: "Check your connection. This page tries again as soon as you're back online.",
  },
  unavailable: {
    title: "Pawabase is having trouble",
    lead: "This one is on our side, not yours. Try again in a minute.",
  },
  forbidden: {
    title: "You don't have access to this",
    lead: "It belongs to an organization or project you're not a member of. Ask one of its owners to invite you.",
  },
};

// ── the drawings ──────────────────────────────────────────────────────────
// Each is a shape that lets a grid of orange dots show through, fading out toward the bottom: the website's texture.

function Dotted({ width, height, pitch = 6, children, label }) {
  const id = useId().replace(/[^a-zA-Z0-9]/g, "");
  return (
    <svg
      width={width}
      height={height}
      viewBox={`0 0 ${width} ${height}`}
      role="img"
      aria-label={label}
      className="max-w-full text-brand mask-[linear-gradient(to_bottom,#000_45%,transparent_100%)] motion-safe:animate-[status-breathe_5s_ease-in-out_infinite]"
    >
      <defs>
        <pattern id={`${id}d`} width={pitch} height={pitch} patternUnits="userSpaceOnUse">
          <circle cx={pitch / 2} cy={pitch / 2} r={pitch * 0.34} fill="currentColor" />
        </pattern>
        <mask id={`${id}m`} maskUnits="userSpaceOnUse" x="0" y="0" width={width} height={height}>
          <g fill="#fff" stroke="#fff">{children}</g>
        </mask>
      </defs>
      <rect width={width} height={height} fill={`url(#${id}d)`} mask={`url(#${id}m)`} />
    </svg>
  );
}

const NUMERALS = { fontFamily: "var(--font-sans)", fontWeight: 800, letterSpacing: "-0.04em" };

function Drawing({ kind }) {
  if (kind === "not-found") {
    return (
      <Dotted width={340} height={150} pitch={6} label="404">
        <text x="170" y="128" textAnchor="middle" fontSize="150" stroke="none" style={NUMERALS}>404</text>
      </Dotted>
    );
  }
  if (kind === "offline") {
    // A cloud, cut through: solid shapes read best in dots, and the cut is a gap rather than a line.
    return (
      <Dotted width={200} height={150} pitch={5} label="Offline">
        <g stroke="none">
          <circle cx="66" cy="92" r="32" />
          <circle cx="104" cy="68" r="44" />
          <circle cx="146" cy="94" r="30" />
          <rect x="66" y="88" width="80" height="36" />
        </g>
        <path d="M44 20 166 140" fill="none" stroke="#000" strokeWidth="16" strokeLinecap="round" />
      </Dotted>
    );
  }
  if (kind === "forbidden") {
    // A padlock.
    return (
      <Dotted width={150} height={150} pitch={5} label="No access">
        <path d="M48 66V48a27 27 0 0 1 54 0v18" fill="none" strokeWidth="13" strokeLinecap="round" />
        <rect x="28" y="64" width="94" height="72" rx="14" stroke="none" />
      </Dotted>
    );
  }
  if (kind === "unavailable") {
    return (
      <Dotted width={340} height={150} pitch={6} label="Server error">
        <text x="170" y="128" textAnchor="middle" fontSize="150" stroke="none" style={NUMERALS}>5xx</text>
      </Dotted>
    );
  }
  // Something went wrong: a ring with a mark in it.
  return (
    <Dotted width={150} height={150} pitch={5} label="Error">
      <circle cx="75" cy="75" r="60" fill="none" strokeWidth="13" />
      <path d="M75 40v42" fill="none" strokeWidth="14" strokeLinecap="round" />
      <circle cx="75" cy="106" r="8.5" stroke="none" />
    </Dotted>
  );
}

// ── the page ──────────────────────────────────────────────────────────────

/** What went wrong, for a support message: copyable, and folded away until asked for. */
function Details({ error }) {
  const [open, setOpen] = useState(false);
  const [copied, setCopied] = useState(false);
  if (!error) return null;
  const text = [
    error.message || String(error),
    error.status ? `Status: ${error.status}` : null,
    error.code ? `Code: ${error.code}` : null,
    error.requestId ? `Request id: ${error.requestId}` : null,
    `Page: ${window.location.pathname}`,
    `Time: ${new Date().toISOString()}`,
  ].filter(Boolean).join("\n");
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch { /* no clipboard: the text is on screen to select */ }
  };
  return (
    <div className="w-full">
      <button type="button" className="text-ui-sm font-medium text-muted underline-offset-3 hover:text-fg hover:underline" aria-expanded={open} onClick={() => setOpen(!open)}>
        {open ? "Hide details" : "Show details"}
      </button>
      {open && (
        <div className="mt-2.5 animate-enter rounded-control border border-line bg-sunken text-left">
          <pre className="m-0 max-h-48 overflow-auto px-3.5 py-3 font-mono text-ui-sm leading-[1.6] whitespace-pre-wrap break-words text-muted">{text}</pre>
          <div className="flex justify-end border-t border-line px-2 py-1.5">
            <button type="button" className={buttonClass("ghost", "sm")} onClick={copy}>{copied ? "Copied" : "Copy details"}</button>
          </div>
        </div>
      )}
    </div>
  );
}

/** The request id to quote, and a way to tell us: the Help form when it is on the page, an email with the details filled in otherwise. */
function SupportLine({ error }) {
  const [copied, setCopied] = useState(false);
  const failure = getLastFailure();
  const requestId = error?.requestId || failure?.requestId;
  const contact = () => {
    const given = requestId ? { status: error?.status, message: error?.message, requestId, path: window.location.pathname } : failure;
    if (!openSupport({ kind: "bug", failure: given })) window.location.href = supportMailto(undefined, { subject: "Something went wrong in Pawabase", error: { message: error?.message, requestId } });
  };
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(requestId);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch { /* the id is on screen to select */ }
  };
  return (
    <div className="flex flex-wrap items-center justify-center gap-2 text-ui-sm text-muted">
      {requestId && (
        <button type="button" onClick={copy} title="Copy the request id" className="inline-flex items-center gap-1.5 rounded-chip border border-line bg-sunken px-2 py-0.5 font-mono text-xs text-muted transition-colors hover:text-fg">
          {copied ? "Copied" : requestId}
        </button>
      )}
      <button type="button" onClick={contact} className="font-medium text-muted underline-offset-3 hover:text-fg hover:underline">Contact support</button>
    </div>
  );
}

/**
 * A whole screen (`fill`, the default: top-level pages and Studio before its frame is up) or a block inside the dashboard's frame.
 * `onRetry` adds Try again; without it the page reloads. Offline pages retry by themselves when the connection comes back.
 */
export default function StatusPage({ kind = "error", title, lead, error, onRetry, home = "/", homeLabel = "Go to your dashboard", fill = true, children }) {
  const text = TEXT[kind] || TEXT.error;
  const retry = onRetry || (() => window.location.reload());
  const canGoBack = typeof window !== "undefined" && window.history.length > 1;

  useEffect(() => {
    if (kind !== "offline") return undefined;
    window.addEventListener("online", retry);
    return () => window.removeEventListener("online", retry);
  }, [kind, retry]);

  useEffect(() => {
    if (!fill) return undefined;
    const before = document.title;
    document.title = `${kind === "not-found" ? "Page not found" : text.title} · Pawabase`;
    return () => { document.title = before; };
  }, [fill, kind, text.title]);

  const body = (
    <div className="flex w-[min(460px,100%)] animate-enter flex-col items-center gap-5 text-center">
      <Drawing kind={kind} />
      <div className="flex flex-col gap-2">
        <h1 className="text-display-md leading-tight font-semibold tracking-[-0.02em] text-fg">{title || text.title}</h1>
        <p className="text-base leading-normal text-muted">{lead || text.lead}</p>
      </div>
      {kind === "not-found" && (
        <code className="max-w-full truncate rounded-chip border border-line bg-sunken px-2.5 py-1 font-mono text-ui-sm text-muted">{typeof window !== "undefined" ? window.location.pathname : ""}</code>
      )}
      <div className="flex flex-wrap items-center justify-center gap-2">
        {kind === "not-found" || kind === "forbidden" ? (
          <>
            <a href={home} className={buttonClass("primary")}>{homeLabel}</a>
            {canGoBack && <button type="button" className={buttonClass("secondary")} onClick={() => window.history.back()}>Go back</button>}
          </>
        ) : (
          <>
            <button type="button" className={buttonClass("primary")} onClick={retry}>Try again</button>
            <a href={home} className={buttonClass("secondary")}>{homeLabel}</a>
          </>
        )}
      </div>
      {children}
      {(kind === "error" || kind === "unavailable") && <SupportLine error={error} />}
      {(kind === "error" || kind === "unavailable") && <Details error={error} />}
    </div>
  );

  if (!fill) return <div role="alert" className="grid min-h-[60vh] place-items-center px-6 py-12">{body}</div>;
  return (
    <div role={kind === "not-found" ? undefined : "alert"} className="relative isolate flex min-h-svh flex-col bg-canvas text-fg">
      <div aria-hidden className="pointer-events-none absolute inset-x-0 top-0 -z-1 h-[380px] bg-[radial-gradient(60%_100%_at_50%_0%,color-mix(in_srgb,var(--color-brand)_30%,transparent)_0%,transparent_70%)]" />
      <header className="flex items-center justify-between px-5 py-3.5">
        <a href="/" aria-label="Pawabase" className="rounded-control"><LogoMark size={30} /></a>
        <ThemeToggle />
      </header>
      <main className="grid flex-1 place-items-center px-6 pb-20">{body}</main>
    </div>
  );
}
