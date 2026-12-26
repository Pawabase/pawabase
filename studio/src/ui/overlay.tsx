import clsx from "clsx";
import { X } from "lucide-react";
import { useEffect, useRef, useState, useSyncExternalStore, type FormEvent, type ReactNode } from "react";
import { Button, IconButton, type Variant } from "./button";
import { Input } from "./fields";
import { ErrorNote } from "./layout";

function Modal({ onClose, className, label, children }: { onClose: () => void; className: string; label: string; children: ReactNode }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const pressed = useRef(false);
  useEffect(() => {
    const d = dialog.current;
    if (d && !d.open) d.showModal();
    // a form starts at its first empty field, anything else at the dialog itself rather than its close button
    const first = d?.querySelector<HTMLInputElement>("[data-first], form input:not([type=checkbox])");
    (first && !first.value ? first : d)?.focus();
    return () => d?.close();
  }, []);
  return (
    <dialog
      ref={dialog} tabIndex={-1} aria-label={label} className={clsx("bg-canvas text-fg outline-none", className)}
      onCancel={(event) => { if (event.target !== dialog.current) return; event.preventDefault(); onClose(); }}
      onPointerDown={(event) => { pressed.current = event.target === dialog.current; }}
      onClick={(event) => { if (event.target === dialog.current && pressed.current) onClose(); }}
    >{children}</dialog>
  );
}
/** A form or a detail in a drawer on the right. With `onSubmit` it is a form and has its button. */
export function Sheet({ title, children, onClose, onSubmit, submit = "Save", busy, error, wide, actions, disabled }: {
  title: ReactNode; children: ReactNode; onClose: () => void; onSubmit?: () => void; submit?: string; busy?: boolean; error?: unknown; wide?: boolean; actions?: ReactNode; disabled?: boolean;
}) {
  const send = (event: FormEvent) => { event.preventDefault(); event.stopPropagation(); if (!busy && !disabled) onSubmit?.(); };
  const Body = onSubmit ? "form" : "div";
  return (
    <Modal onClose={onClose} label={typeof title === "string" ? title : "Details"} className={clsx("m-0 ml-auto h-dvh max-h-none w-full max-w-none animate-sheet border-l border-line", wide ? "sm:w-[680px]" : "sm:w-[460px]")}>
      <Body className="flex h-full flex-col" {...(onSubmit ? { onSubmit: send, noValidate: true } : {})}>
        <header className="flex h-13 shrink-0 items-center gap-2 border-b border-line pr-3 pl-5">
          <h2 className="min-w-0 flex-1 truncate text-heading">{title}</h2>{!onSubmit && actions}<IconButton icon={X} label="Close" onClick={onClose} />
        </header>
        <div className="flex min-h-0 flex-1 flex-col gap-5 overflow-y-auto p-5">{children}</div>
        {error != null && <div className="shrink-0 px-5 pb-3"><ErrorNote error={error} /></div>}
        {onSubmit && <footer className="flex shrink-0 items-center gap-2 border-t border-line px-5 py-3">{actions}<span className="flex-1" /><Button onClick={onClose}>Cancel</Button><Button type="submit" variant="primary" busy={busy} disabled={disabled}>{submit}</Button></footer>}
      </Body>
    </Modal>
  );
}
export function Dialog({ title, children, onClose, footer }: { title: string; children: ReactNode; onClose: () => void; footer?: ReactNode }) {
  return (
    <Modal onClose={onClose} label={title} className="floating m-auto w-[min(440px,calc(100vw-32px))] animate-drop">
      <div className="flex flex-col gap-4 p-5"><h2 className="text-heading">{title}</h2>{children}{footer && <div className="flex justify-end gap-2">{footer}</div>}</div>
    </Modal>
  );
}

type Asked = { title: string; text?: ReactNode; action: string; variant?: Variant; type?: string; done: (yes: boolean) => void };
type Note = { id: number; text: string; bad: boolean };
let asked: Asked | null = null;
let notes: Note[] = [];
let ids = 0;
const listeners = new Set<() => void>();
const tell = () => { for (const listener of listeners) listener(); };
const subscribe = (notify: () => void) => { listeners.add(notify); return () => listeners.delete(notify); };

/** Asks before something that cannot be taken back. `type` is a word to type first. */
export function confirm(question: Omit<Asked, "done">): Promise<boolean> {
  return new Promise((resolve) => { asked = { ...question, done: (yes) => { asked = null; tell(); resolve(yes); } }; tell(); });
}
export function toast(text: string, bad = false) {
  const note = { id: ++ids, text, bad };
  notes = [...notes.slice(-2), note];
  tell();
  setTimeout(() => { notes = notes.filter((other) => other !== note); tell(); }, bad ? 7000 : 3000);
}
export const failed = (error: unknown) => toast(error instanceof Error ? error.message : "Something went wrong.", true);

export function Overlays() {
  const question = useSyncExternalStore(subscribe, () => asked);
  const shown = useSyncExternalStore(subscribe, () => notes);
  const place = useRef<HTMLDivElement>(null);
  // shown again so a note is over a dialog opened before it
  useEffect(() => { const p = place.current; if (!p) return; if (p.matches(":popover-open")) p.hidePopover(); if (shown.length) p.showPopover(); }, [shown]);
  return (
    <>
      {question && <Question key={question.title} {...question} />}
      <div ref={place} popover="manual" role="status" className="fixed right-4 bottom-4 flex-col gap-2 bg-transparent open:flex [&]:left-auto">
        {shown.map((note) => <div key={note.id} className={clsx("floating max-w-sm animate-drop px-3.5 py-2.5 text-ui", note.bad && "text-danger")}>{note.text}</div>)}
      </div>
    </>
  );
}
function Question({ title, text, action, variant = "danger", type, done }: Asked) {
  const [typed, setTyped] = useState("");
  return (
    <Dialog title={title} onClose={() => done(false)} footer={<><Button onClick={() => done(false)}>Cancel</Button><Button variant={variant} disabled={type !== undefined && typed !== type} onClick={() => done(true)}>{action}</Button></>}>
      {text && <p className="text-ui text-muted">{text}</p>}
      {type && <label className="flex flex-col gap-1.5 text-ui text-muted"><span>Type <b className="font-semibold text-fg">{type}</b> to confirm</span><Input data-first value={typed} onChange={(event) => setTyped(event.target.value)} /></label>}
    </Dialog>
  );
}
