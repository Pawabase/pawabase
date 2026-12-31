// The create / edit panel for every definition kind: the form, any extra tabs
// a kind adds (records, schema, history), and kind-specific actions.
import { useState } from "react";
import { SECTION_TONES } from "@/app/shell/Layout";
import { Icon } from "@/shared/components/icons";
import { Alert, Button, Sheet, useAction } from "@/shared/components/ui";
import { KINDS } from "@/app/core/kinds";
import { FORMS, problem } from "@/features/definitions/forms";
import { usePawaPage } from "@/features/pawa/lib/state";
import { useRefs } from "@/features/definitions/refs";

export function singular(kind) {
  const title = KINDS[kind].title;
  if (title.endsWith("ies")) return `${title.slice(0, -3)}y`;
  return title.endsWith("s") ? title.slice(0, -1) : title;
}

export function DefinitionSheet({ kind, env, editing, onClose, onSave, onDelete, actions, extraTabs = {}, subtitle, initialTab = "form" }) {
  const meta = KINDS[kind];
  const Form = FORMS[kind];
  const refs = useRefs(env);
  const [body, setBody] = useState(editing.body);
  const [tab, setTab] = useState(extraTabs[initialTab] ? initialTab : "form");
  const [formKey, setFormKey] = useState(0);
  const [run, busy] = useAction();
  const patch = (changes) => setBody((b) => ({ ...b, ...changes }));
  const issue = problem(kind, body);

  // Pawa sees a policy as the form holds it, and can put a rule in it.
  usePawaPage(kind !== "policies" ? null : {
    label: body.name ? `the policy ${body.name}` : "a new policy",
    asks: editing.isNew ? ["Only the person who made a row", "Only admins and editors", "Members of the same organization"] : ["Who gets in with this?", "Is there a hole in it?", "Where is it used?"],
    read: () => ({ policy: { is_new: Boolean(editing.isNew), name: body.name || "", description: body.description || "", condition: body.condition ?? null } }),
    takes: (made) => made.for === "policy" && (editing.isNew || !made.name || made.name === editing.key),
    use: ({ name, description, condition }) => {
      setBody((b) => ({ ...b, condition, ...(!b.name && name && { name }), ...(!b.description && description && { description }) }));
      setFormKey((k) => k + 1);
      setTab("form");
    },
  });

  const tabs = [
    { value: "form", label: "Configure" },
    ...Object.entries(extraTabs).map(([value, t]) => ({ value, label: t.label })),
  ];
  const save = async () => {
    const result = await run(() => onSave(body), "Saved");
    if (result) onClose(result);
  };
  const remove = async () => {
    if (!confirm(`Delete ${editing.key}? This cannot be undone.`)) return;
    if (await run(() => onDelete(), "Deleted")) onClose(null);
  };

  return (
    <Sheet
      title={editing.isNew ? `New ${singular(kind).toLowerCase()}` : String(editing.key)}
      subtitle={subtitle || meta.description}
      icon={kind}
      tone={SECTION_TONES[kind]}
      tabs={tabs.length > 1 ? tabs : undefined}
      tab={tab}
      onTab={setTab}
      tabsPlacement={kind === "resources" ? "top" : "side"}
      onClose={() => onClose(undefined)}
      footer={
        <>
          {!editing.isNew && onDelete && <Button variant="danger" onClick={remove} disabled={busy}><Icon name="trash" />Delete</Button>}
          {actions && actions(body, run)}
          <span className="flex-1 min-w-0" />
          {issue && tab === "form" && <span className="min-w-0 overflow-hidden text-ellipsis whitespace-nowrap text-xs font-book text-muted leading-[1.45]">{issue}</span>}
        </>
      }
      changes={1} saveMessage={editing.isNew ? `New ${singular(kind).toLowerCase()}` : "Editing"} saveLabel={editing.isNew ? `Create ${singular(kind).toLowerCase()}` : "Save changes"} busy={busy} canSave={!issue} onSave={save} onDiscard={() => onClose(undefined)}
    >
      {tab === "form" && (
        <>
          {editing.isNew && meta.template && (
            <Alert tone="info" className="min-w-0" style={{ justifyContent: "space-between" }}>
              <span>New here? Start from a worked example and adjust it.</span>
              <Button size="sm" variant="soft" onClick={() => { setBody(meta.template); setFormKey((k) => k + 1); }}><Icon name="sparkle" />Use example</Button>
            </Alert>
          )}
          <Form key={formKey} body={body} patch={patch} refs={refs} isNew={editing.isNew} env={env} />
        </>
      )}
      {extraTabs[tab] && extraTabs[tab].render()}
    </Sheet>
  );
}
