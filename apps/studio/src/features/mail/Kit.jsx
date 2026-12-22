// The brand kit: the styles new templates start from, colour palettes the
// editor offers, reusable blocks (headers, footers, signatures and any saved
// block), and the folders templates are filed in. Shared by every template in
// the environment.

import { useMemo, useState } from "react";
import { Icon } from "@/shared/components/icons";
import { Button, Card, EmptyState, SaveBar, Segmented, Select, Skeleton, Spinner, useAction } from "@/shared/components/ui";
import { envPath, put } from "@/app/core/api";
import { pickAndUpload } from "@/features/mail/api";
import { ColorField } from "@/features/mail/editor/EmailEditor";
import { DEFAULT_THEME, FONTS, renderEmail } from "@/features/mail/editor/render";

const KINDS = [["block", "Block"], ["header", "Header"], ["footer", "Footer"], ["signature", "Signature"]];
const COLORS = [["accent", "Buttons"], ["accentText", "Button text"], ["text", "Text"], ["heading", "Headings"], ["link", "Links"], ["content", "Email background"], ["background", "Page background"], ["border", "Lines"]];

const para = (text, marks) => ({ type: "paragraph", content: text ? [{ type: "text", text, ...(marks ? { marks } : {}) }] : undefined });
const muted = (text) => para(text, [{ type: "textStyle", attrs: { color: "#70757D", fontSize: "13px" } }]);

/** Ready-made headers, footers and signatures, built from the brand. */
function starterBlock(kind, brand) {
  if (kind === "header") {
    return brand.logo
      ? { type: "emailImage", attrs: { src: brand.logo, alt: brand.name || "Logo", width: "120px", align: "left", href: "", radius: 0 } }
      : para(brand.name || "Your brand", [{ type: "bold" }]);
  }
  if (kind === "footer") {
    return { type: "section", attrs: { background: "", padding: 0, radius: 0, borderColor: "", align: "" }, content: [{ type: "horizontalRule", attrs: { color: "", thickness: 1, spacing: 24 } }, muted(`Sent by ${brand.name || "your company"}${brand.address ? ` · ${brand.address}` : ""}`), muted("You are receiving this because you have an account with us.")] };
  }
  return { type: "section", attrs: { background: "", padding: 0, radius: 0, borderColor: "", align: "" }, content: [para("Thanks,"), para(`The ${brand.name || "team"} team`, [{ type: "bold" }])] };
}

function preview(content, theme) {
  return renderEmail({ doc: { type: "doc", content: [content] }, theme, subject: "", preheader: "" }).html;
}

export function Kit({ env, kit }) {
  const [draft, setDraft] = useState(null);
  const [run, busy] = useAction();
  if (!kit) return <Skeleton />;
  const current = draft || { brand: kit.brand || {}, palettes: kit.palettes || [], blocks: kit.blocks || [], folders: kit.folders || [] };
  const dirty = draft !== null;
  const change = (patch) => setDraft({ ...current, ...patch });
  const save = async (next = current, message = "Brand kit saved") => {
    if (await run(() => put(envPath(env, "/mail/kit"), next), message)) { setDraft(null); kit.reload(); }
  };

  return (
    <div className="flex flex-col gap-5">
      <SaveBar count={dirty ? 1 : 0} busy={busy} onSave={() => save()} onDiscard={() => setDraft(null)} saveLabel="Save brand kit" message="Unsaved changes to the brand kit" />
      <Brand brand={current.brand} onChange={(brand) => change({ brand })} env={env} />
      <Palettes palettes={current.palettes} onChange={(palettes) => change({ palettes })} />
      <Blocks blocks={current.blocks} brand={current.brand} onChange={(blocks) => change({ blocks })} />
      <Folders folders={current.folders} onChange={(folders) => change({ folders })} />
    </div>
  );
}

