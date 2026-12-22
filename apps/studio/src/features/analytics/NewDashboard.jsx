import { useState } from "react";
import { Icon } from "@/shared/components/icons";
import { Button, cn, Field, Input, Sheet } from "@/shared/components/ui";
import { blank } from "@/features/analytics/Panes";

const make = (type, patch) => ({ ...blank(type), ...patch });

/** What a new dashboard can start with. Each is a list of panes; the dashboard is yours to change afterwards. */
export const TEMPLATES = [
  { id: "blank", label: "Blank", about: "Nothing yet. Add the panes you want.", icon: "plus", panes: () => [] },
  {
    id: "overview", label: "Overview", about: "Requests, failures and response time, with CPU and memory below.", icon: "overview",
    panes: () => [
      make("stat", { metric: "requests" }), make("stat", { metric: "failure_rate" }), make("stat", { metric: "p95" }),
      make("chart", { metric: "requests", display: "bars", width: "half" }), make("chart", { metric: "memory", split: true, width: "half", display: "line" }),
      make("table", { table: "slow", width: "full" }),
    ],
  },
  {
    id: "traffic", label: "Traffic", about: "Who is calling, what they call, and what fails.", icon: "usage",
    panes: () => [
      make("stat", { metric: "requests" }), make("stat", { metric: "failed" }), make("stat", { metric: "egress" }),
      make("chart", { metric: "requests", display: "bars", width: "full" }),
      make("table", { table: "route", width: "half" }), make("table", { table: "status", width: "half" }),
    ],
  },
  {
    id: "health", label: "Health", about: "Whether each service is running, and what it is using.", icon: "bolt",
    panes: () => [
      make("status", { width: "half" }), make("capacity", { width: "half" }),
      make("chart", { metric: "cpu", split: true, display: "line", width: "half" }), make("chart", { metric: "memory", split: true, display: "line", width: "half" }),
    ],
  },
];

/** The question that opens when "New dashboard" is chosen: a name, and what to start with. */
export default function NewDashboard({ count, onCreate, onClose }) {
  const [name, setName] = useState(`Dashboard ${count + 1}`);
  const [template, setTemplate] = useState("overview");
  const clean = name.trim();
  const create = (e) => { e?.preventDefault(); if (clean) onCreate(clean, TEMPLATES.find((t) => t.id === template).panes()); };
  return (
    <Sheet
      size="small" icon="dashboards" title="New dashboard" subtitle="Name it, then choose what it starts with." onClose={onClose}
      footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" disabled={!clean} onClick={create}>Create dashboard</Button></>}
    >
      <form className="flex flex-col gap-5" onSubmit={create}>
        <Field label="Name"><Input autoFocus value={name} onChange={(e) => setName(e.target.value)} onFocus={(e) => e.target.select()} placeholder="Dashboard name" maxLength={60} /></Field>
        <div>
          <span className="mb-2 block text-ui-sm font-medium text-muted">Start with</span>
          <div role="radiogroup" aria-label="Start with" className="grid grid-cols-2 gap-2.5 max-phone:grid-cols-1">
            {TEMPLATES.map((t) => {
              const on = t.id === template;
              return (
                <button key={t.id} type="button" role="radio" aria-checked={on} onClick={() => setTemplate(t.id)}
                  className={cn("flex items-start gap-3 rounded-card border bg-surface p-3 text-left transition-colors hover:bg-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand/40", on ? "border-brand bg-brand-soft" : "border-line")}>
                  <span className={cn("grid size-8 shrink-0 place-items-center rounded-control bg-sunken", on ? "text-brand-fg" : "text-muted")}><Icon name={t.icon} size={16} /></span>
                  <span className="min-w-0"><span className="block text-ui font-medium-plus text-fg">{t.label}</span><span className="mt-0.5 block text-ui-sm text-muted">{t.about}</span></span>
                </button>
              );
            })}
          </div>
        </div>
        <button type="submit" className="hidden" aria-hidden="true" tabIndex={-1} />
      </form>
    </Sheet>
  );
}
