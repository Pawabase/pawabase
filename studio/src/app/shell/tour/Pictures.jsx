// The guide's pictures, in the same block world as the pictures on pawabase.com: solid pieces at one angle, quiet blue, violet
// and white on a dark stage, fine grain, no shadows. One picture per step, labelled with the words the page itself uses. The stage
// stays dark in both themes.
import { useId } from "react";

const C = Math.cos(Math.PI / 6), S = 0.5;
const at = (x, y, z = 0) => [(x - y) * C, (x + y) * S - z];
const pts = (list) => list.map((p) => at(...p).map((n) => n.toFixed(1)).join(",")).join(" ");

const DARK = ["#1a2140", "#111732", "#0b0f22"];
const CELL = ["#2c396b", "#1a2347", "#121835"];
const BLUE = ["#8fb2ff", "#4467d8", "#2a429c"];
const DEEP = ["#3a5be0", "#223ba6", "#162975"];
const VIOLET = ["#ece5ff", "#9a84e8", "#53429c"];
const PALE = ["#ffffff", "#b9c8f2", "#7387c4"];
const STOP = ["#f0a8a0", "#b9635c", "#7d3d3a"];
const LINE = "#8fa8e6", INK = "#ededef", SOFT = "#8e939b", ON_PALE = "#141a33";
const mono = "'JetBrains Mono', ui-monospace, monospace";

function Box({ x = 0, y = 0, z = 0, w, d, h, c = CELL }) {
  return (
    <g>
      <polygon points={pts([[x, y + d, z + h], [x + w, y + d, z + h], [x + w, y + d, z], [x, y + d, z]])} fill={c[1]} />
      <polygon points={pts([[x + w, y, z + h], [x + w, y + d, z + h], [x + w, y + d, z], [x + w, y, z]])} fill={c[2]} />
      <polygon points={pts([[x, y, z + h], [x + w, y, z + h], [x + w, y + d, z + h], [x, y + d, z + h]])} fill={c[0]} />
    </g>
  );
}
/** Flat writing on the top of something (`Top`) or on its front-left side (`Left`). */
const Top = ({ p, children }) => { const [x, y] = at(...p); return <g transform={`matrix(${C} ${S} ${-C} ${S} ${x} ${y})`}>{children}</g>; };
const Left = ({ p, children }) => { const [x, y] = at(...p); return <g transform={`matrix(${C} ${S} 0 1 ${x} ${y})`}>{children}</g>; };
const T = ({ x = 0, y = 0, s = 10, fill = INK, mid, code, children }) => <text x={x} y={y} fontSize={s} fill={fill} textAnchor={mid ? "middle" : undefined} fontFamily={code ? mono : "inherit"} fontWeight="500">{children}</text>;
const Path = ({ d, stroke = LINE, dash, w = 1.25 }) => <polyline points={pts(d)} fill="none" stroke={stroke} strokeWidth={w} strokeDasharray={dash} strokeLinejoin="round" />;
const Dot = ({ p, r = 3, fill = LINE }) => { const [x, y] = at(...p); return <circle cx={x} cy={y} r={r} fill={fill} />; };
/** The piece a step is about, lifted a little and breathing. */
const Lift = ({ children }) => <g className="animate-[tour-float_3.6s_ease-in-out_infinite] motion-reduce:animate-none">{children}</g>;
/** A name under a piece, flat on the stage. */
const Name = ({ p, children, fill = SOFT }) => { const [x, y] = at(...p); return <T x={x} y={y} s={9.5} fill={fill} mid>{children}</T>; };
const Tick = ({ p }) => <Top p={p}><path d="M-9 0l6 6L10-8" fill="none" stroke="#2c4fc0" strokeWidth="4" strokeLinecap="round" strokeLinejoin="round" /></Top>;