function Brand({ brand, onChange, env }) {
  const theme = { ...DEFAULT_THEME, ...brand };
  const set = (key) => (value) => onChange({ ...brand, [key]: value });
  const sample = useMemo(() => renderEmail({
    theme,
    subject: "",
    preheader: "",
    doc: { type: "doc", content: [
      brand.logo ? { type: "emailImage", attrs: { src: brand.logo, alt: "Logo", width: "120px", align: "left", href: "", radius: 0 } } : para(brand.name || "Your brand", [{ type: "bold" }]),
      { type: "heading", attrs: { level: 1 }, content: [{ type: "text", text: "A heading in your style" }] },
      { type: "paragraph", content: [{ type: "text", text: "Body text reads like this, with " }, { type: "text", text: "a link", marks: [{ type: "link", attrs: { href: "https://example.com" } }] }, { type: "text", text: " in your link colour." }] },
      { type: "button", attrs: { text: "A button", href: "https://example.com", variable: "", align: "left", background: "", color: "", radius: 8, paddingX: 24, paddingY: 13, fullWidth: false } },
      { type: "horizontalRule", attrs: { color: "", thickness: 1, spacing: 24 } },
      muted(`Sent by ${brand.name || "your company"}${brand.address ? ` · ${brand.address}` : ""}`),
    ] },
  }).html, [brand]); // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <Card icon="sparkle" title="Brand" description="New templates and the composer start from these styles. A template can still change its own.">
      <div className="grid grid-cols-2 items-start gap-4 max-layout:grid-cols-1">
        <div className="flex flex-col gap-3">
          <label className="flex min-w-0 flex-col gap-1.5 [&_[role=radiogroup]]:max-w-full [&_input[type=range]]:h-auto [&_input[type=range]]:min-h-0 [&_input[type=range]]:border-0 [&_input[type=range]]:bg-transparent [&_input[type=range]]:p-0 [&_input[type=range]]:accent-brand"><span className="text-xs font-medium-plus text-muted">Name</span><input value={brand.name || ""} onChange={(e) => set("name")(e.target.value)} placeholder="Northwind" /></label>
          <label className="flex min-w-0 flex-col gap-1.5 [&_[role=radiogroup]]:max-w-full [&_input[type=range]]:h-auto [&_input[type=range]]:min-h-0 [&_input[type=range]]:border-0 [&_input[type=range]]:bg-transparent [&_input[type=range]]:p-0 [&_input[type=range]]:accent-brand"><span className="text-xs font-medium-plus text-muted">Postal address</span><input value={brand.address || ""} onChange={(e) => set("address")(e.target.value)} placeholder="12 Marina Road, Lagos" /><span className="text-caption leading-[1.45] text-faint">Many countries require one in marketing mail. Footers use it.</span></label>
          <div className="flex min-w-0 flex-col gap-1.5 [&_[role=radiogroup]]:max-w-full [&_input[type=range]]:h-auto [&_input[type=range]]:min-h-0 [&_input[type=range]]:border-0 [&_input[type=range]]:bg-transparent [&_input[type=range]]:p-0 [&_input[type=range]]:accent-brand"><span className="text-xs font-medium-plus text-muted">Logo</span>
            <div className="flex items-center gap-2 min-w-0">
              <input value={brand.logo || ""} onChange={(e) => set("logo")(e.target.value)} placeholder="https://…/logo.png" />
              <button type="button" className="inline-grid size-7 flex-none place-items-center rounded-control border border-transparent bg-transparent text-heading leading-none text-muted transition-colors hover:border-line-strong hover:bg-hover hover:text-fg [&.danger:hover]:text-danger" title="Upload" onClick={async () => { const url = await pickAndUpload(env); if (url) set("logo")(url); }}><Icon name="upload" size={14} /></button>
            </div>
          </div>
          <label className="flex min-w-0 flex-col gap-1.5 [&_[role=radiogroup]]:max-w-full [&_input[type=range]]:h-auto [&_input[type=range]]:min-h-0 [&_input[type=range]]:border-0 [&_input[type=range]]:bg-transparent [&_input[type=range]]:p-0 [&_input[type=range]]:accent-brand"><span className="text-xs font-medium-plus text-muted">Font</span>
            <Select value={theme.font} onChange={(e) => set("font")(e.target.value)}>{FONTS.map(([n]) => <option key={n} value={n}>{n}</option>)}</Select>
          </label>
          <div className="mail-kit-colors grid grid-cols-2 gap-x-3.5 gap-y-3">
            {COLORS.map(([key, label]) => (
              <label key={key} className="flex min-w-0 flex-col gap-1.5 [&_[role=radiogroup]]:max-w-full [&_input[type=range]]:h-auto [&_input[type=range]]:min-h-0 [&_input[type=range]]:border-0 [&_input[type=range]]:bg-transparent [&_input[type=range]]:p-0 [&_input[type=range]]:accent-brand"><span className="text-xs font-medium-plus text-muted">{label}</span><ColorField value={theme[key]} onChange={set(key)} allowEmpty={false} /></label>
            ))}
          </div>
          <label className="flex min-w-0 flex-col gap-1.5 [&_[role=radiogroup]]:max-w-full [&_input[type=range]]:h-auto [&_input[type=range]]:min-h-0 [&_input[type=range]]:border-0 [&_input[type=range]]:bg-transparent [&_input[type=range]]:p-0 [&_input[type=range]]:accent-brand"><span className="text-xs font-medium-plus text-muted">Width</span>
            <Segmented value={String(theme.width)} onChange={(v) => set("width")(Number(v))} options={[["520", "Narrow"], ["600", "Standard"], ["680", "Wide"]]} />
          </label>
          <label className="flex min-w-0 flex-col gap-1.5 [&_[role=radiogroup]]:max-w-full [&_input[type=range]]:h-auto [&_input[type=range]]:min-h-0 [&_input[type=range]]:border-0 [&_input[type=range]]:bg-transparent [&_input[type=range]]:p-0 [&_input[type=range]]:accent-brand"><span className="text-xs font-medium-plus text-muted">Corners · {theme.radius}px</span>
            <input type="range" min={0} max={24} value={theme.radius} onChange={(e) => set("radius")(Number(e.target.value))} />
          </label>
        </div>
        <div className="sticky top-3 overflow-hidden rounded-control border border-line-strong bg-[#FCF8F5] [&_iframe]:block [&_iframe]:h-[440px] [&_iframe]:w-full [&_iframe]:border-0"><iframe title="Brand preview" sandbox="" srcDoc={sample} /></div>
      </div>
    </Card>
  );
}

