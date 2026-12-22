// Empty-state pictures, in the website bento's language: one card, lighter than the page and lit along its top edge, holding one
// matte object lit from above (a tile in its groove, cells pressed in as wells, a ring, a hub on its wires, a picture, an envelope on
// its tray), with thin lines running off the card's edges. Grey, with orange only for what is happening. Every colour is a theme
// token (--art-*), so a scene holds in light and dark. `artFor(section)` picks the scene for the page you are on (ArtContext);
// `compact` draws a shorter card, for an empty list inside a card.

import { createContext, useContext } from "react";

export const ArtContext = createContext(null);

// ── icons (24-unit line drawings, scaled) ─────────────────────────────

const ICONS = {
  image: <><rect x="3" y="3" width="18" height="18" rx="3" /><circle cx="9" cy="9" r="2" /><path d="m21 15-4-4L6 21" /></>,
  wand: <path d="M15 4V2M15 16v-2M8 9h2M20 9h2M17.8 11.8 19 13M17.8 6.2 19 5M3 21l9-9M12.2 6.2 11 5" />,
  upload: <><path d="M12 13v8M8 17l4-4 4 4" /><path d="M4 14.9A7 7 0 1 1 15.7 8h1.8a4.5 4.5 0 0 1 2.5 8.2" /></>,
  db: <><ellipse cx="12" cy="5" rx="8" ry="3" /><path d="M4 5v14c0 1.7 3.6 3 8 3s8-1.3 8-3V5" /><path d="M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3" /></>,
  user: <><circle cx="12" cy="8" r="4" /><path d="M4 21a8 8 0 0 1 16 0" /></>,
  shield: <><path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z" /><path d="m9 12 2 2 4-4" /></>,
  check: <path d="M20 6 9 17l-5-5" />,
  x: <path d="M18 6 6 18M6 6l12 12" />,
  bolt: <path d="M13 2 3 14h9l-1 8 10-12h-9z" />,
  mail: <><rect x="2" y="4" width="20" height="16" rx="2" /><path d="m22 7-10 6L2 7" /></>,
  send: <><path d="m22 2-7 20-4-9-9-4z" /><path d="M22 2 11 13" /></>,
  key: <><circle cx="7.5" cy="15.5" r="5.5" /><path d="m21 2-9.6 9.6M15.5 7.5l3 3L22 7l-3-3" /></>,
  lock: <><rect x="3" y="11" width="18" height="11" rx="2" /><path d="M7 11V7a5 5 0 0 1 10 0v4" /></>,
  clock: <><circle cx="12" cy="12" r="10" /><path d="M12 6v6l4 2" /></>,
  radio: <><circle cx="12" cy="12" r="2" /><path d="M16.2 7.8a6 6 0 0 1 0 8.4M7.8 16.2a6 6 0 0 1 0-8.4M19.1 4.9a10 10 0 0 1 0 14.2M4.9 19.1a10 10 0 0 1 0-14.2" /></>,
  sparkles: <><path d="M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9z" /><path d="M19 15l.8 2.2L22 18l-2.2.8L19 21l-.8-2.2L16 18l2.2-.8z" /></>,
  search: <><circle cx="11" cy="11" r="7" /><path d="m21 21-4.3-4.3" /></>,
  file: <><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" /><path d="M14 2v6h6M8 13h8M8 17h6" /></>,
  chart: <path d="M3 3v18h18M7 15l4-4 3 3 5-6" />,
  refresh: <><path d="M3 12a9 9 0 1 0 3-6.7L3 8" /><path d="M3 3v5h5" /></>,
  building: <><rect x="4" y="2" width="16" height="20" rx="2" /><path d="M9 22v-4h6v4M8 6h.01M12 6h.01M16 6h.01M8 10h.01M12 10h.01M16 10h.01M8 14h.01M12 14h.01M16 14h.01" /></>,
  code: <path d="m16 18 6-6-6-6M8 6l-6 6 6 6" />,
  bell: <><path d="M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9" /><path d="M10.3 21a1.9 1.9 0 0 0 3.4 0" /></>,
  plus: <path d="M12 5v14M5 12h14" />,
  copy: <><rect x="8" y="8" width="13" height="13" rx="2" /><path d="M16 8V5a2 2 0 0 0-2-2H5a2 2 0 0 0-2 2v9a2 2 0 0 0 2 2h3" /></>,
  arrow: <path d="M5 12h14M13 6l6 6-6 6" />,
  play: <path d="m7 4 13 8-13 8z" />,
  layers: <><path d="m12 2 10 5-10 5L2 7z" /><path d="m2 12 10 5 10-5M2 17l10 5 10-5" /></>,
  folder: <><path d="M4 20h16a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.7-.9l-.8-1.2A2 2 0 0 0 7.9 3H4a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2z" /><path d="M12 10v6M9 13h6" /></>,
  users: <><circle cx="9" cy="7" r="4" /><path d="M2 21a7 7 0 0 1 14 0M16 3.1a4 4 0 0 1 0 7.8M22 21a7 7 0 0 0-4-6.3" /></>,
  enter: <path d="M15 3h4a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2h-4M10 17l5-5-5-5M15 12H3" />,
  link: <><path d="M10 13a5 5 0 0 0 7.5.5l3-3a5 5 0 0 0-7-7l-1.7 1.7" /><path d="M14 11a5 5 0 0 0-7.5-.5l-3 3a5 5 0 0 0 7 7l1.7-1.7" /></>,
  flow: <><rect x="3" y="3" width="8" height="8" rx="2" /><path d="M7 11v4a2 2 0 0 0 2 2h4" /><rect x="13" y="13" width="8" height="8" rx="2" /></>,
  template: <><rect x="3" y="3" width="18" height="18" rx="2" /><path d="M3 9h18M9 21V9" /></>,
  book: <path d="M4 19.5v-15A2.5 2.5 0 0 1 6.5 2H20v20H6.5a2.5 2.5 0 0 1 0-5H20" />,
  pulse: <path d="M3 12h4l3 8 4-16 3 8h4" />,
  external: <path d="M7 17 17 7M7 7h10v10" />,
};

