import { useState } from "react";
import { count } from "@/lib/format";

export type Bar = { at: string; total: number; bad: number; note?: string };
/** Bars over time: what went well in ink, what failed in red on top of it. */
export function Bars({ data, height = 160, unit }: { data: Bar[]; height?: number; unit: string }) {
  const [over, setOver] = useState<number | null>(null);
  const most = Math.max(4, ...data.map((bar) => bar.total));
  const time = (at: string) => new Date(at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  const chosen = over === null ? null : data[over];
  return (
    <div className="relative" onPointerLeave={() => setOver(null)}>
      <div className="flex items-end gap-px border-b border-line-strong sm:gap-[3px]" style={{ height }} role="img" aria-label={`${unit}, ${count(data.reduce((sum, bar) => sum + bar.total, 0))} in all`}>
        {data.map((bar, i) => (
          <div key={bar.at} className="flex h-full min-w-0 flex-1 flex-col justify-end" onPointerEnter={() => setOver(i)}>
            {bar.bad > 0 && <div className="mb-px rounded-t-[2px] bg-danger" style={{ height: Math.max(2, (bar.bad / most) * height) }} />}
            <div className={over === i ? "bg-fg" : "bg-fg/30"} style={{ height: bar.total - bar.bad > 0 ? Math.max(2, ((bar.total - bar.bad) / most) * (height - 8)) : 0, borderRadius: bar.bad ? 0 : "2px 2px 0 0" }} />
          </div>
        ))}
      </div>
      <div className="mt-1.5 flex justify-between text-2xs text-faint tabular-nums"><span>{data[0] && time(data[0].at)}</span><span>{data.length > 0 && time(data[data.length - 1]!.at)}</span></div>
      {chosen && over !== null && (
        <div className="floating pointer-events-none absolute top-0 z-10 px-2.5 py-1.5 text-xs whitespace-nowrap tabular-nums" style={over > data.length / 2 ? { right: `${100 - (over / data.length) * 100 + 1}%` } : { left: `${((over + 1) / data.length) * 100 + 1}%` }}>
          <div className="text-faint">{time(chosen.at)}</div><div>{count(chosen.total)} {unit}</div>{chosen.bad > 0 && <div className="text-danger">{count(chosen.bad)} failed</div>}{chosen.note && <div className="text-faint">{chosen.note}</div>}
        </div>
      )}
    </div>
  );
}
