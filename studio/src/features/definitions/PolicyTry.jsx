// Under a policy: who it lets through, in a sentence, and the policy tried against people who might ask (someone not signed in, a
// user, an admin, an organization's member, your server), each marked allowed or refused, the way the server would decide. A
// record and an input can be given for rules that read them.
import { useMemo, useState } from "react";
import { Icon } from "@/shared/components/icons";
import { JsonInput, cn } from "@/shared/components/ui";
import { PERSONAS, decide, describePolicy } from "@/features/definitions/lib/policy";

const mentions = (value, root) => JSON.stringify(value ?? null).includes(`$${root}.`) || (root === "record" && /(^|")(owner|org)("|:)/.test(JSON.stringify(value ?? null)));

export function PolicyTry({ value, policies = {}, names = [] }) {
  const [open, setOpen] = useState(false);
  const [record, setRecord] = useState({ owner_id: "usr_1", org_id: "org_1" });
  const [input, setInput] = useState({});
  const summary = useMemo(() => describePolicy(value, policies), [value, policies]);
  const readsRecord = mentions(value, "record") || ["owner", "org"].includes(String(value).split(":")[0]);
  const readsInput = mentions(value, "input");
  const results = useMemo(() => PERSONAS.map((p) => ({ ...p, ...decide(value, { auth: p.auth, credential: p.credential, record, input, request: { method: "POST", path: "/", ip: "203.0.113.7", params: {}, query: {} } }, policies) })), [value, policies, record, input]);
  const broken = results.find((r) => r.reason && !r.allowed);
  // one of the environment's own policies whose rules were not handed in: name it rather than guess
  const unread = typeof value === "string" && names.includes(value) && policies[value] === undefined;
  if (unread) {
    return (
      <div className="flex items-center gap-2 rounded-card border border-line bg-sunken px-3 py-2.5 text-xs text-fg">
        <Icon name="policies" size={14} className="shrink-0 text-warn" />Uses your saved policy “{value}”. Edit it under Policies.
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-2 rounded-card border border-line bg-sunken px-3 py-2.5">
      <div className="flex items-start gap-2">
        <Icon name="policies" size={14} className="mt-0.5 shrink-0 text-warn" />
        <p className="m-0 min-w-0 flex-1 text-xs leading-snug text-fg">{summary}</p>
        <button type="button" onClick={() => setOpen((o) => !o)} className="shrink-0 rounded-chip px-1.5 text-2xs font-semibold text-brand-fg hover:underline" aria-expanded={open}>{open ? "Hide" : "Try it"}</button>
      </div>
      {!open && (
        <div className="flex flex-wrap gap-1" aria-label="Who gets through">
          {results.filter((r) => r.id !== "server").map((r) => (
            <span key={r.id} title={`${r.label}: ${r.allowed ? "allowed" : "refused"}`} className={cn("inline-flex h-5 items-center gap-1 rounded-full px-1.5 text-3xs", r.allowed ? "bg-ok-soft text-ok" : "bg-hover text-faint line-through")}>
              <Icon name={r.allowed ? "check" : "x"} size={9} />{r.label.replace(/^(A|An|Someone) /, "").replace(/^user with the /, "")}
            </span>
          ))}
        </div>
      )}
      {open && (
        <div className="flex flex-col gap-2">
          <ul className="m-0 flex list-none flex-col gap-px p-0">
            {results.map((r) => (
              <li key={r.id} className="flex items-center gap-2 rounded-chip px-1.5 py-1 text-caption">
                <span className={cn("grid size-[18px] shrink-0 place-items-center rounded-full", r.allowed ? "bg-ok-soft text-ok" : "bg-danger-soft text-danger")}><Icon name={r.allowed ? "check" : "x"} size={10} /></span>
                <span className="min-w-0 flex-1 truncate text-fg">{r.label}</span>
                <span className={cn("shrink-0 text-2xs", r.allowed ? "text-ok" : "text-faint")}>{r.allowed ? "allowed" : "refused"}</span>
              </li>
            ))}
          </ul>
          <p className="m-0 text-2xs leading-snug text-faint">Your servers' secret keys and Studio always pass, whatever the policy says.</p>
          {broken && <p className="m-0 text-2xs text-danger">{broken.reason}</p>}
          {(readsRecord || readsInput) && (
            <div className="flex flex-col gap-1.5 border-t border-line pt-2">
              <span className="text-2xs text-faint">The signed-in user is <code className="font-mono text-muted">usr_1</code> in organization <code className="font-mono text-muted">org_1</code>. Change these to see what happens:</span>
              {readsRecord && <label className="flex flex-col gap-1 text-2xs text-muted">The record<JsonInput value={record} rows={3} onChange={(v) => setRecord(v && typeof v === "object" ? v : {})} /></label>}
              {readsInput && <label className="flex flex-col gap-1 text-2xs text-muted">The input<JsonInput value={input} rows={3} onChange={(v) => setInput(v && typeof v === "object" ? v : {})} /></label>}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