/** One of the scenes' line icons, drawn in the current text colour: for the guide steps and links around a scene. */
export function ArtIcon({ name, size = 18, className }) {
  return (
    <svg viewBox="0 0 24 24" width={size} height={size} className={className} fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      {ICONS[name]}
    </svg>
  );
}

// ── the miniatures ─────────────────────────────────────────────────────────────────────────────────────────────────
// Each scene is the page it stands for, in miniature, the way Clerk draws its empty states: a small window of the product made of
// matte parts (a title bar with its three lights, rows, chips, wells), with one piece floating in front of it (a toast, a popover,
// a card) for depth, and the whole fading out towards the bottom. No real data: shapes, a word or two, and orange where it happens.

const face = "border border-[var(--art-edge)] bg-[image:var(--art-face)] shadow-[var(--art-lift)]";
const well = "bg-[var(--art-well)] shadow-[var(--art-well-shade)]";
const bar = "block h-[7px] rounded-full bg-[var(--art-bar)]";
const strong = "block h-[7px] rounded-full bg-[var(--art-bar-strong)]";
const mono = "font-mono text-3xs leading-none";

/** A window of the product: a title bar with its three lights and a title, then its body. */
function Window({ title, icon, className = "", children }) {
  return (
    <div className={`absolute overflow-hidden rounded-lg ${face} ${className}`}>
      <div className="flex h-8 items-center gap-2 border-b border-[var(--art-line)] px-3">
        <span className="flex gap-1">{[0, 1, 2].map((i) => <i key={i} className="size-[7px] rounded-full bg-[var(--art-bar-strong)]" />)}</span>
        <span className="ml-1.5 inline-flex items-center gap-1.5 text-2xs font-medium text-[var(--art-text)]">{icon && <ArtIcon name={icon} size={12} />}{title}</span>
      </div>
      <div className="p-3">{children}</div>
    </div>
  );
}

/** A piece floating in front of the window. */
function Float({ className = "", children }) {
  return <div className={`absolute z-2 rounded-lg ${face} shadow-[var(--art-lift),0_24px_40px_-18px_rgb(0_0_0/0.7)] ${className}`}>{children}</div>;
}

const Avatar = ({ label, brand }) => (
  <span className={`grid size-6 shrink-0 place-items-center rounded-full text-3xs font-semibold ${brand ? "bg-[var(--art-brand)] text-[var(--art-on-brand)]" : `${face} text-[var(--art-text)]`}`}>{label}</span>
);
const Pill = ({ children, brand }) => (
  <span className={`rounded-full px-2 py-[3px] ${mono} ${brand ? "bg-[var(--art-brand-soft)] text-[var(--art-brand)]" : "bg-[var(--art-zone)] text-[var(--art-faint)] shadow-[inset_0_0_0_1px_var(--art-line)]"}`}>{children}</span>
);
const Button = ({ children, brand = true }) => (
  <span className={`inline-flex h-6 items-center gap-1 rounded-control px-2.5 text-2xs font-semibold ${brand ? "bg-[var(--art-brand)] text-[var(--art-on-brand)]" : `${face} text-[var(--art-text)]`}`}>{children}</span>
);
const Row = ({ children, lit }) => (
  <div className={`flex h-9 items-center gap-2.5 rounded-control px-2 ${lit ? "bg-[var(--art-zone)] shadow-[inset_0_0_0_1px_var(--art-brand-line)]" : ""}`}>{children}</div>
);
const Bars = ({ w = [64, 40] }) => <span className="grid flex-1 gap-1.5">{w.map((x, i) => <i key={i} className={i ? bar : strong} style={{ width: `${x}%` }} />)}</span>;

const A = "left-1/2 top-[18%] w-[min(420px,82%)] -translate-x-1/2";

