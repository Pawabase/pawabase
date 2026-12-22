// Small pieces the Mail pages share.

import { useEffect, useRef, useState } from "react";
import { Icon } from "@/shared/components/icons";
import { Badge } from "@/shared/components/ui";
import { LEVEL_ORDER } from "@/features/mail/editor/checks";

export const CHECK_TONES = { error: "red", warn: "yellow", info: "" };
const LEVEL_LABEL = { error: "Fix", warn: "Check", info: "Note" };

/** Checks, grouped, most serious first. */
export function CheckList({ checks }) {
  if (!checks.length) {
    return (
      <div className="flex flex-col items-center gap-2 px-2.5 py-7 text-center text-ui-sm text-muted">
        <Icon name="check" size={20} className="text-ok" />
        <p>Nothing to fix. The email reads well, links work and every value has a sample.</p>
      </div>
    );
  }
  const groups = [...new Set(checks.map((c) => c.group))];
  return (
    <div className="flex flex-col gap-4">
      {groups.map((group) => (
        <div key={group} className="flex flex-col gap-1.5 [&>b]:text-2xs [&>b]:tracking-[0.06em] [&>b]:text-muted [&>b]:uppercase">
          <b>{group}</b>
          {checks.filter((c) => c.group === group).sort((a, b) => LEVEL_ORDER[a.level] - LEVEL_ORDER[b.level]).map((c, i) => (
            <div key={i} className={`flex items-start gap-2 rounded-control border border-line px-2.5 py-[9px] text-ui-sm [&_small]:mt-0.5 [&_small]:block [&_small]:text-caption [&_small]:text-muted [&.error]:border-danger/40 ${c.level}`}>
              <Badge tone={CHECK_TONES[c.level]}>{LEVEL_LABEL[c.level]}</Badge>
              <span>
                {c.message}
                {c.detail && <small>{c.detail}</small>}
              </span>
            </div>
          ))}
        </div>
      ))}
    </div>
  );
}

const STATUS = {
  sent: ["Sent", "green"], suppressed: ["Suppressed", "yellow"], failed: ["Failed", "red"], scheduled: ["Scheduled", "blue"],
  sending: ["Sending", "blue"], canceled: ["Canceled", ""],
};

export function MailStatus({ value }) {
  const [label, tone] = STATUS[value] || [value, ""];
  return <Badge tone={tone} dot={false}>{label}</Badge>;
}

/** A rendered email, scaled down to fit a card. Only drawn once it scrolls into view. */
export function Thumbnail({ html, height = 220 }) {
  const box = useRef(null);
  const [seen, setSeen] = useState(false);
  useEffect(() => {
    if (!box.current) return undefined;
    const observer = new IntersectionObserver(([entry]) => entry.isIntersecting && setSeen(true), { rootMargin: "200px" });
    observer.observe(box.current);
    return () => observer.disconnect();
  }, []);
  return (
    <div className="relative overflow-hidden bg-[#FCF8F5] [&_iframe]:pointer-events-none [&_iframe]:absolute [&_iframe]:top-0 [&_iframe]:left-0 [&_iframe]:h-[250%] [&_iframe]:w-[250%] [&_iframe]:origin-top-left [&_iframe]:scale-[0.4] [&_iframe]:border-0 [&_iframe]:bg-[#FCF8F5]" ref={box} style={{ height }}>
      {seen && html ? <iframe title="Template preview" sandbox="" srcDoc={html} tabIndex={-1} scrolling="no" /> : <div className="grid h-full place-items-center text-xs text-[#70757D]">{html ? "" : "No content yet"}</div>}
    </div>
  );
}