/** A slab with a word on its top. */
function Slab({ x, y, z = 0, w = 96, d = 40, h = 12, c = CELL, label, fill, code }) {
  return (
    <>
      <Box x={x} y={y} z={z} w={w} d={d} h={h} c={c} />
      {label && <Top p={[x + 9, y + d / 2 + 4, z + h]}><T s={11} fill={fill ?? (c === PALE ? ON_PALE : INK)} code={code}>{label}</T></Top>}
    </>
  );
}
/** A table: rows of cells, one of them lifted out. */
function Rows({ x = -70, y = -60, hot = 2, n = 4 }) {
  const cols = [30, 58, 42];
  const cells = (r, z, c) => cols.map((w, i) => <Box key={i} x={x + cols.slice(0, i).reduce((a, b) => a + b + 4, 0)} y={y + r * 26} z={z} w={w} d={22} h={8} c={c} />);
  return (
    <>
      <Box x={x - 5} y={y - 5} w={148} d={n * 26 + 6} h={10} c={DARK} />
      {Array.from({ length: n }, (_, r) => r !== hot && <g key={r}>{cells(r, 10, r === 0 ? BLUE : DEEP)}</g>)}
      <Lift>{cells(hot, 34, PALE)}</Lift>
    </>
  );
}
/** A person: a post with a head. */
const Person = ({ x, y, z = 0, c = CELL }) => <><Box x={x} y={y} z={z} w={24} d={24} h={30} c={c} /><Box x={x + 5} y={y + 5} z={z + 36} w={14} d={14} h={14} c={c} /></>;