const KINDS = {
  users: () => (
    <>
      <Window title="People" icon="users" className={A}>
        {[["AL", 70], ["GH", 54], ["AT", 62], ["KJ", 48]].map(([who, w], i) => <Row key={who} lit={i === 1}><Avatar label={who} /><Bars w={[w, w - 18]} /><Pill brand={i === 1}>{i === 1 ? "new" : "active"}</Pill></Row>)}
      </Window>
      <Float className="right-[6%] top-[12%] flex items-center gap-2 p-2.5"><span className="flex -space-x-2"><Avatar label="A" brand /><Avatar label="G" /><Avatar label="+" /></span><Button>Invite</Button></Float>
    </>
  ),
  orgs: () => (
    <>
      <Window title="Organizations" icon="building" className={A}>
        {["Acme", "Globex", "Initech"].map((n, i) => <Row key={n} lit={i === 0}><span className={`grid size-6 place-items-center rounded-control text-3xs font-bold ${i === 0 ? "bg-[var(--art-brand)] text-[var(--art-on-brand)]" : face}`}>{n[0]}</span><span className="text-2xs font-medium text-[var(--art-text)]">{n}</span><span className="ml-auto flex -space-x-2"><Avatar label="A" /><Avatar label="B" /></span></Row>)}
      </Window>
      <Float className="left-[5%] bottom-[14%] w-[150px] p-2"><span className={`${mono} text-[var(--art-faint)]`}>SWITCH TO</span>{["Acme", "Globex"].map((n, i) => <span key={n} className={`mt-1.5 flex items-center gap-2 rounded-control px-1.5 py-1 text-2xs ${i === 0 ? "bg-[var(--art-zone)] text-[var(--art-text)]" : "text-[var(--art-faint)]"}`}><i className={`size-1.5 rounded-full ${i === 0 ? "bg-[var(--art-brand)]" : "bg-[var(--art-bar-strong)]"}`} />{n}</span>)}</Float>
    </>
  ),
  tables: () => (
    <>
      <Window title="orders" icon="db" className={A}>
        <div className="grid grid-cols-[0.8fr_1.2fr_0.8fr_0.7fr] gap-x-3 border-b border-[var(--art-line)] pb-2">{["id", "customer", "total", "status"].map((c) => <span key={c} className={`${mono} text-[var(--art-text)]`}>{c}</span>)}</div>
        {[0, 1, 2, 3].map((r) => <div key={r} className={`grid grid-cols-[0.8fr_1.2fr_0.8fr_0.7fr] items-center gap-x-3 border-b border-[var(--art-line)] py-2.5 ${r === 0 ? "bg-[var(--art-zone)]" : ""}`}><i className={bar} style={{ width: "70%" }} /><i className={strong} style={{ width: `${55 + r * 10}%` }} /><i className={bar} style={{ width: "60%" }} /><Pill brand={r === 0}>{r === 0 ? "paid" : "open"}</Pill></div>)}
      </Window>
      <Float className="right-[5%] bottom-[16%] w-[150px] p-2.5"><span className="text-2xs font-semibold text-[var(--art-text)]">New column</span><span className="mt-2 flex flex-wrap gap-1"><Pill brand>Decimal</Pill><Pill>Text</Pill><Pill>Date</Pill></span></Float>
    </>
  ),
  sql: () => (
    <>
      <Window title="Query" icon="code" className={A}>
        <div className={`grid gap-1.5 rounded-control p-3 ${well} ${mono} text-2xs leading-[1.5]`}>
          <span><b className="font-normal text-[var(--art-brand)]">select</b> <span className="text-[var(--art-text)]">status, count(*)</span></span>
          <span><b className="font-normal text-[var(--art-brand)]">from</b> <span className="text-[var(--art-text)]">orders</span></span>
          <span><b className="font-normal text-[var(--art-brand)]">group by</b> <span className="text-[var(--art-text)]">status</span><i className="ml-0.5 inline-block h-3 w-[5px] translate-y-0.5 animate-breathe bg-[var(--art-brand)]" /></span>
        </div>
      </Window>
      <Float className="right-[6%] bottom-[12%] w-[170px] overflow-hidden"><div className="flex justify-between border-b border-[var(--art-line)] px-2.5 py-1.5"><span className={`${mono} text-[var(--art-text)]`}>status</span><span className={`${mono} text-[var(--art-text)]`}>count</span></div>{[78, 52, 34].map((w, i) => <div key={w} className="flex items-center justify-between px-2.5 py-1.5"><i className={bar} style={{ width: 44 }} /><i className={i === 0 ? "block h-[7px] w-6 rounded-full bg-[var(--art-brand)]" : strong} style={i ? { width: w / 3 } : undefined} /></div>)}</Float>
    </>
  ),
  schemas: () => (
    <>
      {[["orders", "left-[10%] top-[18%]"], ["customers", "right-[10%] top-[30%]"]].map(([n, at], k) => (
        <div key={n} className={`absolute w-[38%] overflow-hidden rounded-lg ${face} ${at}`}>
          <div className={`flex items-center gap-1.5 border-b border-[var(--art-line)] px-2.5 py-2 text-2xs font-semibold text-[var(--art-text)]`}><ArtIcon name="db" size={12} />{n}</div>
          {["id", k ? "name" : "customer_id", k ? "email" : "total"].map((f, i) => <div key={f} className={`flex items-center justify-between px-2.5 py-1.5 ${mono} ${i === 1 && !k ? "text-[var(--art-brand)]" : "text-[var(--art-faint)]"}`}>{f}<i className={bar} style={{ width: 28 }} /></div>)}
        </div>
      ))}
      <svg className="absolute inset-0 h-full w-full" viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true"><path d="M48 46 C 55 46, 55 56, 62 56" fill="none" stroke="var(--art-brand)" strokeWidth="0.6" vectorEffect="non-scaling-stroke" strokeDasharray="2 2" /></svg>
    </>
  ),
  storage: () => (
    <>
      <Window title="product-images" icon="folder" className={A}>
        <div className="grid grid-cols-4 gap-2">
          {[0, 1, 2, 3, 4, 5, 6, 7].map((i) => (
            <span key={i} className={`relative aspect-square overflow-hidden rounded-control ${well}`}>
              <svg viewBox="0 0 40 40" className="absolute inset-0 h-full w-full" aria-hidden="true"><path d="M0 40 L12 24 L20 31 L28 20 L40 34 L40 40 Z" fill="var(--art-bar)" /><circle cx="30" cy="11" r="3" fill={i === 2 ? "var(--art-brand)" : "var(--art-bar-strong)"} /></svg>
            </span>
          ))}
        </div>
      </Window>
      <Float className="right-[6%] bottom-[12%] w-[180px] p-2.5"><span className="flex items-center gap-2 text-2xs font-medium text-[var(--art-text)]"><ArtIcon name="upload" size={13} />lamp.jpg<span className={`ml-auto ${mono} text-[var(--art-faint)]`}>72%</span></span><span className={`mt-2 block h-1.5 overflow-hidden rounded-full ${well}`}><i className="block h-full w-[72%] rounded-full bg-[var(--art-brand)]" /></span></Float>
    </>
  ),
  mail: () => (
    <>
      <Window title="Welcome email" icon="mail" className={A}>
        <div className="grid gap-2.5">
          <span className="flex items-center gap-2 border-b border-[var(--art-line)] pb-2"><span className={`${mono} text-[var(--art-faint)]`}>Subject</span><i className={strong} style={{ width: "46%" }} /></span>
          <span className="mx-auto mt-1 grid size-8 place-items-center rounded-full bg-[var(--art-brand-soft)] text-[var(--art-brand)]"><ArtIcon name="sparkles" size={14} /></span>
          <i className={`${strong} mx-auto`} style={{ width: "54%" }} /><i className={`${bar} mx-auto`} style={{ width: "72%" }} /><i className={`${bar} mx-auto`} style={{ width: "64%" }} />
          <span className="mx-auto"><Button>Get started</Button></span>
        </div>
      </Window>
      <Float className="left-[6%] bottom-[14%] flex items-center gap-2 py-2 pr-3 pl-2"><span className="grid size-6 place-items-center rounded-full bg-[var(--art-brand-soft)] text-[var(--art-brand)]"><ArtIcon name="check" size={12} /></span><span className="text-2xs font-medium text-[var(--art-text)]">Sent to 1 person</span></Float>
    </>
  ),
  flows: () => (
    <>
      <Window title="Order placed" icon="flow" className={A}>
        <div className="relative h-[150px]">
          <svg className="absolute inset-0 h-full w-full" viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true"><path d="M20 22 C 20 40, 50 30, 50 48 M50 48 C 50 64, 80 56, 80 74 M50 48 C 50 64, 22 58, 22 76" fill="none" stroke="var(--art-line-strong)" strokeWidth="0.8" vectorEffect="non-scaling-stroke" /></svg>
          {[["When an order is placed", "left-[2%] top-[4%]", "bolt", true], ["If total > 100", "left-[32%] top-[38%]", "flow"], ["Send receipt", "left-[60%] top-[70%]", "mail"], ["Update stock", "left-[2%] top-[72%]", "db"]].map(([t, at, icon, start]) => (
            <span key={t} className={`absolute flex items-center gap-1.5 rounded-control px-2 py-1.5 text-2xs font-medium text-[var(--art-text)] ${face} ${at} ${start ? "shadow-[var(--art-lift),0_0_0_1px_var(--art-brand-line)]" : ""}`}><span className={start ? "text-[var(--art-brand)]" : "text-[var(--art-faint)]"}><ArtIcon name={icon} size={12} /></span>{t}</span>
          ))}
        </div>
      </Window>
      <Float className="right-[5%] top-[12%] flex items-center gap-2 py-1.5 pr-3 pl-2"><i className="size-2 animate-breathe rounded-full bg-[var(--art-brand)]" /><span className={`${mono} text-[var(--art-text)]`}>run · 4 steps</span></Float>
    </>
  ),
  webhooks: () => (
    <>
      <Window title="Deliveries" icon="link" className={A}>
        {[["orders.created", "200", true], ["user.created", "200"], ["orders.updated", "retry"]].map(([e, s, lit]) => <Row key={e} lit={lit}><span className={`${mono} text-[var(--art-text)]`}>{e}</span><span className="ml-auto"><Pill brand={s === "retry"}>{s}</Pill></span></Row>)}
      </Window>
      <Float className="left-[6%] bottom-[12%] flex items-center gap-2 p-2"><span className="grid size-7 place-items-center rounded-control bg-[var(--art-brand-soft)] text-[var(--art-brand)]"><ArtIcon name="send" size={13} /></span><span className="grid gap-1"><span className="text-2xs font-medium text-[var(--art-text)]">Signed and sent</span><i className={bar} style={{ width: 60 }} /></span></Float>
    </>
  ),
  realtime: () => (
    <>
      <Window title="room: support" icon="radio" className={A}>
        <div className="grid gap-2">
          <span className="flex items-end gap-2"><Avatar label="G" /><span className={`rounded-card rounded-bl-[3px] px-2.5 py-2 ${well}`}><i className={bar} style={{ width: 120 }} /></span></span>
          <span className="flex items-end justify-end gap-2"><span className="rounded-card rounded-br-[3px] bg-[var(--art-brand)] px-2.5 py-2"><i className="block h-[7px] w-24 rounded-full bg-[var(--art-on-brand)] opacity-70" /></span></span>
          <span className="flex items-center gap-2"><Avatar label="A" /><span className={`flex gap-1 rounded-full px-2.5 py-2 ${well}`}>{[0, 1, 2].map((i) => <i key={i} className="size-1.5 animate-breathe rounded-full bg-[var(--art-faint)]" style={{ animationDelay: `${i * 0.2}s` }} />)}</span></span>
        </div>
      </Window>
      <Float className="right-[6%] top-[10%] flex items-center gap-2 py-1.5 pr-3 pl-1.5"><span className="flex -space-x-2"><Avatar label="A" /><Avatar label="G" brand /></span><span className={`${mono} text-[var(--art-text)]`}>2 here</span></Float>
    </>
  ),
  ai: () => (
    <>
      <Window title="Assistant" icon="sparkles" className={A}>
        <div className="grid gap-2.5">
          <span className={`ml-auto rounded-card px-2.5 py-2 ${well}`}><i className={bar} style={{ width: 130 }} /></span>
          <span className="flex gap-2"><span className="grid size-6 shrink-0 place-items-center rounded-full bg-[var(--art-brand-soft)] text-[var(--art-brand)]"><ArtIcon name="sparkles" size={12} /></span><span className="grid flex-1 gap-1.5"><i className={strong} style={{ width: "86%" }} /><i className={bar} style={{ width: "70%" }} /><i className={bar} style={{ width: "40%" }} /></span></span>
        </div>
      </Window>
      <Float className="left-[6%] bottom-[12%] flex items-center gap-2 py-1.5 pr-3 pl-2"><ArtIcon name="db" size={13} className="text-[var(--art-brand)]" /><span className={`${mono} text-[var(--art-text)]`}>used: find_orders</span></Float>
    </>
  ),
  dashboards: () => (
    <>
      <Window title="Sales" icon="chart" className={A}>
        <div className="grid grid-cols-3 gap-2">{[["Orders", 62], ["Revenue", 48], ["Refunds", 30]].map(([l, w], i) => <span key={l} className={`grid gap-1.5 rounded-control p-2 ${well}`}><span className={`${mono} text-[var(--art-faint)]`}>{l}</span><i className={i === 1 ? "block h-[9px] rounded-full bg-[var(--art-brand)]" : strong} style={{ width: `${w}%` }} /></span>)}</div>
        <svg viewBox="0 0 200 60" className="mt-2.5 h-16 w-full" preserveAspectRatio="none" aria-hidden="true"><path d="M0 50 L25 42 L50 46 L75 30 L100 36 L125 20 L150 26 L175 12 L200 18 L200 60 L0 60Z" fill="var(--art-zone)" /><path d="M0 50 L25 42 L50 46 L75 30 L100 36 L125 20 L150 26 L175 12 L200 18" fill="none" stroke="var(--art-brand)" strokeWidth="1.5" vectorEffect="non-scaling-stroke" /></svg>
      </Window>
    </>
  ),
  activity: () => (
    <>
      <Window title="Requests" icon="pulse" className={A}>
        {[["GET", "/orders", "200"], ["POST", "/orders", "201"], ["GET", "/users/42", "404"]].map(([m, p, s], i) => <Row key={p + m} lit={i === 0}><span className={`w-9 ${mono} text-[var(--art-brand)]`}>{m}</span><span className={`${mono} text-[var(--art-text)]`}>{p}</span><span className="ml-auto"><Pill brand={s === "404"}>{s}</Pill></span></Row>)}
      </Window>
      <Float className="right-[6%] bottom-[12%] w-[160px] p-2.5"><span className={`${mono} text-[var(--art-faint)]`}>p95</span><svg viewBox="0 0 100 24" className="mt-1 h-6 w-full" preserveAspectRatio="none" aria-hidden="true"><path d="M0 18 L20 14 L40 16 L60 8 L80 12 L100 6" fill="none" stroke="var(--art-brand)" strokeWidth="1.5" vectorEffect="non-scaling-stroke" /></svg></Float>
    </>
  ),
  routes: () => (
    <>
      <Window title="Routes" icon="arrow" className={A}>
        {[["POST", "/checkout"], ["GET", "/products/:id"], ["PATCH", "/orders/:id"]].map(([m, p], i) => <Row key={p} lit={i === 0}><Pill brand={i === 0}>{m}</Pill><span className={`${mono} text-[var(--art-text)]`}>{p}</span><span className="ml-auto text-[var(--art-faint)]"><ArtIcon name="flow" size={12} /></span></Row>)}
      </Window>
      <Float className="left-[6%] bottom-[12%] flex items-center gap-2 py-1.5 pr-3 pl-2"><ArtIcon name="shield" size={13} className="text-[var(--art-brand)]" /><span className={`${mono} text-[var(--art-text)]`}>signed-in only</span></Float>
    </>
  ),
  schedules: () => (
    <>
      <Window title="Schedules" icon="clock" className={A}>
        {[["09:00", "Weekly digest", "Mon"], ["12:00", "Sync customers", "hourly"], ["00:00", "Nightly report", "daily"]].map(([t, n, r], i) => <Row key={n} lit={i === 0}><span className={`w-10 ${mono} text-[var(--art-brand)]`}>{t}</span><span className="text-2xs text-[var(--art-text)]">{n}</span><span className="ml-auto"><Pill>{r}</Pill></span></Row>)}
      </Window>
      <Float className="right-[6%] top-[10%] flex items-center gap-2 py-1.5 pr-3 pl-2"><i className="size-2 animate-breathe rounded-full bg-[var(--art-brand)]" /><span className={`${mono} text-[var(--art-text)]`}>next in 2h</span></Float>
    </>
  ),
  keys: () => (
    <>
      <Window title="API keys" icon="key" className={A}>
        {[["web app", "pb_pk_", true], ["server", "pb_sk_"], ["ci", "pb_sk_"]].map(([n, p, lit]) => <Row key={n} lit={lit}><span className="text-2xs font-medium text-[var(--art-text)]">{n}</span><span className={`ml-auto ${mono} text-[var(--art-faint)]`}>{p}••••••</span><Pill brand={lit}>{p === "pb_pk_" ? "publishable" : "secret"}</Pill></Row>)}
      </Window>
      <Float className="left-[6%] bottom-[10%] w-[190px] p-3"><span className="flex items-center gap-2 text-2xs font-semibold text-[var(--art-text)]"><span className="text-[var(--art-brand)]"><ArtIcon name="key" size={13} /></span>New key</span><span className={`mt-2 block rounded-control px-2 py-1.5 ${well} ${mono} text-[var(--art-text)]`}>pb_pk_7f3a••••••••</span></Float>
    </>
  ),
  secrets: () => (
    <>
      <Window title="Secrets" icon="lock" className={A}>
        {["STRIPE_KEY", "SMTP_PASSWORD", "OPENAI_KEY"].map((n, i) => <Row key={n} lit={i === 0}><span className={`${mono} text-[var(--art-text)]`}>{n}</span><span className={`ml-auto ${mono} tracking-[2px] text-[var(--art-faint)]`}>••••••••</span><ArtIcon name="lock" size={11} className="text-[var(--art-faint)]" /></Row>)}
      </Window>
      <Float className="right-[6%] bottom-[12%] flex items-center gap-2 py-1.5 pr-3 pl-2"><ArtIcon name="shield" size={13} className="text-[var(--art-brand)]" /><span className={`${mono} text-[var(--art-text)]`}>encrypted</span></Float>
    </>
  ),
  policies: () => (
    <>
      <Window title="owner-only" icon="shield" className={A}>
        <div className="flex flex-wrap items-center gap-1.5 text-2xs text-[var(--art-faint)]">Let <Pill brand>the record's owner</Pill><Pill>read</Pill><Pill>edit</Pill>their <Pill>orders</Pill></div>
        <div className="mt-3 grid grid-cols-5 gap-1.5">{["Tables", "Files", "Channels", "Flows", "Routes"].map((p, i) => <span key={p} className={`rounded-control py-1.5 text-center ${mono} ${i < 2 ? "bg-[var(--art-brand-soft)] text-[var(--art-brand)]" : `${well} text-[var(--art-faint)]`}`}>{p}</span>)}</div>
      </Window>
      <Float className="left-[6%] bottom-[10%] flex items-center gap-2 py-1.5 pr-3 pl-2"><ArtIcon name="check" size={13} className="text-[var(--art-brand)]" /><span className={`${mono} text-[var(--art-text)]`}>checked on every request</span></Float>
    </>
  ),
  backups: () => (
    <>
      <Window title="Backups" icon="refresh" className={A}>
        {["Today, 03:00", "Yesterday, 03:00", "2 days ago"].map((n, i) => <Row key={n} lit={i === 0}><span className={i === 0 ? "text-[var(--art-brand)]" : "text-[var(--art-faint)]"}><ArtIcon name="layers" size={12} /></span><span className="text-2xs text-[var(--art-text)]">{n}</span><span className="ml-auto">{i === 0 ? <Button brand={false}>Restore</Button> : <Pill>kept</Pill>}</span></Row>)}
      </Window>
    </>
  ),
  projects: () => (
    <>
      {[["left-[8%] top-[18%]", "Store", true], ["left-[36%] top-[26%]", "Admin"], ["left-[64%] top-[18%]", "Mobile"]].map(([at, n, lit]) => (
        <div key={n} className={`absolute w-[28%] rounded-lg p-3 ${face} ${at} ${lit ? "shadow-[var(--art-lift),0_0_0_1px_var(--art-brand-line)]" : ""}`}>
          <span className={`grid size-7 place-items-center rounded-control text-2xs font-bold ${lit ? "bg-[var(--art-brand)] text-[var(--art-on-brand)]" : face}`}>{n[0]}</span>
          <span className="mt-3 block text-2xs font-semibold text-[var(--art-text)]">{n}</span>
          <span className="mt-1.5 flex items-center gap-1.5"><i className="size-1.5 rounded-full bg-[var(--art-brand)]" /><i className={bar} style={{ width: 40 }} /></span>
        </div>
      ))}
    </>
  ),
  settings: () => (
    <>
      <Window title="Settings" icon="template" className={A}>
        <div className="grid gap-2.5">
          {["Name", "Region"].map((l) => <span key={l} className="grid gap-1.5"><span className={`${mono} text-[var(--art-faint)]`}>{l}</span><span className={`block h-7 rounded-control ${well}`} /></span>)}
          <span className="flex items-center justify-between"><span className="text-2xs text-[var(--art-text)]">Require two-step</span><span className="relative h-4 w-7 rounded-full bg-[var(--art-brand)]"><i className="absolute top-0.5 right-0.5 size-3 rounded-full bg-[var(--art-on-brand)]" /></span></span>
        </div>
      </Window>
    </>
  ),
  status: () => (
    <>
      <Window title="Status" icon="pulse" className={A}>
        <span className="flex items-center gap-2 text-2xs font-medium text-[var(--art-text)]"><i className="size-2 rounded-full bg-[var(--art-brand)]" />All systems working</span>
        <div className="mt-3 flex h-8 items-end gap-[3px]">{Array.from({ length: 30 }, (_, i) => <i key={i} className={`flex-1 rounded-hair ${i === 21 ? "h-1/2 bg-[var(--art-brand)]" : "h-full bg-[var(--art-bar-strong)]"}`} />)}</div>
      </Window>
    </>
  ),
  usage: () => (
    <>
      <Window title="Usage" icon="chart" className={A}>
        {[["API requests", 34], ["Storage", 62], ["Emails", 18]].map(([l, w], i) => <div key={l} className="grid gap-1.5 py-1.5"><span className="flex justify-between"><span className="text-2xs text-[var(--art-text)]">{l}</span><span className={`${mono} text-[var(--art-faint)]`}>{w}%</span></span><span className={`block h-1.5 overflow-hidden rounded-full ${well}`}><i className={`block h-full rounded-full ${i === 1 ? "bg-[var(--art-brand)]" : "bg-[var(--art-bar-strong)]"}`} style={{ width: `${w}%` }} /></span></div>)}
      </Window>
    </>
  ),
};
KINDS.agents = () => (
  <>
    {KINDS.ai()}
    <Float className="right-[6%] top-[10%] flex items-center gap-2 py-1.5 pr-3 pl-2"><span className="text-[var(--art-brand)]"><ArtIcon name="check" size={13} /></span><span className={`${mono} text-[var(--art-text)]`}>waiting for approval</span></Float>
  </>
);
KINDS.knowledge = () => (
  <>
    <Window title="Knowledge" icon="book" className={A}>
      {["Returns policy.pdf", "Shipping FAQ", "Size guide"].map((n, i) => <Row key={n} lit={i === 0}><span className={i === 0 ? "text-[var(--art-brand)]" : "text-[var(--art-faint)]"}><ArtIcon name="file" size={12} /></span><span className="text-2xs text-[var(--art-text)]">{n}</span><span className="ml-auto"><Pill brand={i === 0}>{i === 0 ? "indexing" : "ready"}</Pill></span></Row>)}
    </Window>
    <Float className="right-[6%] bottom-[10%] flex items-center gap-2 py-1.5 pr-3 pl-2"><ArtIcon name="search" size={13} className="text-[var(--art-brand)]" /><span className={`${mono} text-[var(--art-text)]`}>"how long do returns take"</span></Float>
  </>
);
KINDS.default = KINDS.projects;

