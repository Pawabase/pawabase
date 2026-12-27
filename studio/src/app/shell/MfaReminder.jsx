import { useNavigate, useRouterState } from "@tanstack/react-router";
import { useEffect, useRef, useState } from "react";
import { account, getSession, onSession, who } from "@/app/cloud/pawabase";
import { Badge, Button, Dialog } from "@/shared/ui";
import { Icon } from "@/shared/dashboard/icons";

const LATER = "pawabase.mfa.remind-at";
const DAY = 24 * 60 * 60 * 1000;

function readLater() {
  try { return JSON.parse(localStorage.getItem(LATER) || "null"); } catch { return null; }
}

/** True when this person asked to be reminded, and that day has not passed. */
export function mfaSnoozed(userId, now = Date.now(), saved = readLater()) {
  return Boolean(saved && saved.id === userId && saved.until > now);
}

/** Pages for people who are not signed in, or who are mid-way through another product's flow: the reminder never appears on them. */
const QUIET_PAGES = ["/login", "/signup", "/forgot", "/reset", "/verify", "/confirm-email", "/auth/callback", "/pricing", "/privacy", "/terms", "/acceptable-use", "/security", "/connect", "/claim"];
export function mfaQuietPage(path) {
  return QUIET_PAGES.some((page) => path === page || path.startsWith(`${page}/`));
}

function snooze(userId) {
  try { localStorage.setItem(LATER, JSON.stringify({ id: userId, until: Date.now() + DAY })); } catch { /* still close; the next sign-in can ask again */ }
}

/** Keep asking until "Remind me in 1 day" is clicked. That click waits 24 hours, in this browser only. */
function MfaPrompt({ onSetup, tick = "" }) {
  const [open, setOpen] = useState(false);
  const [userId, setUserId] = useState(null);
  const mfaOff = useRef(false);
  const userIdRef = useRef(null);

  useEffect(() => {
    let alive = true;
    const look = () => {
      if (!alive) return;
      const me = getSession() ? who() : null;
      // Signed out (or the session ended): nothing to remind, and a card that was open must go.
      if (!me?.id) { mfaOff.current = false; setUserId(null); setOpen(false); return; }
      const path = window.location.pathname;
      if (mfaSnoozed(me.id) || mfaQuietPage(path) || path.includes("/account")) { setOpen(false); return; }
      if (mfaOff.current && userIdRef.current === me.id) { setUserId(me.id); setOpen(true); return; }
      account.get().then((profile) => {
        if (!alive || getSession() === null || who()?.id !== me.id || mfaSnoozed(me.id)) return;
        if (profile?.mfa?.enabled) { mfaOff.current = false; setOpen(false); return; }
        mfaOff.current = true;
        userIdRef.current = me.id;
        setUserId(me.id);
        const now = window.location.pathname;
        if (!now.includes("/account") && !mfaQuietPage(now)) setOpen(true);
      }).catch(() => {});
    };
    look();
    const stop = onSession(look);
    window.addEventListener("popstate", look);
    window.addEventListener("locationchange", look);
    window.addEventListener("hashchange", look);
    return () => {
      alive = false;
      stop();
      window.removeEventListener("popstate", look);
      window.removeEventListener("locationchange", look);
      window.removeEventListener("hashchange", look);
    };
  }, [tick]);

  const later = () => {
    if (userId) snooze(userId);
    mfaOff.current = false;
    setOpen(false);
  };
  const setup = () => {
    setOpen(false);
    onSetup();
  };

  if (!open) return null;
  return (
    <Dialog
      title="Turn on two-step verification"
      subtitle="A password alone can open this account."
      icon="secrets"
      onClose={later}
      footer={(
        <>
          <Button variant="ghost" onClick={later}>Remind me in 1 day</Button>
          <Button variant="primary" onClick={setup}>Set up</Button>
        </>
      )}
    >
      <ul className="flex flex-col">
        <li className="flex items-center gap-3 py-3">
          <Icon name="secrets" size={16} className="shrink-0 text-muted" />
          <span className="min-w-0 flex-1"><b className="block text-body font-semibold">Password</b><span className="text-ui-sm text-muted">How you sign in today.</span></span>
          <Badge tone="ok" dot>On</Badge>
        </li>
        <li className="flex items-center gap-3 border-t border-line py-3">
          <Icon name="keys" size={16} className="shrink-0 text-muted" />
          <span className="min-w-0 flex-1"><b className="block text-body font-semibold">Authenticator app</b><span className="text-ui-sm text-muted">A code from 1Password, Authy or Google Authenticator.</span></span>
          <Badge tone="warn" dot>Off</Badge>
        </li>
      </ul>
    </Dialog>
  );
}

/** The signed-in dashboard. */
export function MfaReminder() {
  const navigate = useNavigate();
  const path = useRouterState({ select: (s) => s.location.pathname });
  if (mfaQuietPage(path)) return null;  // signed-out visitors, and people mid-way through another product's sign-in or a claim, are not interrupted
  return <MfaPrompt tick={path} onSetup={() => navigate({ to: "/account" })} />;
}

/** Studio is its own page, so the same reminder cannot use the dashboard router. */
export function StudioMfaReminder() {
  return <MfaPrompt onSetup={() => {
    const org = who()?.org || window.location.pathname.split("/").filter(Boolean)[0];
    if (org) window.location.assign(`/${org}/account`);
  }} />;
}