const PICTURES = {
  env: () => (
    <>
      {["production", "staging"].map((t, i) => <Slab key={t} x={-60} y={-45} z={i * 24} w={120} d={90} c={i ? CELL : DARK} label={t} />)}
      <Lift><Slab x={-60} y={-45} z={66} w={120} d={90} c={PALE} label="development" /></Lift>
    </>
  ),
  sidebar: () => [["Build", 62], ["Connect", 38], ["Monitor", 26], ["Project", 16]].map(([t, h], i) => (
    <g key={t}><Box x={-100 + i * 54} y={-30 - i * 8} w={40} d={56} h={h} c={i ? CELL : BLUE} /><Left p={[-96 + i * 54, 26 - i * 8, 4]}><T y={0} s={8.5} fill={i ? INK : ON_PALE}>{t}</T></Left></g>
  )),
  search: () => (
    <>
      {Array.from({ length: 16 }, (_, i) => i !== 5 && <Box key={i} x={-66 + (i % 4) * 34} y={-66 + Math.floor(i / 4) * 34} w={28} d={28} h={8} c={CELL} />)}
      <Lift><Box x={-32} y={-32} z={34} w={28} d={28} h={12} c={PALE} /></Lift>
      <Name p={[60, -60, 40]} fill={INK}>⌘K</Name>
    </>
  ),
  pawa: () => (
    <>
      <Slab x={-105} y={-10} w={96} d={50} c={CELL} label="you ask" />
      <Path d={[[-9, 15, 12], [20, 15, 12]]} /><Dot p={[20, 15, 12]} />
      <Box x={20} y={-25} w={70} d={76} h={30} c={VIOLET} />
      <Lift><Slab x={26} y={-19} z={46} w={58} d={40} c={PALE} label="built" /></Lift>
    </>
  ),
  terminal: () => (
    <>
      <Box x={-90} y={-50} w={180} d={100} h={14} c={DARK} />
      <Top p={[-76, -20, 14]}><T s={11.5} code>$ http get /health</T></Top>
      <Top p={[-76, 4, 14]}><T s={11.5} code fill={LINE}>200 OK</T></Top>
      <Lift><Box x={-76} y={18} z={30} w={10} d={16} h={3} c={PALE} /></Lift>
    </>
  ),
  done: () => (
    <>
      <Box x={-70} y={-30} w={50} d={50} h={26} c={DEEP} /><Box x={20} y={-30} w={50} d={50} h={26} c={DEEP} /><Box x={-25} y={30} w={50} d={50} h={26} c={DEEP} />
      <Lift><Box x={-28} y={-28} z={46} w={56} d={56} h={18} c={PALE} /><Tick p={[0, 0, 64]} /></Lift>
    </>
  ),
  table: () => <Rows />,
  saved: () => (
    <>
      {["create table", "add column", "add index"].map((t, i) => <Slab key={t} x={-55} y={-35} z={i * 22} w={110} d={60} c={i === 1 ? CELL : DARK} label={t} />)}
      <Lift><Slab x={-55} y={-35} z={82} w={110} d={60} c={PALE} label="saved" /></Lift>
    </>
  ),
  policy: () => (
    <>
      <Box x={-4} y={-70} w={10} d={50} h={60} c={VIOLET} /><Box x={-4} y={20} w={10} d={50} h={60} c={VIOLET} />
      <Path d={[[-90, 0, 8], [70, 0, 8]]} dash="3 4" />
      <Lift><Slab x={40} y={-18} z={8} w={62} d={36} c={PALE} label="owner" /></Lift>
      <Slab x={-104} y={18} w={70} d={36} c={STOP} label="anyone" fill={ON_PALE} />
    </>
  ),
  keys: () => (
    <>
      <Box x={-105} y={-20} w={80} d={60} h={14} c={CELL} /><Box x={25} y={-20} w={80} d={60} h={14} c={CELL} />
      <Lift><Slab x={-98} y={-6} z={28} w={66} d={30} c={PALE} label="publishable" /></Lift>
      <Slab x={32} y={-6} z={28} w={66} d={30} c={DEEP} label="secret" />
      <Name p={[-65, 50, 0]}>browser apps</Name><Name p={[65, 45, 0]}>your servers</Name>
    </>
  ),
  connect: () => (
    <>
      <Box x={-25} y={-25} w={60} d={60} h={40} c={BLUE} />
      {[["app", -110, 10], ["server", 25, -105], ["AI", 55, 55]].map(([t, x, y]) => <g key={t}><Path d={[[5, 5, 6], [x + 25, y + 15, 6]]} /><Slab x={x} y={y} w={52} d={32} c={PALE} label={t} /></g>)}
    </>
  ),
  storage: () => (
    <>
      <Box x={-80} y={-50} w={70} d={90} h={12} c={DARK} /><Box x={10} y={-50} w={70} d={90} h={12} c={DARK} />
      {[0, 1, 2].map((i) => <Box key={i} x={-72} y={-40 + i * 6} z={12 + i * 16} w={52} d={60} h={8} c={i === 2 ? BLUE : CELL} />)}
      <Lift><Box x={19} y={-35} z={30} w={52} d={60} h={6} c={PALE} /><Top p={[27, 0, 36]}><T s={10} fill={ON_PALE} code>photo.jpg</T></Top></Lift>
      <Name p={[-45, 55, 0]}>public</Name><Name p={[45, 55, 0]}>private</Name>
    </>
  ),
  link: () => (
    <>
      <Box x={-95} y={-25} w={60} d={60} h={44} c={CELL} />
      <Path d={[[-35, 5, 22], [50, 5, 22]]} stroke={INK} dash="2 4" />
      <Lift><Slab x={45} y={-12} z={20} w={56} d={36} c={PALE} label="link" /></Lift>
      <Name p={[62, 50, -6]}>until it expires</Name>
    </>
  ),
  realtime: () => (
    <>
      <Slab x={-30} y={-30} w={60} d={60} h={34} c={VIOLET} />
      {[[-115, -20], [-10, -110], [60, 40]].map(([x, y], i) => <g key={i}><Path d={[[0, 0, 8], [x + 25, y + 20, 8]]} /><Box x={x} y={y} w={50} d={40} h={10} c={CELL} /><Lift><Box x={x + 10} y={y + 10} z={20} w={30} d={20} h={5} c={PALE} /></Lift></g>)}
    </>
  ),
  users: () => (
    <>
      <Box x={-90} y={-30} w={180} d={54} h={10} c={DARK} />
      <Person x={-78} y={-15} z={10} /><Person x={-32} y={-15} z={10} c={DEEP} /><Person x={60} y={-15} z={10} />
      <Lift><Person x={14} y={-15} z={24} c={PALE} /></Lift>
    </>
  ),
  signin: () => (
    <>
      {["email", "social", "passkey"].map((t, i) => <g key={t}><Path d={[[-48, -46 + i * 46, 6], [10, -46 + i * 46, 6], [10, 0, 6], [40, 0, 6]]} /><Slab x={-110} y={-62 + i * 46} w={62} d={32} c={CELL} label={t} /></g>)}
      <Lift><Box x={40} y={-28} w={56} d={56} h={30} c={PALE} /><Tick p={[68, 0, 30]} /></Lift>
    </>
  ),
  access: () => (
    <>
      <Box x={-66} y={-66} w={132} d={8} h={30} c={VIOLET} /><Box x={-66} y={-58} w={8} d={124} h={30} c={VIOLET} />
      <Box x={-24} y={-24} w={48} d={48} h={34} c={BLUE} />
      <Box x={58} y={-58} w={8} d={36} h={30} c={VIOLET} /><Box x={58} y={22} w={8} d={44} h={30} c={VIOLET} />
      <Path d={[[125, 0, 8], [30, 0, 8]]} /><Lift><Box x={90} y={-10} z={14} w={20} d={20} h={12} c={PALE} /></Lift>
    </>
  ),
  mail: () => (
    <>
      <Box x={-75} y={-45} w={150} d={96} h={8} c={DARK} />
      <Lift><Box x={-58} y={-34} z={26} w={116} d={74} h={8} c={PALE} />
        <Path d={[[-58, -34, 34], [0, 12, 34], [58, -34, 34]]} stroke="#3558c8" w={2} />
        <Top p={[-44, 30, 34]}><T s={9.5} fill={ON_PALE}>Reset your password</T></Top></Lift>
    </>
  ),
  functions: () => (
    <>
      <Path d={[[-120, 0, 8], [-36, 0, 8]]} /><Box x={-95} y={-12} w={24} d={24} h={16} c={CELL} />
      <Box x={-36} y={-36} w={72} d={72} h={64} c={VIOLET} />
      <Top p={[0, 8, 64]}><T s={24} fill="#2c2160" mid code>{"{ }"}</T></Top>
      <Path d={[[36, 0, 8], [120, 0, 8]]} /><Lift><Box x={66} y={-13} z={10} w={28} d={28} h={20} c={PALE} /></Lift>
    </>
  ),
  events: () => (
    <>
      <Box x={-95} y={-25} w={70} d={56} h={12} c={DARK} />
      <Lift><Slab x={-88} y={-14} z={30} w={56} d={32} c={PALE} label="signup" /></Lift>
      <Path d={[[-25, 3, 6], [30, 3, 6]]} /><Dot p={[30, 3, 6]} />
      <Box x={30} y={-28} w={60} d={60} h={40} c={VIOLET} /><Top p={[60, 9, 40]}><T s={18} fill="#2c2160" mid code>{"{ }"}</T></Top>
    </>
  ),
  schedules: () => (
    <>
      <Box x={-55} y={-55} w={110} d={110} h={20} c={CELL} />
      <Top p={[0, 0, 20]}>
        <circle r="38" fill="#e8eeff" />
        {Array.from({ length: 12 }, (_, i) => <line key={i} y1="-33" y2="-28" stroke="#3558c8" strokeWidth="2" transform={`rotate(${i * 30})`} />)}
        <path d="M0 0V-25M0 0h17" stroke={ON_PALE} strokeWidth="3.5" strokeLinecap="round" />
      </Top>
      <Name p={[62, 62, 0]} fill={LINE}>0 9 * * 1</Name>
    </>
  ),
  secrets: () => (
    <>
      <Box x={-48} y={-48} w={96} d={96} h={48} c={CELL} />
      <Lift><Box x={-48} y={-48} z={60} w={96} d={96} h={12} c={BLUE} /><Top p={[0, 6, 72]}><T s={15} fill={ON_PALE} mid code>••••••</T></Top></Lift>
      <Left p={[-40, 48, 26]}><T s={9.5} code fill={LINE}>secret://NAME</T></Left>
    </>
  ),
  webhooks: () => (
    <>
      <Box x={-105} y={-25} w={60} d={60} h={26} c={BLUE} /><Box x={45} y={-25} w={60} d={60} h={26} c={CELL} />
      <Path d={[[-45, -10, 14], [45, -10, 14]]} /><Path d={[[45, 20, 14], [-45, 20, 14]]} dash="3 4" />
      <Lift><Box x={-10} y={-20} z={20} w={20} d={20} h={12} c={PALE} /></Lift>
      <Name p={[-75, 55, 0]}>your project</Name><Name p={[75, 45, 0]}>their system</Name>
    </>
  ),
  runs: () => (
    <>
      <Box x={-110} y={-18} w={220} d={44} h={10} c={DARK} />
      {[[-100, DEEP], [-55, DEEP], [-10, STOP], [72, DEEP]].map(([x, c]) => <Box key={x} x={x} y={-10} z={10} w={28} d={28} h={20} c={c} />)}
      <Lift><Box x={28} y={-10} z={26} w={28} d={28} h={20} c={PALE} /><Tick p={[42, 4, 46]} /></Lift>
    </>
  ),
  logs: () => (
    <>
      <Box x={-80} y={-60} w={160} d={120} h={10} c={DARK} />
      {[["200 GET /rest", CELL], ["201 POST /auth", CELL], ["500 POST /hook", STOP], ["200 GET /rest", CELL]].map(([t, c], i) => (
        <g key={i}><Box x={-70} y={-50 + i * 27} z={c === STOP ? 24 : 10} w={140} d={20} h={5} c={c} /><Top p={[-62, -36 + i * 27, c === STOP ? 29 : 15]}><T s={10} code fill={c === STOP ? ON_PALE : INK}>{t}</T></Top></g>
      ))}
    </>
  ),
  traffic: () => (
    <>
      <Box x={-100} y={-24} w={200} d={48} h={6} c={DARK} />
      {[22, 34, 28, 52, 44, 70, 58].map((h, i) => <Box key={i} x={-92 + i * 27} y={-12} z={6} w={18} d={24} h={h} c={i === 5 ? PALE : DEEP} />)}
    </>
  ),
  usage: () => (
    <>
      {[["requests", 52], ["storage", 30], ["connections", 68]].map(([t, h], i) => (
        <g key={t}><Box x={-85 + i * 62} y={-22 - i * 10} w={38} d={38} h={h} c={i === 2 ? BLUE : CELL} />
          <Path d={[[-85 + i * 62, 16 - i * 10, 0], [-85 + i * 62, 16 - i * 10, 82]]} dash="2 4" /><Top p={[-85 + i * 62, -22 - i * 10, 82]}><rect width="38" height="38" fill="none" stroke={LINE} strokeDasharray="3 3" /></Top>
          <Name p={[-66 + i * 62, 36 - i * 10, -6]}>{t}</Name></g>
      ))}
    </>
  ),
  backups: () => (
    <>
      {[0, 1, 2].map((i) => <Box key={i} x={-95} y={-30} z={i * 20} w={66} d={66} h={14} c={i === 2 ? BLUE : CELL} />)}
      <Path d={[[-28, 3, 20], [30, 3, 20]]} /><Dot p={[30, 3, 20]} />
      <Lift>{[0, 1, 2].map((i) => <Box key={i} x={30} y={-30} z={i * 20 + 6} w={66} d={66} h={14} c={i === 2 ? PALE : DARK} />)}</Lift>
    </>
  ),
  status: () => (
    <>
      {["API", "Sign-in", "Storage"].map((t, r) => (
        <g key={t}>{Array.from({ length: 14 }, (_, i) => <Box key={i} x={-78 + i * 12} y={-48 + r * 40} w={8} d={24} h={r === 1 && i === 9 ? 10 : 18} c={r === 1 && i === 9 ? STOP : i === 13 ? PALE : DEEP} />)}
          <Top p={[-126, -32 + r * 40, 0]}><T s={10} fill={SOFT}>{t}</T></Top></g>
      ))}
    </>
  ),
  audit: () => (
    <>
      <Path d={[[-110, 20, 2], [100, 20, 2]]} />
      {[-90, -38, 14].map((x) => <g key={x}><Box x={x} y={-22} w={30} d={30} h={8} c={CELL} /><Dot p={[x + 15, 20, 2]} /></g>)}
      <Lift><Person x={66} y={-19} z={14} c={PALE} /></Lift><Dot p={[81, 20, 2]} />
      <Name p={[90, 62, 0]}>who, what, when</Name>
    </>
  ),
};

