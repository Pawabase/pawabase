import { useNavigate } from "@tanstack/react-router";
import { Trash2 } from "lucide-react";
import { useState } from "react";
import { changeBucket, createBucket, deleteBucket, FILE_ACTIONS, type Bucket, type FileAction } from "@/api/files";
import { unfinished } from "@/policy/ConditionEditor";
import { WhoPicker } from "@/policy/WhoPicker";
import { useAction } from "@/lib/query";
import { confirm, Field, IconButton, Input, Sheet, Switch, Tags } from "@/ui";

const WORDS: Record<FileAction, string> = { read: "Open a file", list: "See the list", write: "Add and replace", delete: "Delete" };
const MB = 1024 * 1024;
export function BucketSheet({ bucket, onClose }: { bucket?: Bucket; onClose: () => void }) {
  const go = useNavigate();
  const [form, setForm] = useState<Bucket>(bucket ?? { name: "", public: false, policies: { read: "owner", list: "owner", write: "authenticated", delete: "owner" }, max_size: 10 * MB, types: [] });
  const set = (change: Partial<Bucket>) => setForm({ ...form, ...change });
  const save = useAction(async () => {
    const { name, public: open, policies, max_size, types } = form;
    await (bucket ? changeBucket(bucket.name, { public: open, policies, max_size, types }) : createBucket({ name, public: open, policies, max_size, types }));
  }, { form: true, refresh: [["buckets"], ["policies"]], done: "Saved", after: () => (bucket ? onClose() : void go({ to: "/files/$bucket", params: { bucket: form.name } })) });
  const drop = useAction(() => deleteBucket(bucket!.name), { refresh: [["buckets"]], done: "Bucket deleted", after: () => void go({ to: "/files" }) });
  const missing = Object.values(form.policies).map((rule) => (rule === false || rule === undefined ? null : unfinished(rule))).find(Boolean);
  return (
    <Sheet title={bucket ? bucket.name : "New bucket"} submit={bucket ? "Save" : "Create bucket"} onClose={onClose} onSubmit={() => save.run()} busy={save.busy} error={save.error} disabled={form.name.length < 2 || !!missing} actions={bucket && <IconButton icon={Trash2} label="Delete bucket" busy={drop.busy} onClick={async () => { if (await confirm({ title: `Delete ${bucket.name}?`, text: "The bucket and every file in it are gone for good.", action: "Delete bucket", type: bucket.name })) drop.run(); }} />}>
      {!bucket && <Field label="Name"><Input autoFocus placeholder="avatars" value={form.name} onChange={(event) => set({ name: event.target.value.toLowerCase().replace(/[^a-z0-9-]+/g, "-") })} /></Field>}
      <Switch label="Public" hint="Anyone with a file's address can open it." checked={form.public} onChange={(open) => set({ public: open })} />
      <section className="flex flex-col gap-3"><h3 className="text-ui font-medium">Who can</h3>
        {FILE_ACTIONS.filter((action) => !(form.public && action === "read")).map((action) => <div key={action} className="grid items-start gap-x-4 gap-y-1.5 sm:grid-cols-[120px_minmax(0,1fr)]"><span className="text-ui text-muted sm:pt-1.5">{WORDS[action]}</span><WhoPicker label={WORDS[action]} value={form.policies[action]} onChange={(rule) => set({ policies: { ...form.policies, [action]: rule } })} /></div>)}
        {missing && <p className="text-xs text-faint">{missing}</p>}
      </section>
      <Field label="Largest file (MB)" optional><Input inputMode="decimal" placeholder="Any" value={form.max_size ? String(+(form.max_size / MB).toFixed(2)) : ""} onChange={(event) => { const n = Number(event.target.value.replace(/[^\d.]/g, "")); set({ max_size: n > 0 ? Math.round(n * MB) : null }); }} /></Field>
      <Field label="Kinds of files" optional><Tags value={form.types} onChange={(types) => set({ types })} suggest={["image/*", "video/*", "audio/*", "application/pdf", "text/*"]} placeholder="Any. For example image/*" /></Field>
    </Sheet>
  );
}