const SECTION_ART = {
  overview: "dashboards", dashboards: "dashboards", usage: "usage", settings: "settings", status: "status",
  data: "tables", tables: "tables", resources: "tables",
  database: "sql", sql: "sql", explorer: "routes", "api-docs": "routes",
  schemas: "schemas", topology: "schemas",
  history: "backups", versions: "backups", backups: "backups",
  users: "users", orgs: "orgs", organizations: "orgs", sso: "orgs", invitations: "users",
  policies: "policies", networking: "policies", firewall: "policies",
  secrets: "secrets", keys: "keys", machines: "keys", apikeys: "keys", mcp: "keys", captcha: "policies",
  code: "sql", flows: "flows", routes: "routes", schedules: "schedules",
  subscriptions: "webhooks", webhooks: "webhooks", "inbound-hooks": "webhooks", integrations: "webhooks", events: "activity", jobs: "activity",
  mail: "mail", storage: "storage", buckets: "storage", realtime: "realtime",
  ai: "ai", pawa: "agents", model: "ai", models: "ai", agents: "agents", knowledge: "knowledge", search: "knowledge",
  projects: "projects",
  activity: "activity", observability: "activity", logs: "activity", alerts: "status", compute: "usage",
};

export const ART_KINDS = Object.keys(KINDS);
export const artFor = (section) => (KINDS[section] ? section : SECTION_ART[section] || "default");

