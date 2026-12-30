import { router } from "@/app/core/nav";
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { Icon } from "@/shared/components/icons";
import { Button, celebrate, cn, copyToClipboard, useToast } from "@/shared/components/ui";
import { envHref } from "@/app/shell/Layout";
import { pathOf, pathsFor, readTour, stepsOf, writeTour } from "@/app/core/tour";
import { useEngine } from "@/app/core/engine";
import { selfHosted } from "@/app/core/host";
import Picture from "@/app/shell/tour/Pictures";

const PAD = 8;
const CARD_W = 400;
const LIST_W = 780;

function place(rect, preferred, width, cardHeight) {
  const w = window.innerWidth, h = window.innerHeight, gap = 18;
  if (!rect || preferred === "center") return { left: Math.max(12, (w - width) / 2), top: Math.max(12, (h - cardHeight) / 2) };
  const options = {
    right: { left: rect.right + gap, top: rect.top + rect.height / 2 - cardHeight / 2 },
    left: { left: rect.left - width - gap, top: rect.top + rect.height / 2 - cardHeight / 2 },
    bottom: { left: rect.left + rect.width / 2 - width / 2, top: rect.bottom + gap },
    top: { left: rect.left + rect.width / 2 - width / 2, top: rect.top - cardHeight - gap },
  };
  const fits = (p) => p.left >= 12 && p.left + width <= w - 12 && p.top >= 12 && p.top + cardHeight <= h - 12;
  const chosen = [preferred, "right", "bottom", "left", "top"].map((name) => options[name]).find(fits) || options[preferred] || options.bottom;
  return { left: Math.min(Math.max(12, chosen.left), w - width - 12), top: Math.min(Math.max(12, chosen.top), h - cardHeight - 12) };
}