function Palettes({ palettes, onChange }) {
  const update = (i, patch) => onChange(palettes.map((p, j) => (j === i ? { ...p, ...patch } : p)));
  return (
    <Card icon="layers" title="Palettes" description="Colours the editor offers next to every colour field." actions={<Button size="sm" onClick={() => onChange([...palettes, { name: `Palette ${palettes.length + 1}`, colors: ["#FCF8F5", "#101315"] }])}><Icon name="plus" />Add palette</Button>}>
      {palettes.length === 0 ? <p className="text-ui-sm leading-normal text-muted">No palettes yet. Your brand colours are always offered.</p> : (
        <div className="flex flex-col gap-3">
          {palettes.map((p, i) => (
            <div key={i} className="flex flex-col gap-2 rounded-control border border-line p-2.5">
              <div className="flex items-center gap-2 min-w-0">
                <input value={p.name} onChange={(e) => update(i, { name: e.target.value })} style={{ maxWidth: 260 }} />
                <span className="flex-1 min-w-0" />
                <button type="button" className="inline-grid size-7 flex-none place-items-center rounded-control border border-transparent bg-transparent text-heading leading-none text-muted transition-colors hover:border-line-strong hover:bg-hover hover:text-fg [&.danger:hover]:text-danger danger" title="Delete palette" onClick={() => onChange(palettes.filter((_, j) => j !== i))}><Icon name="trash" size={13} /></button>
              </div>
              <div className="mail-palette-colors flex flex-wrap items-center gap-1.5 [&_input[type=color]]:size-[26px] [&_input[type=color]]:min-h-0 [&_input[type=color]]:cursor-pointer [&_input[type=color]]:rounded-chip [&_input[type=color]]:border [&_input[type=color]]:border-dashed [&_input[type=color]]:border-line-hover [&_input[type=color]]:p-0">
                {(p.colors || []).map((c, k) => (
                  <button key={k} type="button" className="size-5 cursor-pointer rounded-chip border border-fg/18 p-0 transition-transform hover:scale-110 [&.none]:grid [&.none]:place-items-center [&.none]:bg-canvas [&.none]:text-ui [&.none]:leading-none [&.none]:text-muted in-[.mail-palette-colors]:relative in-[.mail-palette-colors]:size-[26px] in-[.mail-kit-colors]:[&:nth-child(n+8)]:hidden" style={{ background: c }} title={`${c} · click to remove`} onClick={() => update(i, { colors: p.colors.filter((_, x) => x !== k) })} />
                ))}
                <input type="color" title="Add a colour" value="#FCF8F5" onChange={(e) => update(i, { colors: [...(p.colors || []), e.target.value] })} />
              </div>
            </div>
          ))}
        </div>
      )}
    </Card>
  );
}

