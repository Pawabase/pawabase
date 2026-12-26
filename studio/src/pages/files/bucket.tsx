import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { Link, useParams } from "@tanstack/react-router";
import clsx from "clsx";
import { ChevronLeft, ChevronRight, Download, File as FileIcon, Folder, FolderPlus, Settings2, Trash2, Upload } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { buckets, deleteFile, download, listFiles, publicLink, signedLink, upload, type Bucket, type FileEntry } from "@/api/files";
import { useConnection } from "@/lib/connection";
import { bytes, plural } from "@/lib/format";
import { client, useAction } from "@/lib/query";
import { useUrl } from "@/lib/url";
import { Button, buttonClass, confirm, Copyable, Dialog, Empty, ErrorNote, Facts, failed, Field, IconButton, Input, Loading, Page, SearchBox, Select, Sheet, Table, Time, toast } from "@/ui";
import { BucketSheet } from "./sheet";

const iso = (at: string | number | null) => (at === null ? null : typeof at === "number" ? new Date(at * 1000).toISOString() : at);
type Line = { key: string; name: string; file?: FileEntry };

export default function BucketPage() {
  const { bucket } = useParams({ strict: false }) as { bucket: string };
  const url = useUrl();
  const [folder, q] = [url.get("in"), url.get("q")];
  const about = useQuery(buckets).data?.find((one) => one.name === bucket);
  const list = useInfiniteQuery({ queryKey: ["files", bucket, folder + q], queryFn: ({ pageParam }) => listFiles(bucket, folder + q, pageParam), initialPageParam: "", getNextPageParam: (last) => last.cursor || undefined });
  const [open, setOpen] = useState<FileEntry | null>(null);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [sheet, setSheet] = useState(false);
  const [naming, setNaming] = useState<string | null>(null);
  const [sending, setSending] = useState<{ done: number; all: number } | null>(null);
  const [over, setOver] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const enter = (next: string) => { setPicked(new Set()); url.set({ in: next, q: null }); };
  const name = (key: string) => key.slice(folder.length);
  const lines: Line[] = [
    ...[...new Set(list.data?.pages.flatMap((page) => page.prefixes))].map((prefix) => ({ key: prefix, name: name(prefix).replace(/\/$/, "") })),
    ...(list.data?.pages.flatMap((page) => page.files) ?? []).map((file) => ({ key: file.key, name: name(file.key), file })),
  ];
  const refresh = [["files", bucket], ["buckets"], ["overview"]];
  const drop = useAction(async (keys: string[]) => { for (const key of keys) await deleteFile(bucket, key); }, { refresh, done: "Deleted", after: () => { setPicked(new Set()); setOpen(null); } });
  const ask = async (keys: string[]) => { if (await confirm({ title: `Delete ${keys.length === 1 ? name(keys[0]!) : plural(keys.length, "file")}?`, action: "Delete" })) drop.run(keys); };
  const send = async (files: File[]) => {
    if (!files.length || sending) return;
    let good = 0;
    for (const [i, file] of files.entries()) {
      setSending({ done: i, all: files.length });
      try { await upload(bucket, folder + file.name, file); good++; } catch (error) { failed(error); }
    }
    setSending(null);
    if (good) toast(`${plural(good, "file")} uploaded`);
    for (const queryKey of refresh) void client.invalidateQueries({ queryKey });
  };
  const path = folder.split("/").filter(Boolean);
  return (
    <Page
      title={<span className="flex min-w-0 items-center gap-1"><Link to="/files" aria-label="All buckets" className="-ml-1.5 grid size-7 place-items-center rounded-chip text-faint hover:bg-hover hover:text-fg"><ChevronLeft size={17} /></Link><span className="truncate">{bucket}</span></span>}
      actions={<><IconButton icon={Settings2} label="Bucket settings" disabled={!about} onClick={() => setSheet(true)} /><Button icon={FolderPlus} onClick={() => setNaming("")}>New folder</Button><Button variant="primary" icon={Upload} busy={!!sending} onClick={() => input.current?.click()}>{sending ? `${sending.done + 1} of ${sending.all}` : "Upload"}</Button></>}
    >
      <input ref={input} type="file" multiple hidden onChange={(event) => { void send([...(event.target.files ?? [])]); event.target.value = ""; }} />
      <div className="flex flex-wrap items-center gap-2">
        {picked.size > 0 ? <><span className="text-ui text-muted">{plural(picked.size, "file")} chosen</span><Button variant="danger" icon={Trash2} busy={drop.busy} onClick={() => void ask([...picked])}>Delete</Button><Button variant="ghost" onClick={() => setPicked(new Set())}>Cancel</Button></> : <SearchBox value={q} onChange={(next) => url.set({ q: next })} placeholder="Name starts with" />}
        {path.length > 0 && <nav aria-label="Folder" className="flex min-w-0 flex-wrap items-center text-ui"><button type="button" className="rounded-chip px-1.5 py-0.5 text-faint hover:text-fg" onClick={() => enter("")}>{bucket}</button>{path.map((part, i) => <span key={i} className="flex items-center"><ChevronRight size={13} className="text-faint" /><button type="button" className={clsx("rounded-chip px-1.5 py-0.5", i === path.length - 1 ? "font-medium" : "text-faint hover:text-fg")} onClick={() => enter(`${path.slice(0, i + 1).join("/")}/`)}>{part}</button></span>)}</nav>}
      </div>
      <div
        className={clsx("shrink-0 overflow-hidden rounded-card border", over ? "border-brand" : "border-line")}
        onDragOver={(event) => { if (event.dataTransfer.types.includes("Files")) { event.preventDefault(); setOver(true); } }} onDragLeave={(event) => { if (!event.currentTarget.contains(event.relatedTarget as Node)) setOver(false); }}
        onDrop={(event) => { event.preventDefault(); setOver(false); void send([...event.dataTransfer.files]); }}
      >
        {list.error ? <div className="p-4"><ErrorNote error={list.error} retry={() => void list.refetch()} /></div> : !list.data ? <Loading /> : lines.length === 0 ? (q ? <Empty title="Nothing matches"><Button small onClick={() => url.set({ q: null })}>Clear</Button></Empty> : <Empty icon={Upload} title="No files here yet" text="Drop files here, or choose them."><Button onClick={() => input.current?.click()}>Choose files</Button></Empty>) : (
          <>
            <Table rows={lines} id={(line) => line.key} onOpen={(line) => (line.file ? setOpen(line.file) : enter(line.key))} columns={[
              { head: "", className: "w-10 pr-0!", cell: (line) => line.file && <input type="checkbox" className="block" aria-label={`Choose ${line.name}`} checked={picked.has(line.key)} onChange={(event) => { const next = new Set(picked); if (event.target.checked) next.add(line.key); else next.delete(line.key); setPicked(next); }} /> },
              { head: "Name", cell: (line) => <span className="flex items-center gap-2.5 font-medium">{line.file ? <FileIcon size={15} className="shrink-0 text-faint" /> : <Folder size={15} className="shrink-0 text-faint" />}<span className="truncate">{line.name}</span></span> },
              { head: "Kind", cell: (line) => <span className="text-muted">{line.file?.content_type ?? "Folder"}</span> },
              { head: "Size", right: true, cell: (line) => (line.file ? bytes(line.file.size) : "") },
              { head: "Changed", cell: (line) => line.file && <Time at={iso(line.file.modified)} /> },
            ]} />
            {list.hasNextPage && <div className="flex justify-center border-t border-line p-2"><Button small busy={list.isFetchingNextPage} onClick={() => void list.fetchNextPage()}>Show more</Button></div>}
          </>
        )}
      </div>
      {open && <FileSheet key={open.key} bucket={bucket} about={about} file={open} onClose={() => setOpen(null)} onDelete={() => void ask([open.key])} />}
      {sheet && about && <BucketSheet bucket={about} onClose={() => setSheet(false)} />}
      {naming !== null && <Dialog title="New folder" onClose={() => setNaming(null)} footer={<><Button onClick={() => setNaming(null)}>Cancel</Button><Button variant="primary" disabled={!naming} onClick={() => { enter(`${folder}${naming}/`); setNaming(null); }}>Open folder</Button></>}><Field label="Name" hint="It is kept once a file is in it."><Input autoFocus value={naming} onChange={(event) => setNaming(event.target.value.replaceAll("/", ""))} /></Field></Dialog>}
    </Page>
  );
}
const LARGEST = 15 * 1024 * 1024;
type Shown = "image" | "video" | "audio" | "text" | null;
/** Only what a browser shows without running it: an HTML file or a PDF's scripts are never opened inside Studio. */
const kindOf = (type: string): Shown => (type.startsWith("image/") ? "image" : type.startsWith("video/") ? "video" : type.startsWith("audio/") ? "audio" : type.startsWith("text/") || /json|xml|javascript|yaml/.test(type) ? "text" : null);

