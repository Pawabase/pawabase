import { useState } from "react";
import { Button } from "@/shared/ui";
import { router } from "@/app/core/nav";
import { CodeDiff } from "@/features/pawa/components/Diff";
import { inline } from "@/features/pawa/components/Reply";
import { Rule } from "@/features/pawa/components/Rule";
import { holdDraft, placeDraft, readPages } from "@/features/pawa/lib/state";
import { placeOf } from "@/features/pawa/lib/words";

/** Code or a rule written for what is open: seen beside what is there, then put in the editor or the form. Nothing is live until the person deploys or saves it. */
export function Draft({ event, onUsed }) {
  const [was] = useState(() => { // what the editor held when this was drawn, so the difference stays readable after it is used
    const open = readPages().function;
    return open?.name === event.name ? open.files : null;
  });
  const [used, setUsed] = useState(false);
  const forCode = event.for === "function";
  const use = () => {
    if (!placeDraft(event)) {
      holdDraft(event);
      router.visit(forCode ? `${placeOf("functions", event.name)}&tab=code` : "/policies");
      if (!forCode) return; // the form has to be opened by hand; it is filled in when it is
    }
    setUsed(true);
    onUsed?.();
  };
  return (
    <section aria-label={forCode ? "Code" : "Rule"} className="flex flex-col gap-2 rounded-lg border border-line-strong bg-canvas p-3">
      {event.note && <p className="m-0 text-ui leading-snug text-fg">{inline(event.note)}</p>}
      {forCode ? <CodeDiff code={event.files} was={was} /> : <Rule condition={event.condition} />}
      <div className="flex items-center gap-2">
        <Button size="sm" variant={used ? undefined : "primary"} onClick={use}>{used ? "Put it in again" : forCode ? "Put in the editor" : "Use this rule"}</Button>
        <span className="text-xs text-faint">{used ? (forCode ? "It's in the editor. Deploy to make it live." : "It's in the form. Save to make it live.") : forCode ? "Not live until you deploy" : "Not live until you save"}</span>
      </div>
    </section>
  );
}