/** The dark stage with one picture on it, drawn round the middle. */
export default function Picture({ name, className, label }) {
  const id = useId().replace(/[^a-zA-Z0-9]/g, "");
  const Art = PICTURES[name] || PICTURES.done;
  return (
    <svg viewBox="-150 -136 300 226" preserveAspectRatio="xMidYMid meet" role="img" aria-label={label} className={className} style={{ background: "#0e1119" }}>
      <filter id={id} x="0" y="0" width="100%" height="100%">
        <feTurbulence type="fractalNoise" baseFrequency="1.1" numOctaves="2" seed="7" stitchTiles="stitch" />
        <feColorMatrix values="0 0 0 0 0  0 0 0 0 0  0 0 0 0 0  0 0 0 -1.5 1.02" />
      </filter>
      {/* the floor: lines in both directions, so a piece stands on something */}
      {Array.from({ length: 13 }, (_, i) => (i - 6) * 46).map((o) => (
        <g key={o} stroke="#8fa8e6" strokeOpacity="0.09"><Path d={[[o, -300], [o, 300]]} stroke="inherit" w={1} /><Path d={[[-300, o], [300, o]]} stroke="inherit" w={1} /></g>
      ))}
      <g transform="translate(0 12)"><Art /></g>
      <rect x="-300" y="-200" width="600" height="400" filter={`url(#${id})`} opacity="0.18" />
    </svg>
  );
}