const DOCS = "https://docs.pawabase.com";
export const GUIDES = {
  storage: { docs: `${DOCS}/storage/overview`, steps: [
    ["folder", "Create a bucket", "Each bucket has its own access rules, size limit and allowed file types."],
    ["upload", "Upload files", "From here or from your app with the SDKs. Large files upload in parts."],
    ["wand", "Transform images", "Resize, crop and convert images on the fly with query parameters."],
  ] },
  tables: { docs: `${DOCS}/database/how-data-works`, steps: [
    ["db", "Define a table", "Name its columns and types. Pawabase writes the migration for you."],
    ["code", "Get an API", "Every table gets REST endpoints with filters, sorting and paging."],
    ["shield", "Decide who sees what", "Attach a policy so each row is only read and written by the right people."],
  ] },
  sql: { docs: `${DOCS}/database/api-explorer`, steps: [
    ["code", "Write a query", "Plain Postgres SQL against this environment's tables."],
    ["play", "Run it", "Reads run straight away; writes ask before they change anything."],
    ["book", "Save it", "Keep the queries you use often and share them with your team."],
  ] },
  users: { docs: `${DOCS}/auth/users`, steps: [
    ["enter", "Choose how people sign in", "Passwords, email links, passkeys or social accounts."],
    ["users", "Let them sign up", "From your app with the SDK, or add people here yourself."],
    ["shield", "Protect accounts", "Turn on two-step verification, lockouts and session limits."],
  ] },
  orgs: { docs: `${DOCS}/auth/organizations`, steps: [
    ["building", "Create an organization", "A company account or workspace that people belong to."],
    ["shield", "Shape its roles", "Built-in roles, ones every organization shares, and roles it makes for itself."],
    ["link", "Let people in", "Invite by email, or let anyone with a verified company address join."],
  ] },
  sso: { docs: `${DOCS}/auth/enterprise-sign-in`, steps: [
    ["building", "Pick the organization", "A connection belongs to one organization and serves the email domains it verified."],
    ["link", "Connect its provider", "Give the company's administrator two addresses; they give you an issuer or a certificate."],
    ["shield", "Decide the rules", "Map their groups to roles, and require the company login for everyone at those domains."],
  ] },
  keys: { docs: `${DOCS}/auth/user-api-keys`, steps: [
    ["key", "Create a key", "Give it a name, the scopes it needs and when it expires."],
    ["code", "Call the API", "Send it as a bearer token from a server or a script."],
    ["refresh", "Rotate it", "Revoke a key at any time; it stops working at once."],
  ] },
  secrets: { docs: `${DOCS}/secrets/overview`, steps: [
    ["lock", "Add a secret", "API keys and passwords, encrypted and never shown again."],
    ["flow", "Use it in flows", "Reference it by name; the value never leaves the server."],
    ["refresh", "Replace it", "Change the value once and every flow picks it up."],
  ] },
  flows: { docs: `${DOCS}/logic/flows`, steps: [
    ["bolt", "Pick a trigger", "A record change, an event, a schedule or an incoming request."],
    ["flow", "Add steps", "Send mail, call an API, update rows or ask an AI model."],
    ["pulse", "Watch it run", "Every run is recorded with its inputs, outputs and timing."],
  ] },
  webhooks: { docs: `${DOCS}/automation/webhooks`, steps: [
    ["bolt", "Choose events", "Subscribe to the record and auth events you care about."],
    ["link", "Add your URL", "Every delivery is signed so you can check it came from Pawabase."],
    ["refresh", "Let it retry", "Failed deliveries are retried and kept so you can replay them."],
  ] },
  mail: { docs: `${DOCS}/mail/overview`, steps: [
    ["template", "Design a template", "Blocks, your brand kit and variables like {{ name }}."],
    ["send", "Send it", "From a flow, your app or the API, with a preview first."],
    ["pulse", "Follow delivery", "See what was delivered, opened or bounced."],
  ] },
  realtime: { docs: `${DOCS}/realtime/overview`, steps: [
    ["radio", "Open a channel", "Clients subscribe to a channel such as orders:42."],
    ["shield", "Set channel rules", "Decide who may listen, publish and see who is online."],
    ["play", "Try it live", "Watch messages and presence in the playground."],
  ] },
  ai: { docs: `${DOCS}/ai/overview`, steps: [
    ["sparkles", "Add a model", "Bring a provider key and give the model a short alias."],
    ["code", "Call it", "From your app, a flow or an agent, through one gateway."],
    ["chart", "Watch the cost", "Every call is counted with its tokens and price."],
  ] },
  agents: { docs: `${DOCS}/ai/agents/overview`, steps: [
    ["sparkles", "Describe the agent", "Its instructions, its model and what it is for."],
    ["bolt", "Give it tools", "Tables, knowledge, flows and connected apps it may use."],
    ["shield", "Keep a hand on it", "Ask for approval before it takes actions that matter."],
  ] },
  knowledge: { docs: `${DOCS}/ai/knowledge/overview`, steps: [
    ["book", "Create a knowledge base", "A place for the documents an agent should know."],
    ["upload", "Add documents", "Files and pages are split and embedded for you."],
    ["search", "Search by meaning", "Agents and your app find the right passage, not just the word."],
  ] },
  dashboards: { docs: `${DOCS}/activity/overview`, steps: [
    ["layers", "Create a dashboard", "A page of charts for your team."],
    ["db", "Add charts", "From your tables or saved queries."],
    ["users", "Share it", "Everyone with access to the project sees the same numbers."],
  ] },
  activity: { docs: `${DOCS}/activity/overview`, steps: [
    ["code", "Send traffic", "Requests from your app show up here as they happen."],
    ["search", "Find a request", "Filter by status, path or user to see exactly what happened."],
    ["bell", "Set an alarm", "Get told when errors or latency go past a line you choose."],
  ] },
  routes: { docs: `${DOCS}/logic/routes`, steps: [
    ["code", "Define a route", "A path and a method, backed by a flow or a table."],
    ["shield", "Protect it", "Attach a policy, rate limits and the keys that may call it."],
    ["play", "Call it", "Try it on the API reference, then from your app."],
  ] },
  schedules: { docs: `${DOCS}/automation/schedules`, steps: [
    ["clock", "Pick a time", "Every hour, every Monday at nine, or any cron expression."],
    ["flow", "Choose what runs", "A flow runs each time, with the schedule's own input."],
    ["pulse", "Check its runs", "Each run is logged with how long it took and what it did."],
  ] },
  policies: { docs: `${DOCS}/policies/overview`, steps: [
    ["shield", "Write a rule", "Who may read or change what, in a few conditions."],
    ["link", "Attach it", "To tables, routes, buckets and channels by name."],
    ["play", "Test it", "Try it against a user before it reaches your app."],
  ] },
  backups: { docs: `${DOCS}/backups/overview`, steps: [
    ["db", "Take a snapshot", "Your schema, data and settings at one moment."],
    ["clock", "Schedule them", "Automatic snapshots keep a history without you thinking about it."],
    ["refresh", "Restore", "Bring an environment back to any snapshot."],
  ] },
};
export const guideFor = (kind) => GUIDES[kind] || null;

/** An illustration. `kind` is a scene or a section name; without one the page's own scene is used (ArtContext). */
export default function Art({ kind, compact = false, className = "" }) {
  const section = useContext(ArtContext);
  const name = artFor(kind || section);
  const Scene = KINDS[name] || KINDS.default;
  return (
    <div data-art={name} aria-hidden="true" className={`relative grid w-full place-items-center overflow-hidden rounded-xl border border-[var(--art-card-edge)] bg-[image:var(--art-card-face)] shadow-[inset_0_1px_0_var(--art-card-lit)] ${compact ? "h-[170px]" : "h-[260px]"} ${className}`}>
      <div className={`absolute inset-0 [mask-image:linear-gradient(to_bottom,#000_62%,transparent_100%)] ${compact ? "origin-top scale-[0.84]" : ""}`}>
        <Scene />
      </div>
    </div>
  );
}