const typing = () => ["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement?.tagName) || document.activeElement?.isContentEditable;
const tiny = "text-2xs font-semibold uppercase tracking-[0.12em] text-muted";
const quiet = "border-0 bg-transparent p-[6px_4px] font-inherit text-ui-sm font-semibold text-muted cursor-pointer transition-colors hover:text-fg";

function CloseButton({ onClick }) {
  return (
    <button type="button" className="grid size-7 shrink-0 cursor-pointer place-items-center rounded-control border-0 bg-transparent text-faint transition-colors hover:bg-hover hover:text-fg" aria-label="Close guide" onClick={onClick}>
      <Icon name="x" size={15} />
    </button>
  );
}

/** One rule per step: lit up to where you are. */
function Progress({ count, at }) {
  return (
    <div className="flex gap-1" aria-hidden="true">
      {Array.from({ length: count }, (_, i) => (
        <span key={i} className={cn("h-0.5 flex-1 transition-colors duration-[450ms] ease-smooth motion-reduce:transition-none", i <= at ? "bg-art" : "bg-line-strong")} />
      ))}
    </div>
  );
}

/** Choosing a guide: the goals as ruled rows, and beside them the picture of the one under the pointer. */
function Chooser({ paths, done, has, onOpen, onClose }) {
  const first = paths.find((item) => !done.includes(item.id)) || paths[0];
  const [shown, setShown] = useState(first.id);
  const picture = paths.find((item) => item.id === shown) || first;
  const allDone = paths.every((item) => done.includes(item.id));
  return (
    <>
      <div className="flex items-start gap-4 border-b border-line px-6 py-5">
        <div className="min-w-0 flex-1">
          <p className={tiny}>Studio guide</p>
          <h2 className="m-0 mt-1.5 text-display-sm font-semibold tracking-[-0.02em]">{allDone ? "All guides finished" : "What do you want to do first?"}</h2>
          <p className="m-0 mt-1 text-ui leading-relaxed text-muted">{allDone ? "Open any of them again whenever you want a refresher." : "Each guide walks through the real pages of this project in a couple of minutes."}</p>
        </div>
        <CloseButton onClick={onClose} />
      </div>
      <div className="grid min-h-0 grid-cols-[minmax(0,1fr)_minmax(0,0.92fr)] overflow-y-auto max-phone:grid-cols-1">
        <div>
          {paths.map((item) => (
            <button
              key={item.id}
              type="button"
              className="group relative flex w-full cursor-pointer items-center gap-3 border-0 border-b border-solid border-line bg-transparent py-3 pr-4 pl-6 text-left font-inherit text-fg transition-colors last:border-b-0 hover:bg-hover focus-visible:bg-hover before:absolute before:inset-y-0 before:left-0 before:w-0.5 before:bg-art before:opacity-0 hover:before:opacity-100 focus-visible:before:opacity-100"
              onPointerEnter={() => setShown(item.id)}
              onFocus={() => setShown(item.id)}
              onClick={() => onOpen(item.id)}
            >
              <span className="min-w-0 flex-1">
                <span className="flex items-center gap-2"><b className="text-body font-semibold tracking-[-0.01em]">{item.title}</b>{item.start && !done.length && <span className="whitespace-nowrap text-2xs font-semibold text-art">Start here</span>}</span>
                <span className="mt-0.5 block text-ui-sm leading-snug text-muted">{item.blurb}</span>
              </span>
              {done.includes(item.id)
                ? <Icon name="check" size={15} className="shrink-0 text-ok" />
                : <span className="shrink-0 font-mono text-2xs text-faint">{stepsOf(item.id, has).length} steps</span>}
            </button>
          ))}
        </div>
        <div className="relative border-l border-line max-phone:hidden">
          <Picture key={picture.id} name={picture.pic} label={picture.title} className="absolute inset-0 size-full animate-fade motion-reduce:animate-none" />
        </div>
      </div>
      <div className="flex items-center gap-3 border-t border-line px-6 py-3 text-ui-sm text-faint">
        <button type="button" className={cn(quiet, "pl-0")} onClick={onClose}>{allDone ? "Close" : "Skip for now"}</button>
        <span className="ml-auto flex items-center gap-1.5">Reopen from Help, or press <kbd>?</kbd></span>
      </div>
    </>
  );
}

/** The Studio guide: pick a goal, then follow a few steps that light up the real parts of Studio with the page opened behind them. */
export default function Tour({ env, section }) {
  const engine = useEngine();
  const has = { off: engine.off || [], own: !!selfHosted() }; // steps about parts this project does not have are left out
  const PATHS = pathsFor(has);
  const toast = useToast();
  const [tour, setTour] = useState(() => readTour());
  const [rect, setRect] = useState(null);
  const [cardHeight, setCardHeight] = useState(260);
  const card = useRef(null);
  const path = tour.path ? pathOf(tour.path) : null;
  const steps = tour.path ? stepsOf(tour.path, has) : [];
  const index = Math.min(tour.step, Math.max(0, steps.length - 1));
  const step = steps[index];
  const running = tour.status === "running" && !!env;
  const choosing = running && !path;

  const update = useCallback((next) => {
    setTour((current) => {
      const value = typeof next === "function" ? next(current) : next;
      writeTour(value);
      return value;
    });
  }, []);
  const open = useCallback((at = null, from = 0) => update((c) => ({ ...c, status: "running", path: at, step: from })), [update]);
  const close = useCallback(() => update((c) => ({ ...c, status: c.path && c.step > 0 ? "paused" : "skipped" })), [update]);

  // First time anyone opens Studio: offer the guides, once the page has settled.
  useEffect(() => {
    if (!env || tour.status !== "new") return undefined;
    const timer = setTimeout(() => open(null), 900);
    return () => clearTimeout(timer);
  }, [env, tour.status, open]);

  // Asked for from the Help menu or the terminal's `tour` command; `?` opens it from anywhere.
  useEffect(() => {
    const onStart = (event) => open(event.detail?.path || null, event.detail?.path ? event.detail?.step || 0 : 0);
    const onKey = (event) => { if (event.key === "?" && !typing() && !event.metaKey && !event.ctrlKey && env) open(null); };
    window.addEventListener("pawabase:tour", onStart);
    window.addEventListener("keydown", onKey);
    return () => { window.removeEventListener("pawabase:tour", onStart); window.removeEventListener("keydown", onKey); };
  }, [open, env]);

  // Open the page a step is about, so there is something real behind the spotlight.
  useEffect(() => {
    if (running && step?.section && (step.query || step.section !== section || window.location.search)) router.visit(envHref(env, step.section) + (step.query || ""), { preserveScroll: true });
  }, [running, tour.path, tour.step]); // eslint-disable-line react-hooks/exhaustive-deps

  // Follow the highlighted element: it moves when the page loads, scrolls or resizes. One that is off screen (the sidebar on a phone) is not lit.
  useEffect(() => {
    if (!running || !step?.target) { setRect(null); return undefined; }
    setRect(null);
    let scrolled = false;
    const measure = () => {
      const element = [...document.querySelectorAll(`[data-tour="${step.target}"]`)].find((one) => one.getBoundingClientRect().width > 0);
      const box = element?.getBoundingClientRect();
      if (!box || box.width === 0 || box.right <= 0 || box.left >= window.innerWidth) { setRect((c) => (c ? null : c)); return; }
      if (!scrolled) { element.scrollIntoView({ block: "nearest" }); scrolled = true; return; }
      setRect((current) => {
        const next = { left: box.left, top: box.top, right: box.right, bottom: box.bottom, width: box.width, height: box.height };
        return current && Math.abs(current.left - next.left) + Math.abs(current.top - next.top) + Math.abs(current.width - next.width) + Math.abs(current.height - next.height) < 0.5 ? current : next;
      });
    };
    measure();
    const timer = setInterval(measure, 140);
    window.addEventListener("resize", measure);
    return () => { clearInterval(timer); window.removeEventListener("resize", measure); };
  }, [running, tour.path, tour.step, section]); // eslint-disable-line react-hooks/exhaustive-deps

  useLayoutEffect(() => {
    if (card.current) setCardHeight(card.current.offsetHeight);
  }, [tour.path, tour.step, rect === null, choosing]);

  const go = useCallback((to) => update((c) => ({ ...c, step: Math.max(0, Math.min(steps.length - 1, to)) })), [update, steps.length]);
  const finishGuide = (then) => {
    const finished = [...new Set([...(tour.done || []), tour.path])];
    update((c) => ({ ...c, done: [...new Set([...(c.done || []), c.path])], ...then }));
    // the last guide to be finished earns the fireworks
    if (PATHS.every((item) => finished.includes(item.id)) && !PATHS.every((item) => (tour.done || []).includes(item.id))) celebrate("You know Studio");
  };
  const next = () => (index >= steps.length - 1 ? finishGuide({ status: "running", path: null, step: 0 }) : go(index + 1));
  const back = () => go(index - 1);

  // Steps the person can do themselves move on when they do.
  useEffect(() => {
    if (!running || !step?.advance) return undefined;
    const advance = () => setTimeout(() => go(index + 1), step.advance.on === "click" ? 420 : 650);
    if (step.advance.on === "click") {
      const element = document.querySelector(`[data-tour="${step.target}"]`);
      if (!element) return undefined;
      element.addEventListener("click", advance, { once: true, capture: true });
      return () => element.removeEventListener("click", advance, { capture: true });
    }
    const onKey = (event) => { if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === step.advance.key) advance(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [running, tour.path, tour.step]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (!running) return undefined;
    const onKey = (event) => {
      if (event.key === "Escape") close();
      else if (!typing() && path && event.key === "ArrowRight") next();
      else if (!typing() && path && event.key === "ArrowLeft") back();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [running, tour.path, tour.step]); // eslint-disable-line react-hooks/exhaustive-deps

  if (!running) return null;

  const width = choosing ? LIST_W : CARD_W;
  const spot = rect && step && step.place !== "center" ? { left: rect.left - PAD, top: rect.top - PAD, width: rect.width + PAD * 2, height: rect.height + PAD * 2 } : null;
  const position = place(spot ? { left: spot.left, top: spot.top, right: spot.left + spot.width, bottom: spot.top + spot.height, width: spot.width, height: spot.height } : null, step?.place || "center", width, cardHeight);
  const veil = spot ? [
    { left: 0, top: 0, width: "100%", height: Math.max(0, spot.top) },
    { left: 0, top: spot.top + spot.height, width: "100%", height: `calc(100% - ${spot.top + spot.height}px)` },
    { left: 0, top: spot.top, width: Math.max(0, spot.left), height: spot.height },
    { left: spot.left + spot.width, top: spot.top, width: `calc(100% - ${spot.left + spot.width}px)`, height: spot.height },
  ] : [{ left: 0, top: 0, width: "100%", height: "100%" }];
  const move = "transition-[left,top,width,height] duration-[420ms] ease-smooth motion-reduce:transition-none";
  const copy = async () => { toast((await copyToClipboard(step.try.command)) ? "Copied" : "Could not copy", "ok"); };
  const target = step?.last && step.next ? PATHS.find((item) => item.id === step.next) : null;

  return (
    <div className="fixed inset-0 z-[200] pointer-events-none" role="dialog" aria-modal="false" aria-label={choosing ? "Studio guide" : `${path.title}, step ${index + 1} of ${steps.length}: ${step.title}`}>
      {/* The veil: the page dimmed, in four pieces around the lit element. */}
      {veil.map((style, i) => (
        <div
          key={i}
          className={cn("fixed pointer-events-auto bg-veil", move)}
          style={style}
        />
      ))}
      {spot && (
        <div className={cn("fixed pointer-events-none rounded-card border border-art", move)} style={{ left: spot.left, top: spot.top, width: spot.width, height: spot.height }}>
          <span className="absolute -inset-1 rounded-card border border-art/35" />
        </div>
      )}

      <div
        ref={card}
        className="fixed pointer-events-auto flex max-h-[calc(100vh-24px)] max-w-[calc(100vw-24px)] animate-lift flex-col overflow-hidden rounded-card border border-line-strong bg-surface text-fg shadow-float transition-[left,top] duration-[420ms] ease-smooth motion-reduce:animate-none motion-reduce:transition-none"
        style={{ width, left: position.left, top: position.top }}
      >
        {choosing ? (
          <Chooser paths={PATHS} done={tour.done || []} has={has} onOpen={(id) => open(id, 0)} onClose={close} />
        ) : (
          <>
            <div className="flex items-center gap-3 border-b border-line py-2 pr-3 pl-5">
              <span className={cn(tiny, "min-w-0 flex-1 truncate")}>{path.title}</span>
              <span className="font-mono text-2xs tabular-nums text-faint">{index + 1} of {steps.length}</span>
              <CloseButton onClick={close} />
            </div>
            <div className="shrink-0 border-b border-line [@media(max-height:620px)]:hidden">
              <Picture key={`${tour.path}${index}`} name={step.pic} label={step.title} className="block h-[210px] w-full animate-fade motion-reduce:animate-none" />
            </div>
            <Progress count={steps.length} at={index} />
            <div key={`c${tour.path}${index}`} className="flex animate-enter flex-col gap-2.5 px-5 pt-4 pb-1">
              <h2 className="m-0 text-lead font-semibold tracking-[-0.02em]">{step.title}</h2>
              <p className="m-0 text-ui leading-relaxed text-muted">{step.body}</p>
              {step.hint && <p className="m-0 text-ui-sm font-semibold text-art">{step.hint}</p>}
              {step.try && (
                <div className="flex items-center gap-2 rounded-control border border-line-strong bg-sunken py-1.5 pr-1.5 pl-3">
                  <span className="shrink-0 font-mono text-xs text-faint">$</span>
                  <code className="min-w-0 flex-1 truncate text-ui-sm text-fg" title={step.try.label}>{step.try.command}</code>
                  <Button size="sm" onClick={copy}><Icon name="copy" size={14} />Copy</Button>
                </div>
              )}
            </div>
            <div className="mt-3 flex flex-wrap items-center gap-2 border-t border-line px-5 py-3">
              {step.last ? (
                <>
                  <button type="button" className={quiet} onClick={() => finishGuide({ status: "running", path: null, step: 0 })}>All guides</button>
                  <span className="min-w-2 flex-1" />
                  {step.cta && <Button size="sm" onClick={() => { finishGuide({ status: "done", path: null, step: 0 }); router.visit(envHref(env, step.cta.section)); }}>{step.cta.label}</Button>}
                  {target
                    ? <Button size="sm" variant="primary" onClick={() => finishGuide({ status: "running", path: step.next, step: 0 })}>Next: {target.title}<Icon name="chevronRight" size={14} /></Button>
                    : <Button size="sm" variant="primary" onClick={() => finishGuide({ status: "done", path: null, step: 0 })}>Finish</Button>}
                </>
              ) : (
                <>
                  <button type="button" className={quiet} onClick={() => open(null)}>All guides</button>
                  <span className="min-w-2 flex-1" />
                  {index > 0 && <Button size="sm" onClick={back}>Back</Button>}
                  <Button size="sm" variant="primary" onClick={next}>Next<Icon name="chevronRight" size={14} /></Button>
                </>
              )}
            </div>
          </>
        )}
      </div>
    </div>
  );
}
