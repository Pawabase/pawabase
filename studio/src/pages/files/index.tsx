import { useQuery } from "@tanstack/react-query";
import { useNavigate } from "@tanstack/react-router";
import { Folder, Plus } from "lucide-react";
import { useState } from "react";
import { buckets } from "@/api/files";
import { bytes, count } from "@/lib/format";
import { useUrl } from "@/lib/url";
import { Button, Empty, Filter, List, Page, paged, SearchBox, Toolbar } from "@/ui";
import { BucketSheet } from "./sheet";

export default function Files() {
  const url = useUrl();
  const go = useNavigate();
  const query = useQuery(buckets);
  const [adding, setAdding] = useState(false);
  const [q, open] = [url.get("q").toLowerCase(), url.get("open")];
  return (
    <Page title="Files" actions={<Button variant="primary" icon={Plus} onClick={() => setAdding(true)}>New bucket</Button>}>
      <Toolbar>
        <SearchBox value={url.get("q")} onChange={(next) => url.set({ q: next })} placeholder="Search buckets" />
        <Filter any="Public or private" value={open} onChange={(next) => url.set({ open: next })} options={[{ value: "yes", label: "Public" }, { value: "no", label: "Private" }]} />
      </Toolbar>
      <List query={paged(query, url.page, (bucket) => bucket.name.includes(q) && (!open || (open === "yes") === bucket.public))} filters={["q", "open"]} id={(bucket) => bucket.name} onOpen={(bucket) => void go({ to: "/files/$bucket", params: { bucket: bucket.name } })} empty={<Empty icon={Folder} title="No buckets yet" text="A bucket holds files and says who may use them."><Button variant="primary" onClick={() => setAdding(true)}>New bucket</Button></Empty>} columns={[
        { head: "Name", cell: (bucket) => <span className="font-medium">{bucket.name}</span> },
        { head: "Open to", cell: (bucket) => <span className="text-muted">{bucket.public ? "Anyone with the address" : "Who its rules allow"}</span> },
        { head: "Files", right: true, cell: (bucket) => count(bucket.objects) },
        { head: "Size", right: true, cell: (bucket) => bytes(bucket.bytes) },
        { head: "Largest file", right: true, cell: (bucket) => (bucket.max_size ? bytes(bucket.max_size) : "Any") },
      ]} />
      {adding && <BucketSheet onClose={() => setAdding(false)} />}
    </Page>
  );
}