function Blocks({ blocks, brand, onChange }) {
  const theme = { ...DEFAULT_THEME, ...brand };
  const update = (i, patch) => onChange(blocks.map((b, j) => (j === i ? { ...b, ...patch } : b)));
  const add = (kind) => onChange([...blocks, { id: Date.now().toString(36), name: KINDS.find(([k]) => k === kind)[1], kind, content: starterBlock(kind, brand) }]);
  return (
    <Card icon="flowBlock" title="Reusable blocks" description="Headers, footers, signatures and any block saved from the editor. Insert them from the Insert menu or by typing / in a template." actions={<div className="flex items-center gap-2 min-w-0"><Button size="sm" onClick={() => add("header")}><Icon name="plus" />Header</Button><Button size="sm" onClick={() => add("footer")}><Icon name="plus" />Footer</Button><Button size="sm" onClick={() => add("signature")}><Icon name="plus" />Signature</Button></div>}>
      {blocks.length === 0 ? (
        <EmptyState art="dashboards" icon="flowBlock" title="No reusable blocks yet">Add a header, footer or signature built from your brand, or select any block in the editor and choose “Save as a reusable block”.</EmptyState>
      ) : (
        <div className="mail-blocks grid grid-cols-[repeat(auto-fill,minmax(240px,1fr))] gap-3 [&_[aria-haspopup]]:h-7 [&_[aria-haspopup]]:text-xs">
          {blocks.map((b, i) => (
            <article key={b.id} className="flex min-w-0 animate-enter flex-col overflow-hidden rounded-card border border-line-strong bg-surface transition-colors hover:border-line-hover">
              <div className="relative overflow-hidden bg-[#FCF8F5] [&_iframe]:pointer-events-none [&_iframe]:absolute [&_iframe]:top-0 [&_iframe]:left-0 [&_iframe]:h-[250%] [&_iframe]:w-[250%] [&_iframe]:origin-top-left [&_iframe]:scale-[0.4] [&_iframe]:border-0 [&_iframe]:bg-[#FCF8F5]" style={{ height: 150 }}><iframe title={b.name} sandbox="" srcDoc={preview(b.content, theme)} tabIndex={-1} scrolling="no" /></div>
              <div className="flex min-w-0 flex-col gap-1.5 px-3 pt-2.5 pb-3 in-[.mail-blocks]:gap-2">
                <div className="flex items-center gap-2 min-w-0">
                  <input value={b.name} onChange={(e) => update(i, { name: e.target.value })} aria-label="Block name" />
                  <button type="button" className="inline-grid size-7 flex-none place-items-center rounded-control border border-transparent bg-transparent text-heading leading-none text-muted transition-colors hover:border-line-strong hover:bg-hover hover:text-fg [&.danger:hover]:text-danger danger" title="Delete block" onClick={() => onChange(blocks.filter((_, j) => j !== i))}><Icon name="trash" size={13} /></button>
                </div>
                <Select value={b.kind || "block"} onChange={(e) => update(i, { kind: e.target.value })} aria-label="Kind">{KINDS.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</Select>
              </div>
            </article>
          ))}
        </div>
      )}
    </Card>
  );
}

function Folders({ folders, onChange }) {
  const [name, setName] = useState("");
  const add = () => { const n = name.trim(); if (n && !folders.includes(n)) onChange([...folders, n]); setName(""); };
  return (
    <Card icon="buckets" title="Folders" description="Group templates in the library. Removing a folder here leaves its templates where they are.">
      <div className="flex flex-wrap items-center gap-1.5 [&_input]:min-w-[100px] [&_input]:flex-1">
        {folders.map((f) => <span key={f} className="inline-flex h-6 items-center gap-1 rounded-full border border-line-strong bg-surface px-2 text-xs whitespace-nowrap text-fg [&.small]:h-5 [&.small]:px-[7px] [&.small]:text-2xs [&.small]:text-muted [&.invalid]:border-danger [&.invalid]:text-danger [&_button]:pl-0.5 [&_button]:text-base [&_button]:leading-none [&_button]:text-faint [&_button:hover]:text-fg">{f}<button type="button" onClick={() => onChange(folders.filter((x) => x !== f))} aria-label={`Remove ${f}`}>×</button></span>)}
        <input value={name} placeholder="New folder, then Enter" onChange={(e) => setName(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); add(); } }} style={{ maxWidth: 260 }} />
      </div>
    </Card>
  );
}
