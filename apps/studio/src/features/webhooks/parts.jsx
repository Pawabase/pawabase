import { Icon } from "@/shared/components/icons";
import { Button, CopyText, Input, PageHead, when } from "@/shared/components/ui";

export const asName = (text) => text.toLowerCase().replace(/[^a-z0-9-]+/g, "-").replace(/^-/, "").slice(0, 63);

/** What a count of the last day says: quiet when there is nothing to see. */
export const Count = ({ n, bad }) => <span className={n ? (bad ? "text-danger" : "") : "text-faint"}>{n.toLocaleString()}</span>;

/** The top of one webhook: the way back, its name, its address, and what can be done with it. */
export function Head({ name, url, onBack, children }) {
  return <>
    <div><Button size="sm" variant="ghost" className="mb-1 -ml-2" onClick={onBack}><Icon name="chevronLeft" size={13} />Webhooks</Button></div>
    <PageHead title={name} actions={children} />
    <CopyText text={url} label="address" className="mb-3 max-w-full text-ui-sm text-muted" />
  </>;
}

/** Names with a value each. `value` is a list of pairs. */
export function Pairs({ value, onChange, name = "Name", of = "Value" }) {
  const set = (i, part, text) => onChange(value.map((pair, n) => (n === i ? pair.map((old, p) => (p === part ? text : old)) : pair)));
  return (
    <div className="flex flex-col gap-2">
      {value.map(([key, text], i) => (
        <div key={i} className="flex gap-2">
          <Input aria-label={name} className="font-mono" value={key} placeholder={name} onChange={(e) => set(i, 0, e.target.value)} />
          <Input aria-label={of} className="font-mono" value={text} placeholder={of} onChange={(e) => set(i, 1, e.target.value)} />
          <Button aria-label="Remove" variant="ghost" onClick={() => onChange(value.filter((_, n) => n !== i))}><Icon name="x" size={13} /></Button>
        </div>
      ))}
      <div><Button size="sm" onClick={() => onChange([...value, ["", ""]])}>Add a header</Button></div>
    </div>
  );
}

export { when };