function FileSheet({ bucket, about, file, onClose, onDelete }: { bucket: string; about?: Bucket; file: FileEntry; onClose: () => void; onDelete: () => void }) {
  const { url } = useConnection();
  const kind = kindOf(file.content_type);
  const body = useQuery({ queryKey: ["file", bucket, file.key, file.modified], queryFn: () => download(bucket, file.key), enabled: !!kind && file.size <= LARGEST, staleTime: Infinity, gcTime: 60_000 });
  const [seconds, setSeconds] = useState("3600");
  const link = useAction(() => signedLink(bucket, file.key, Number(seconds)));
  const full = link.data && (link.data.url.startsWith("http") ? link.data.url : url + link.data.url);
  const get = useAction(async () => { const blob = body.data ?? (await download(bucket, file.key)); const at = URL.createObjectURL(blob); Object.assign(document.createElement("a"), { href: at, download: file.key.split("/").pop() }).click(); setTimeout(() => URL.revokeObjectURL(at), 10_000); });
  return (
    <Sheet title={file.key.split("/").pop()} onClose={onClose} actions={<><IconButton icon={Download} label="Download" busy={get.busy} onClick={() => get.run()} /><IconButton icon={Trash2} label="Delete" onClick={onDelete} /></>}>
      {kind && file.size <= LARGEST && (body.error ? <ErrorNote error={body.error} /> : body.data ? <Preview kind={kind} blob={body.data} name={file.key} /> : <Loading rows={3} />)}
      <Facts items={[["Path", <code className="text-xs">{file.key}</code>], ["Size", bytes(file.size)], ["Kind", file.content_type], ["Changed", <Time at={iso(file.modified)} />]]} />
      {about?.public && <Field label="Address"><Copyable text={publicLink(url, bucket, file.key)} /></Field>}
      <Field label="Link that stops working">
        {full ? <Copyable text={full} /> : <div className="flex gap-2"><Select label="Works for" value={seconds} onChange={setSeconds} options={[{ value: "300", label: "For 5 minutes" }, { value: "3600", label: "For an hour" }, { value: "86400", label: "For a day" }, { value: "604800", label: "For a week" }]} /><button type="button" className={buttonClass()} disabled={link.busy} onClick={() => link.run()}>Make link</button></div>}
      </Field>
    </Sheet>
  );
}
function Preview({ kind, blob, name }: { kind: NonNullable<Shown>; blob: Blob; name: string }) {
  const [made, setMade] = useState<{ url?: string; text?: string }>({});
  useEffect(() => {
    let here = true;
    if (kind === "text") { void blob.slice(0, 200_000).text().then((text) => { if (here) setMade({ text }); }); return () => { here = false; }; }
    const url = URL.createObjectURL(blob);
    setMade({ url });
    return () => URL.revokeObjectURL(url);
  }, [kind, blob]);
  const box = "max-h-80 w-full rounded-control border border-line bg-chrome";
  if (made.text !== undefined) return <pre className={clsx(box, "overflow-auto p-3 text-xs whitespace-pre-wrap")}>{made.text}</pre>;
  if (!made.url) return null;
  return kind === "image" ? <img src={made.url} alt={name} className={clsx(box, "object-contain")} /> : kind === "video" ? <video src={made.url} controls className={box} /> : <audio src={made.url} controls className="w-full" />;
}
