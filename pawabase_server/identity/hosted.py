"""The hosted sign-in pages: what they look like (branding), what sign-up asks for, and the HTML that is served.

Branding is a small, closed set of design tokens, wording and form fields, never markup. Every value is validated here and escaped when
rendered, so an environment's owner cannot put script or a look-alike form on a page served from the gateway's address.
"""

from __future__ import annotations

import html
import json
import re
from typing import Any
from urllib.parse import urlsplit

from pawabase_server.identity import legal as legal_documents
from pawabase_server.identity import signup_form

COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")
SLUG = re.compile(r"^[a-z][a-z0-9_]{0,31}$")

FONTS = {
    "system": 'ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto, sans-serif',
    "rounded": 'ui-rounded, "SF Pro Rounded", "Nunito", system-ui, sans-serif',
    "serif": 'ui-serif, Georgia, "Times New Roman", serif',
    "mono": 'ui-monospace, "SF Mono", Menlo, Consolas, monospace',
}

FIELD_TYPES = ("text", "tel", "textarea", "select", "checkbox")

DEFAULTS: dict[str, Any] = {
    "name": "",
    "logo_url": "",
    "logo_bucket": "",
    "primary": "#6d5bd0",
    "background": "#f3f1fb",
    "card": "#ffffff",
    "text": "#1f1b2e",
    "radius": 14,
    "font": "system",
    "theme": "light",
    "layout": "split",
    "tagline": "",
    "hero_url": "",
    "login_title": "Welcome back",
    "login_button": "Sign in",
    "signup_button": "Create account",
    "forgot_title": "Reset your password",
    "forgot_subtitle": "Enter your email address and we'll send you a link to choose a new password.",
    "reset_title": "Choose a new password",
    "reset_subtitle": "Pick something you haven't used before.",
    "custom_css": "",
    "login_subtitle": "",
    "signup_title": "Create your account",
    "signup_subtitle": "",
    "terms_url": "",
    "privacy_url": "",
    "footer": "",
    "signup_fields": [],
}

LIMITS = {
    "name": 80,
    "tagline": 140,
    "login_title": 80,
    "login_button": 40,
    "signup_button": 40,
    "forgot_title": 80,
    "forgot_subtitle": 200,
    "reset_title": 80,
    "reset_subtitle": 200,
    "custom_css": 8000,
    "login_subtitle": 200,
    "signup_title": 80,
    "signup_subtitle": 200,
    "footer": 200,
    "logo_url": 2048,
    "logo_bucket": 63,
    "hero_url": 2048,
    "terms_url": 2048,
    "privacy_url": 2048,
}
URLS = ("logo_url", "hero_url", "terms_url", "privacy_url")
COLORS = ("primary", "background", "card", "text")
MAX_FIELDS = 8


def _safe_url(value: str) -> bool:
    parts = urlsplit(value)
    if parts.scheme == "https" and parts.netloc:
        return True
    return parts.scheme == "http" and parts.hostname in ("localhost", "127.0.0.1")


def clean_fields(raw: Any, problems: list[str]) -> list[dict[str, Any]]:
    """The extra questions sign-up asks: ``[{key, label, type, required, placeholder, help, options}]``."""
    if not isinstance(raw, list):
        problems.append("signup_fields must be a list")
        return []
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw[:MAX_FIELDS]:
        if not isinstance(item, dict):
            problems.append("each sign-up field must be an object")
            continue
        key, label = item.get("key"), str(item.get("label") or "").strip()
        kind = item.get("type", "text")
        if (
            not isinstance(key, str)
            or not SLUG.match(key)
            or key in seen
            or key in ("email", "password")
        ):
            problems.append(
                f"sign-up field key {key!r} must be unique lowercase letters, digits and underscores"
            )
            continue
        if not label or len(label) > 80:
            problems.append(f"sign-up field {key} needs a label of up to 80 characters")
            continue
        if kind not in FIELD_TYPES:
            problems.append(f"sign-up field {key}: type must be one of {', '.join(FIELD_TYPES)}")
            continue
        field: dict[str, Any] = {
            "key": key,
            "label": label,
            "type": kind,
            "required": bool(item.get("required")),
        }
        for extra in ("placeholder", "help"):
            if item.get(extra):
                field[extra] = str(item[extra])[:160]
        if kind == "select":
            options = [str(o)[:80] for o in (item.get("options") or []) if str(o).strip()][:20]
            if not options:
                problems.append(f"sign-up field {key} needs at least one option")
                continue
            field["options"] = options
        seen.add(key)
        out.append(field)
    return out


def clean_branding(raw: Any, *, strict: bool = False) -> dict[str, Any]:
    """The branding that may be stored or rendered. ``strict`` raises ``ValueError`` listing every problem; otherwise bad values are dropped."""
    source = raw if isinstance(raw, dict) else {}
    out: dict[str, Any] = {}
    problems: list[str] = []
    for key in DEFAULTS:
        if key not in source or source[key] in (None, ""):
            continue
        value = source[key]
        if key in COLORS:
            if isinstance(value, str) and COLOR.match(value):
                out[key] = value.lower()
            else:
                problems.append(f"{key} must be a colour like #6d5bd0")
        elif key == "radius":
            if isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value <= 28:
                out[key] = int(value)
            else:
                problems.append("radius must be a number from 0 to 28")
        elif key == "font":
            if value in FONTS:
                out[key] = value
            else:
                problems.append(f"font must be one of {', '.join(FONTS)}")
        elif key == "theme":
            if value in ("light", "dark", "auto"):
                out[key] = value
            else:
                problems.append("theme must be light, dark or auto")
        elif key == "layout":
            if value in ("split", "center"):
                out[key] = value
            else:
                problems.append("layout must be split or center")
        elif key == "signup_fields":
            out[key] = clean_fields(value, problems)
        elif key == "custom_css":
            css = clean_css(value) if isinstance(value, str) else None
            if css is None:
                problems.append(
                    "custom_css must be plain CSS up to 8000 characters, without @import, url(), escapes or unbalanced braces"
                )
            else:
                out[key] = css
        elif key in URLS:
            if isinstance(value, str) and len(value) <= LIMITS[key] and _safe_url(value):
                out[key] = value
            else:
                problems.append(f"{key} must be an https address")
        elif isinstance(value, str) and len(value) <= LIMITS.get(key, 200):
            out[key] = value
        else:
            problems.append(f"{key} must be text up to {LIMITS.get(key, 200)} characters")
    if strict and problems:
        raise ValueError("; ".join(problems))
    return out


def resolved(raw: Any) -> dict[str, Any]:
    return {**DEFAULTS, **clean_branding(raw)}


def validate_signup(
    branding: Any, fields: dict[str, Any], accepted_terms: bool, form: Any = None
) -> tuple[dict[str, Any], str | None, list[str]]:
    """Check a sign-up's answers against the configured form and terms.

    Returns ``(metadata to store, name if one was asked for, problems)``. Unknown keys are ignored, never stored.
    """
    collected = signup_form.collect(form, fields, resolved(branding)["signup_fields"])
    problems = list(collected.problems)
    if refusal := terms_problem(branding, accepted_terms):
        problems.append(refusal)
    return collected.metadata, collected.name, problems


#: Pages served live, and the extra states Studio previews (and shows the source of) so every screen can be designed.
PAGES = ("login", "signup", "forgot", "reset")

#: The second-factor steps of a hosted sign-in: answering a challenge, and enrolling when the directory requires a second factor.
SETUP_JS = r"""
let setup = null;
function codeField(label, hint) {
  return '<div class="fld"><label class="lab" for="code">' + label + '</label><input id="code" name="code" class="code" inputmode="numeric" autocomplete="one-time-code" placeholder="123456" required autofocus>' + (hint ? '<small>' + hint + '</small>' : '') + '</div>';
}
function clearChrome() {
  ['.links', '#magic', '#emailcode', '#passkey', '.social', '.or'].forEach((q) => document.querySelectorAll(q).forEach((e) => e.remove()));
}
function showChallenge(j) {
  clearChrome();
  mfa = j.mfa_token; setup = null;
  const factors = j.factors || [];
  const emailOnly = factors.includes('email') && !factors.includes('totp');
  const both = factors.includes('email') && factors.includes('totp');
  const backup = factors.includes('recovery_code');
  let html = codeField('Verification code', emailOnly ? 'We emailed you a 6-digit code.' : (factors.includes('totp') ? 'From your authenticator app' + (backup ? ', or one of your backup codes.' : '.') : 'Enter a backup code.'));
  if (REMEMBER) html += '<div class="fld"><label class="check"><input type="checkbox" name="remember_device"><span>Don’t ask again on this device for ' + REMEMBER + ' days</span></label></div>';
  html += '<button class="primary" type="submit"><span>Verify</span></button>';
  if (both || emailOnly) html += '<button class="ghost" type="button" id="send-code">Email me a code</button>';
  form.innerHTML = html;
  const h = document.querySelector('h1'); if (h) h.textContent = 'Two-step verification';
  const sub = document.querySelector('p.sub'); if (sub) sub.remove();
  say(emailOnly ? 'We emailed a code to your address.' : '');
  const send = document.getElementById('send-code');
  if (send) send.addEventListener('click', async () => { try { await post('/mfa/send', { mfa_token: mfa }); say('We emailed you a code.'); } catch (e) { say(e.message, true); } });
}
function showSetup(j) {
  clearChrome();
  mfa = null;
  const methods = j.methods || ['totp'];
  const token = j.mfa_token;
  const h = document.querySelector('h1'); if (h) h.textContent = 'Secure your account';
  const sub = document.querySelector('p.sub'); if (sub) sub.remove();
  const choose = () => {
    setup = null;
    let html = '<p class="sub" style="margin:0">Your administrator requires a second step when you sign in. Choose how you want to get your codes.</p>';
    if (methods.includes('totp')) html += '<button class="primary" type="button" data-m="totp"><span>Use an authenticator app</span></button>';
    if (methods.includes('email')) html += '<button class="primary" type="button" data-m="email" style="margin-top:0"><span>Email me a code</span></button>';
    form.innerHTML = html;
    form.querySelectorAll('[data-m]').forEach((b) => b.addEventListener('click', () => start(b.dataset.m)));
    say('');
    if (methods.length === 1) start(methods[0]);
  };
  const start = async (method) => {
    try {
      const r = await post('/mfa/start', { mfa_token: token, method });
      let html = '';
      if (method === 'totp') html += '<p class="sub" style="margin:0">Add this key to your authenticator app (Google Authenticator, 1Password, Authy…), then enter the code it shows.</p><div class="fld"><label class="lab">Setup key</label><input readonly value="' + r.secret + '" onfocus="this.select()" style="font-family:ui-monospace,monospace"><small><a href="' + r.otpauth_uri + '">Open in your authenticator app</a></small></div>';
      else html += '<p class="sub" style="margin:0">We sent a 6-digit code to ' + r.sent_to + '.</p>';
      html += codeField('Code', '') + '<button class="primary" type="submit"><span>Turn on two-step verification</span></button>';
      form.innerHTML = html;
      setup = { submit: async (fd) => {
        const j2 = await post('/mfa/finish', { mfa_token: token, code: fd.get('code') });
        if (j2.recovery_codes && j2.recovery_codes.length) return showCodes(j2);
        done(j2);
      } };
      say('');
    } catch (e) { say(e.message, true); }
  };
  const showCodes = (j2) => {
    setup = null;
    const h2 = document.querySelector('h1'); if (h2) h2.textContent = 'Save your backup codes';
    const items = j2.recovery_codes.map((c) => '<code style="display:block;padding:6px 0;font-size:15px">' + c + '</code>').join('');
    form.innerHTML = '<p class="sub" style="margin:0">Each code works once, if you lose your phone. Keep them somewhere safe: they are not shown again.</p><div style="padding:12px 16px;border:1px solid var(--line);border-radius:var(--radius)">' + items + '</div><button class="primary" type="button" id="codes-done"><span>I have saved them</span></button>';
    document.getElementById('codes-done').addEventListener('click', () => done(j2));
  };
  choose();
}
"""
PREVIEW_PAGES = (*PAGES, "mfa", "check-email", "signed-in", "error")

CSS_FORBIDDEN = re.compile(
    r"@import|@charset|url\s*\(|expression\s*\(|behavior\s*:|-moz-binding|javascript:|</?style|<!--|\\",
    re.I,
)


def clean_css(value: str) -> str | None:
    """Custom CSS for the hosted pages, or ``None`` when it could do more than style: no imports, no ``url()``, no escapes."""
    if len(value) > LIMITS["custom_css"] or CSS_FORBIDDEN.search(value):
        return None
    if value.count("{") != value.count("}"):
        return None
    return value


EXTRA_METHODS_JS = """
let codeFor = null;
const codeButton = document.getElementById('emailcode');
if (codeButton) codeButton.addEventListener('click', async () => {
  const email = form.querySelector('input[name=email]').value.trim();
  if (!email || !email.includes('@')) { say('Enter your email address first.', true); return; }
  if (preview) { say('This is a preview. Nothing is sent.'); return; }
  try {
    await post('/code', { email });
    codeFor = email;
    form.innerHTML = '<div class="fld"><label class="lab" for="code-input">Code from your email</label><input id="code-input" class="code" inputmode="numeric" autocomplete="one-time-code" maxlength="10" required autofocus><small>We sent a code to ' + email.replace(/[<>&"]/g, '') + '. It works for 10 minutes.</small></div><button class="primary" type="submit"><span>Sign in</span></button>';
    ['magic', 'emailcode', 'passkey'].forEach((id) => { const b = document.getElementById(id); if (b) b.remove(); });
    say('');
    form.querySelector('#code-input').focus();
  } catch (error) { say(error.message, true); }
});
function b64uToBuffer(text) {
  const padded = text.replace(/-/g, '+').replace(/_/g, '/') + '='.repeat((4 - (text.length % 4)) % 4);
  const raw = atob(padded); const out = new Uint8Array(raw.length);
  for (let i = 0; i < raw.length; i++) out[i] = raw.charCodeAt(i);
  return out.buffer;
}
function bufferToB64u(buffer) {
  let text = ''; new Uint8Array(buffer).forEach((b) => { text += String.fromCharCode(b); });
  return btoa(text).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}
const passkeyButton = document.getElementById('passkey');
if (passkeyButton) passkeyButton.addEventListener('click', async () => {
  if (preview) { say('This is a preview. Nothing is sent.'); return; }
  if (!window.PublicKeyCredential) { say('This browser cannot use passkeys.', true); return; }
  say('');
  try {
    const begun = await post('/passkey/options', {});
    const options = { ...begun.options, challenge: b64uToBuffer(begun.options.challenge) };
    if (options.allowCredentials) options.allowCredentials = options.allowCredentials.map((c) => ({ ...c, id: b64uToBuffer(c.id) }));
    const credential = await navigator.credentials.get({ publicKey: options });
    const r = credential.response;
    done(await post('/passkey/verify', { ticket: begun.ticket, credential: {
      id: credential.id, rawId: bufferToB64u(credential.rawId), type: credential.type,
      response: { clientDataJSON: bufferToB64u(r.clientDataJSON), authenticatorData: bufferToB64u(r.authenticatorData), signature: bufferToB64u(r.signature), userHandle: r.userHandle ? bufferToB64u(r.userHandle) : null },
      clientExtensionResults: credential.getClientExtensionResults ? credential.getClientExtensionResults() : {},
    } }));
  } catch (error) { say(error.name === 'NotAllowedError' ? 'Passkey sign-in was cancelled.' : error.message, true); }
});
"""

SOCIAL_ICONS = {
    "google": '<svg viewBox="0 0 24 24" width="18" height="18"><path fill="#4285F4" d="M23.5 12.3c0-.8-.1-1.5-.2-2.3H12v4.4h6.5a5.6 5.6 0 0 1-2.4 3.7v3h3.9c2.3-2.1 3.5-5.2 3.5-8.8z"/><path fill="#34A853" d="M12 24c3.2 0 6-1.1 7.9-2.9l-3.9-3c-1.1.7-2.5 1.2-4 1.2-3.1 0-5.7-2.1-6.6-4.9H1.4v3.1A12 12 0 0 0 12 24z"/><path fill="#FBBC05" d="M5.4 14.4a7.2 7.2 0 0 1 0-4.8V6.5H1.4a12 12 0 0 0 0 11z"/><path fill="#EA4335" d="M12 4.8c1.8 0 3.3.6 4.6 1.8l3.4-3.4A12 12 0 0 0 1.4 6.5l4 3.1C6.3 6.9 8.9 4.8 12 4.8z"/></svg>',
    "github": '<svg viewBox="0 0 24 24" width="18" height="18" fill="currentColor"><path d="M12 .3a12 12 0 0 0-3.8 23.4c.6.1.8-.3.8-.6v-2c-3.3.7-4-1.6-4-1.6-.6-1.4-1.4-1.8-1.4-1.8-1-.7.1-.7.1-.7 1.2.1 1.8 1.2 1.8 1.2 1 1.8 2.8 1.3 3.5 1 .1-.8.4-1.3.7-1.6-2.7-.3-5.5-1.3-5.5-6 0-1.2.5-2.3 1.3-3.1-.2-.4-.6-1.6 0-3.2 0 0 1-.3 3.3 1.2a11.500 11.500 0 0 1 6 0c2.300-1.500 3.300-1.200 3.300-1.200.7 1.600.2 2.800.1 3.200.8.800 1.300 1.900 1.300 3.100 0 4.600-2.800 5.600-5.500 5.900.4.400.8 1.100.8 2.200v3.300c0 .3.2.7.8.6A12 12 0 0 0 12 .3"/></svg>',
    "microsoft": '<svg viewBox="0 0 24 24" width="18" height="18"><path fill="#F25022" d="M1 1h10.5v10.5H1z"/><path fill="#7FBA00" d="M12.5 1H23v10.5H12.5z"/><path fill="#00A4EF" d="M1 12.5h10.5V23H1z"/><path fill="#FFB900" d="M12.5 12.5H23V23H12.5z"/></svg>',
    "discord": '<svg viewBox="0 0 24 24" width="18" height="18" fill="#5865F2"><path d="M20.3 4.4A19.800 19.800 0 0 0 15.400 2.900l-.6 1.200a18.300 18.300 0 0 0-5.500 0L8.700 2.900a19.700 19.700 0 0 0-4.900 1.500C.7 9 0 13.500.3 17.900a19.900 19.900 0 0 0 6 3l1.300-2.100c-.7-.3-1.400-.6-2-1l.5-.4a14.200 14.200 0 0 0 12.200 0l.5.4c-.6.400-1.300.7-2 1l1.300 2.100a19.800 19.800 0 0 0 6-3c.4-5.100-.7-9.600-3.800-13.500zM8 15.200c-1.200 0-2.100-1.100-2.100-2.400s.9-2.400 2.100-2.400 2.100 1.100 2.100 2.400-.9 2.400-2.100 2.400zm8 0c-1.200 0-2.100-1.100-2.100-2.400s.9-2.400 2.100-2.400 2.100 1.100 2.100 2.400-.9 2.400-2.100 2.400z"/></svg>',
    "gitlab": '<svg viewBox="0 0 24 24" width="18" height="18" fill="#FC6D26"><path d="m23.6004 9.5927-.0337-.0862L20.3.9814a.851.851 0 0 0-.3362-.405.8748.8748 0 0 0-.9997.0539.8748.8748 0 0 0-.29.4399l-2.2055 6.748H7.5375l-2.2057-6.748a.8573.8573 0 0 0-.29-.4412.8748.8748 0 0 0-.9997-.0537.8585.8585 0 0 0-.3362.4049L.4332 9.5015l-.0325.0862a6.0657 6.0657 0 0 0 2.0119 7.0105l.0113.0087.03.0213 4.976 3.7264 2.462 1.8633 1.4995 1.1321a1.0085 1.0085 0 0 0 1.2197 0l1.4995-1.1321 2.4619-1.8633 5.006-3.7489.0125-.01a6.0682 6.0682 0 0 0 2.0094-7.003z"/></svg>',
    "linkedin": '<svg viewBox="0 0 24 24" width="18" height="18" fill="#0A66C2"><path d="M20.447 20.452h-3.554v-5.569c0-1.328-.027-3.037-1.852-3.037-1.853 0-2.136 1.445-2.136 2.939v5.667H9.351V9h3.414v1.561h.046c.477-.9 1.637-1.85 3.37-1.85 3.601 0 4.267 2.37 4.267 5.455v6.286zM5.337 7.433c-1.144 0-2.063-.926-2.063-2.065 0-1.138.92-2.063 2.063-2.063 1.14 0 2.064.925 2.064 2.063 0 1.139-.925 2.065-2.064 2.065zm1.782 13.019H3.555V9h3.564v11.452zM22.225 0H1.771C.792 0 0 .774 0 1.729v20.542C0 23.227.792 24 1.771 24h20.451C23.2 24 24 23.227 24 22.271V1.729C24 .774 23.2 0 22.222 0h.003z"/></svg>',
    "slack": '<svg viewBox="0 0 24 24" width="18" height="18" fill="currentColor"><path d="M5.042 15.165a2.528 2.528 0 0 1-2.52 2.523A2.528 2.528 0 0 1 0 15.165a2.527 2.527 0 0 1 2.522-2.52h2.52v2.52zM6.313 15.165a2.527 2.527 0 0 1 2.521-2.52 2.527 2.527 0 0 1 2.521 2.52v6.313A2.528 2.528 0 0 1 8.834 24a2.528 2.528 0 0 1-2.521-2.522v-6.313zM8.834 5.042a2.528 2.528 0 0 1-2.521-2.52A2.528 2.528 0 0 1 8.834 0a2.528 2.528 0 0 1 2.521 2.522v2.52H8.834zM8.834 6.313a2.528 2.528 0 0 1 2.521 2.521 2.528 2.528 0 0 1-2.521 2.521H2.522A2.528 2.528 0 0 1 0 8.834a2.528 2.528 0 0 1 2.522-2.521h6.312zM18.956 8.834a2.528 2.528 0 0 1 2.522-2.521A2.528 2.528 0 0 1 24 8.834a2.528 2.528 0 0 1-2.522 2.521h-2.522V8.834zM17.688 8.834a2.528 2.528 0 0 1-2.523 2.521 2.527 2.527 0 0 1-2.52-2.521V2.522A2.527 2.527 0 0 1 15.165 0a2.528 2.528 0 0 1 2.523 2.522v6.312zM15.165 18.956a2.528 2.528 0 0 1 2.523 2.522A2.528 2.528 0 0 1 15.165 24a2.527 2.527 0 0 1-2.52-2.522v-2.522h2.52zM15.165 17.688a2.527 2.527 0 0 1-2.52-2.523 2.526 2.526 0 0 1 2.52-2.52h6.313A2.527 2.527 0 0 1 24 15.165a2.528 2.528 0 0 1-2.522 2.523h-6.313z"/></svg>',
    "facebook": '<svg viewBox="0 0 24 24" width="18" height="18" fill="#0866FF"><path d="M9.101 23.691v-7.98H6.627v-3.667h2.474v-1.58c0-4.085 1.848-5.978 5.858-5.978.401 0 .955.042 1.468.103a8.68 8.68 0 0 1 1.141.195v3.325a8.623 8.623 0 0 0-.653-.036 26.805 26.805 0 0 0-.733-.009c-.707 0-1.259.096-1.675.309a1.686 1.686 0 0 0-.679.622c-.258.42-.374.995-.374 1.752v1.297h3.919l-.386 2.103-.287 1.564h-3.246v8.245C19.396 23.238 24 18.179 24 12.044c0-6.627-5.373-12-12-12s-12 5.373-12 12c0 5.628 3.874 10.35 9.101 11.647Z"/></svg>',
    "twitch": '<svg viewBox="0 0 24 24" width="18" height="18" fill="#9146FF"><path d="M11.571 4.714h1.715v5.143H11.57zm4.715 0H18v5.143h-1.714zM6 0L1.714 4.286v15.428h5.143V24l4.286-4.286h3.428L22.286 12V0zm14.571 11.143l-3.428 3.428h-3.429l-3 3v-3H6.857V1.714h13.714Z"/></svg>',
    "apple": '<svg viewBox="0 0 24 24" width="18" height="18" fill="currentColor"><path d="M12.152 6.896c-.948 0-2.415-1.078-3.96-1.04-2.04.027-3.91 1.183-4.961 3.014-2.117 3.675-.546 9.103 1.519 12.09 1.013 1.454 2.208 3.09 3.792 3.039 1.52-.065 2.09-.987 3.935-.987 1.831 0 2.35.987 3.96.948 1.637-.026 2.676-1.48 3.676-2.948 1.156-1.688 1.636-3.325 1.662-3.415-.039-.013-3.182-1.221-3.22-4.857-.026-3.04 2.48-4.494 2.597-4.559-1.429-2.09-3.623-2.324-4.39-2.376-2-.156-3.675 1.09-4.61 1.09zM15.53 3.83c.843-1.012 1.4-2.427 1.245-3.83-1.207.052-2.662.805-3.532 1.818-.78.896-1.454 2.338-1.273 3.714 1.338.104 2.715-.688 3.559-1.701"/></svg>',
}

EYE = '<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M2 12s3.600-7 10-7 10 7 10 7-3.600 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/></svg>'
SHIELD = '<svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M12 22s8-3.6 8-10V5.5L12 2 4 5.5V12c0 6.4 8 10 8 10z"/><path d="m9 11.7 2 2 4-4.4"/></svg>'


def _e(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _input(field: dict[str, Any]) -> str:
    key, label = field["key"], _e(field["label"])
    req = " required" if field["required"] else ""
    mark = "" if field["required"] else '<span class="opt">optional</span>'
    help_ = f"<small>{_e(field['help'])}</small>" if field.get("help") else ""
    ph = f' placeholder="{_e(field["placeholder"])}"' if field.get("placeholder") else ""
    kind = field["type"]
    if kind == "checkbox":
        return f'<div class="fld"><label class="check"><input type="checkbox" name="f_{key}"{req}><span>{label}</span></label>{help_}</div>'
    auto = f' autocomplete="{_e(field["auto"])}"' if field.get("auto") else ""
    if kind == "select":
        options = "".join(f'<option value="{_e(o)}">{_e(o)}</option>' for o in field["options"])
        control = (
            f'<select name="f_{key}"{req}{auto}><option value="">Choose…</option>{options}</select>'
        )
    elif kind == "textarea":
        control = f'<textarea name="f_{key}" rows="3"{req}{ph}{auto}></textarea>'
    else:
        html_type = {"tel": "tel", "number": "number", "date": "date", "url": "url"}.get(
            kind, "text"
        )
        bounds = ""
        if kind == "number":
            bounds = "".join(f' {b}="{_e(field[b])}"' for b in ("min", "max") if b in field)
        elif kind == "text":
            bounds = "".join(
                f' {a}length="{_e(int(field[b]))}"'
                for a, b in (("min", "min"), ("max", "max"))
                if b in field
            )
        extra = ' autocapitalize="none" spellcheck="false"' if key == "username" else ""
        control = f'<input type="{html_type}" name="f_{key}"{req}{ph}{auto}{bounds}{extra}>'
    return f'<label class="fld"><span class="lab">{label}{mark}</span>{control}{help_}</label>'


def _password(
    name: str, label: str, autocomplete: str, *, rules: list[tuple[str, str]] | None
) -> str:
    checklist = ""
    if rules is not None:
        items = "".join(f'<li data-rule="{rid}">{_e(text)}</li>' for rid, text in rules)
        checklist = (
            f'<div class="meter" aria-hidden="true"><i></i></div><ul class="rules">{items}</ul>'
        )
    return (
        f'<div class="fld"><label class="lab" for="{name}">{_e(label)}</label><span class="pw"><input id="{name}" name="{name}" type="password" '
        f'autocomplete="{autocomplete}" required><button type="button" class="eye" '
        f'aria-label="Show password" data-eye>{EYE}</button></span>{checklist}</div>'
    )


def _legal_checkbox(docs: list[dict[str, Any]]) -> str:
    required = [d for d in docs if d["required"]]
    if not required:
        return ""
    parts = [
        f'<a href="{_e(d["url"])}" target="_blank" rel="noopener noreferrer">{_e(d["label"])}</a>'
        for d in required
    ]
    joined = parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]
    return f'<div class="fld"><label class="check"><input type="checkbox" name="accepted_terms" required><span>I agree to the {joined}</span></label></div>'


def terms_problem(branding: Any, accepted: bool, legal: Any = None) -> str | None:
    return legal_documents.problem(legal_documents.documents(legal, branding), accepted)


def _fields_html(items: list[dict[str, Any]]) -> str:
    """The questions as HTML, with first and last name side by side."""
    out, index = [], 0
    while index < len(items):
        item = items[index]
        nxt = items[index + 1] if index + 1 < len(items) else None
        if item["key"] == "given_name" and nxt and nxt["key"] == "family_name":
            out.append(f'<div class="pair">{_input(item)}{_input(nxt)}</div>')
            index += 2
            continue
        out.append(_input(item))
        index += 1
    return "".join(out)


def password_rules_list(minimum: int, rules: dict[str, bool] | None) -> list[tuple[str, str]]:
    listed = [("len", f"At least {minimum} characters")]
    for rid, text in (
        ("upper", "An uppercase letter"),
        ("lower", "A lowercase letter"),
        ("digit", "A number"),
        ("symbol", "A symbol"),
    ):
        if (rules or {}).get(rid):
            listed.append((rid, text))
    return listed


def render(
    page: str,
    *,
    env: str,
    project_name: str,
    branding: Any,
    providers: list[str],
    signup_enabled: bool,
    magic_link_enabled: bool,
    query: dict[str, str],
    email_code_enabled: bool = False,
    passkeys_here: bool = False,
    nonce: str,
    base: str,
    preview: bool = False,
    password_min: int = 8,
    password_rules: dict[str, bool] | None = None,
    form: Any = None,
    remember_days: int = 0,
    discover: bool = False,
    legal: Any = None,
    notice: tuple[str, str, str, str] | None = None,
) -> str:
    """One hosted page as HTML. ``base`` is the path the page posts to (``/auth/v1/hosted/<env>``).

    ``form`` is the environment's sign-up form (see ``signup_form``). ``notice`` is ``(title, message, button label, button
    address)``, for the pages that only say something.
    """
    b = resolved(branding)
    docs = legal_documents.documents(legal, branding)
    name = b["name"] or project_name or "Sign in"
    dark, auto = b["theme"] == "dark", b["theme"] == "auto"
    pairs = {k: query.get(k, "") for k in ("redirect_to", "state", "code_challenge", "token")}
    carried = "&".join(f"{k}={_e(v)}" for k, v in pairs.items() if v and k != "token")
    suffix = f"?{carried}" if carried else ""
    identifiers = signup_form.sign_in_with(form)

    title = {
        "login": b["login_title"],
        "signup": b["signup_title"],
        "forgot": b["forgot_title"],
        "reset": b["reset_title"],
        "mfa": "Two-step verification",
    }.get(page, "")
    subtitle = {
        "login": b["login_subtitle"],
        "signup": b["signup_subtitle"],
        "forgot": b["forgot_subtitle"],
        "reset": b["reset_subtitle"],
        "mfa": "Enter the 6-digit code from your authenticator app, or a recovery code.",
    }.get(page, "")
    states = {
        "check-email": (
            "Check your email",
            "We sent you a link. Open it on this device to continue.",
            "Back to sign in",
            f"{base}/login",
        ),
        "signed-in": (
            "You're all set",
            "You can close this window and return to the application.",
            "",
            "",
        ),
        "error": (
            "This sign-in link is not allowed",
            "The app that sent you here is not on this project's list of allowed addresses.",
            "",
            "",
        ),
    }
    if notice is None and page in states:
        notice = states[page]
    if notice:
        title, subtitle = notice[0], notice[1]

    logo = (
        f'<img class="logo" src="{_e(b["logo_url"])}" alt="{_e(name)}">'
        if b["logo_url"]
        else f'<div class="wordmark">{_e(name)}</div>'
    )
    social = "".join(
        f'<a class="social" href="/auth/v1/authorize/{_e(env)}/{_e(p)}?{carried}">{SOCIAL_ICONS.get(p, "")}<span>Continue with {_e(p.title())}</span></a>'
        for p in providers
    )
    divider = '<div class="or"><span>or</span></div>' if social else ""

    extra = ""
    body = ""
    links = ""
    steps = 1
    if notice:
        links = (
            f'<a class="btn-link" href="{_e(notice[3])}">{_e(notice[2])}</a>' if notice[3] else ""
        )
    elif page == "login":
        label = {
            ("email",): "Email",
            ("email", "username"): "Email or username",
            ("email", "phone"): "Email or phone number",
        }.get(tuple(identifiers), "Email, username or phone")
        kind = "email" if identifiers == ["email"] else "text"
        body = (
            f'<div class="fld"><label class="lab" for="email">{label}</label><input id="email" name="email" type="{kind}" autocomplete="username" required autofocus autocapitalize="none" spellcheck="false"></div>'
            + _password("password", "Password", "current-password", rules=None)
            + '<div class="row"><label class="check quiet"><input type="checkbox" name="remember" checked><span>Remember me</span></label>'
            + f'<a href="{base}/forgot{suffix}">Forgot password?</a></div>'
            + '<button class="primary" type="submit"><span>'
            + _e(b["login_button"])
            + "</span></button>"
        )
        links = (
            f'<span>New here? <a href="{base}/signup{suffix}">Create an account</a></span>'
            if signup_enabled
            else ""
        )
        extra = "".join(
            [
                '<button class="ghost" type="button" id="magic">Email me a sign-in link instead</button>'
                if magic_link_enabled
                else "",
                '<button class="ghost" type="button" id="emailcode">Email me a code instead</button>'
                if email_code_enabled
                else "",
                '<button class="ghost" type="button" id="passkey">Sign in with a passkey</button>'
                if passkeys_here
                else "",
            ]
        )
    elif page == "signup":
        asked = signup_form.fields(form, b["signup_fields"])
        account = [f for f in asked if f["group"] == "account"]
        rest = [f for f in asked if f["group"] != "account"]
        mode = signup_form.resolved(form)["steps"]
        two = mode == "two" or (mode == "auto" and len(rest) >= 3)
        email = '<div class="fld"><label class="lab" for="email">Email</label><input id="email" name="email" type="email" autocomplete="email" required autocapitalize="none" spellcheck="false"></div>'
        pw = _password(
            "password",
            "Password",
            "new-password",
            rules=password_rules_list(password_min, password_rules),
        )
        terms = _legal_checkbox(docs)
        submit = (
            f'<button class="primary" type="submit"><span>{_e(b["signup_button"])}</span></button>'
        )
        if two and rest:
            steps = 2
            body = (
                '<div class="step" data-step="1">'
                + _fields_html(account)
                + email
                + pw
                + '<button class="primary" type="button" id="next"><span>Continue</span></button></div>'
                + '<div class="step" data-step="2" hidden>'
                + _fields_html(rest)
                + terms
                + submit
                + '<button class="ghost" type="button" id="back">Back</button></div>'
            )
        else:
            names = [f for f in rest if f["group"] == "identity"]
            profile = [f for f in rest if f["group"] != "identity"]
            body = (
                _fields_html(names)
                + _fields_html(account)
                + email
                + pw
                + _fields_html(profile)
                + terms
                + submit
            )
        links = f'<span>Already have an account? <a href="{base}/login{suffix}">Sign in</a></span>'
    elif page == "mfa":
        body = (
            '<div class="fld"><label class="lab" for="code">Verification code</label><input id="code" name="code" class="code" inputmode="numeric" autocomplete="one-time-code" placeholder="123456" required autofocus></div>'
            + (
                f'<div class="fld"><label class="check"><input type="checkbox" name="remember_device"><span>Don’t ask again on this device for {int(remember_days or 30)} days</span></label></div>'
                if remember_days or preview
                else ""
            )
            + '<button class="primary" type="submit"><span>Verify</span></button>'
        )
        links = f'<a href="{base}/login">Back to sign in</a>'
    elif page == "forgot":
        body = (
            '<div class="fld"><label class="lab" for="email">Email</label><input id="email" name="email" type="email" autocomplete="email" required autofocus></div>'
            '<button class="primary" type="submit"><span>Send the link</span></button>'
        )
        links = f'<a href="{base}/login{suffix}">Back to sign in</a>'
    else:  # reset
        body = (
            _password(
                "password",
                "New password",
                "new-password",
                rules=password_rules_list(password_min, password_rules),
            )
            + '<button class="primary" type="submit"><span>Save the new password</span></button>'
        )
        links = f'<a href="{base}/login">Back to sign in</a>'

    legal_parts = [
        f'<a href="{_e(d["url"])}" target="_blank" rel="noopener noreferrer">{_e(d["label"])}</a>'
        for d in docs
    ]
    custom_legal = " · ".join(legal_parts + ([_e(b["footer"])] if b["footer"] else []))
    legal = f'<span class="secured">{SHIELD}Secured by Pawabase</span>'
    if custom_legal:
        legal += f'<span class="sep">·</span>{custom_legal}'

    dark_vars = (
        "--bg:#14121f;--card:#1d1a2b;--text:#f3f1fa;--muted:#a8a3bd;--line:#34304a;--soft:#262338;"
    )
    light_vars = (
        f"--bg:{b['background']};--card:{b['card']};--text:{b['text']};--muted:color-mix(in srgb,{b['text']} 62%,{b['card']});"
        f"--line:color-mix(in srgb,{b['text']} 16%,{b['card']});--soft:color-mix(in srgb,{b['text']} 5%,{b['card']});"
    )
    root = (
        dark_vars if dark else light_vars
    ) + f"--primary:{b['primary']};--radius:{b['radius']}px;--font:{FONTS[b['font']]};"
    media = f"@media (prefers-color-scheme: dark){{:root{{{dark_vars}}}}}" if auto else ""
    split = b["layout"] == "split" and not notice
    hero = (
        f"background-image:linear-gradient(160deg,color-mix(in srgb,var(--primary) 82%,#000),color-mix(in srgb,var(--primary) 55%,transparent)),url('{_e(b['hero_url'])}');background-size:cover;background-position:center;"
        if b["hero_url"]
        else ""
    )
    tagline = _e(b["tagline"]) if b["tagline"] else f"Sign in to {_e(name)}"
    panel = (
        f'<aside class="brand" style="{hero}"><div class="brand-in"><div class="brand-name">{_e(name)}</div><p>{tagline}</p></div></aside>'
        if split
        else ""
    )
    columns = "minmax(380px,5fr) minmax(0,6fr)" if split else "1fr"
    pane_bg = "var(--card)" if split else "transparent"
    card_style = (
        ""
        if split
        else "background:var(--card);border:1px solid var(--line);border-radius:calc(var(--radius) + 10px);padding:48px 44px 40px;box-shadow:0 24px 60px rgba(20,20,40,.08)"
    )
    preview_css = (
        ".preview{position:fixed;top:10px;right:12px;font-size:11px;letter-spacing:.08em;text-transform:uppercase;color:var(--muted);z-index:5}"
        if preview
        else ""
    )
    badge = '<div class="preview">Preview</div>' if preview else ""
    custom_css = b["custom_css"]
    sub = f'<p class="sub">{_e(subtitle)}</p>' if subtitle else ""
    progress = (
        '<div class="progress" aria-hidden="true"><i class="on"></i><i></i></div>'
        if steps == 2
        else ""
    )
    with_social = page in ("login", "signup") and not notice
    post_path = {"login": "signin", "signup": "signup", "forgot": "forgot", "reset": "reset"}.get(
        page, ""
    )
    env_key = json.dumps(f"pawabase.email.{env}")
    script = f"""
const base = {json.dumps(base)};
const carried = {json.dumps(pairs)};
const preview = {json.dumps(preview)};
const page = {json.dumps(page)};
const REMEMBER = {int(remember_days)};
const DISCOVER = {json.dumps(bool(discover))};
const form = document.getElementById('form');
const note = document.getElementById('note');
let mfa = null;
function say(text, bad) {{ if (!note) return; note.textContent = text; note.className = 'note ' + (bad ? 'bad' : 'ok'); }}
async function post(path, body) {{
  const r = await fetch(base + path, {{ method: 'POST', headers: {{ 'content-type': 'application/json' }}, body: JSON.stringify({{ ...carried, ...body }}) }});
  const j = await r.json().catch(() => ({{}}));
  if (!r.ok) {{ const d = j.detail !== undefined ? j.detail : (j.problems || j.message ? j : j.error); throw new Error(typeof d === 'string' ? d : (d && (d.message && d.problems ? d.problems.join(' ') : d.message || (d.problems || []).join(' '))) || 'Something went wrong. Try again.'); }}
  return j;
}}
function finish(title, text) {{ if (form) form.remove(); ['magic', 'emailcode', 'passkey'].forEach((id) => {{ const b = document.getElementById(id); if (b) b.remove(); }}); const pr = document.querySelector('.progress'); if (pr) pr.remove(); const h = document.querySelector('h1'); if (h && title) h.textContent = title; const s = document.querySelector('p.sub'); if (s) s.remove(); say(text); }}
function done(j) {{
  if (j.mfa_setup_required) {{ showSetup(j); return; }}
  if (j.mfa_required) {{ showChallenge(j); return; }}
  if (j.redirect) {{ say('Signed in. Taking you back…'); location.href = j.redirect; return; }}
  if (j.verify) return finish('Check your email', 'We sent a link to confirm your address. Open it, then sign in.');
  if (j.sent) return finish('Check your email', j.message || 'If the address has an account, a message is on its way.');
  if (j.changed) return finish('Password updated', 'Your password was changed. You can sign in now.');
  if (j.signed_in) return finish('You are signed in', 'You can close this window.');
}}
const TESTS = {{ len: (v) => v.length >= {password_min}, upper: (v) => /[A-Z]/.test(v), lower: (v) => /[a-z]/.test(v), digit: (v) => /\\d/.test(v), symbol: (v) => /[^A-Za-z0-9]/.test(v) }};
function strength(v) {{
  let s = 0; if (v.length >= 8) s++; if (v.length >= 12) s++; if (/[a-z]/.test(v) && /[A-Z]/.test(v)) s++; if (/\\d/.test(v)) s++; if (/[^A-Za-z0-9]/.test(v)) s++;
  return Math.min(4, s);
}}
document.querySelectorAll('[data-eye]').forEach((b) => b.addEventListener('click', () => {{
  const i = b.parentElement.querySelector('input'); const show = i.type === 'password'; i.type = show ? 'text' : 'password'; b.setAttribute('aria-label', show ? 'Hide password' : 'Show password');
}}));
const meter = document.querySelector('.meter i');
if (meter) form.querySelector('input[name=password]').addEventListener('input', (e) => {{
  const v = e.target.value; const n = strength(v); meter.style.width = (v ? Math.max(1, n) * 25 : 0) + '%'; meter.dataset.level = n;
  document.querySelectorAll('.rules li').forEach((li) => li.classList.toggle('met', !!v && TESTS[li.dataset.rule](v)));
}});
const remembered = (() => {{ try {{ return localStorage.getItem({env_key}); }} catch (e) {{ return null; }} }})();
if (page === 'login' && remembered && form) {{ const f = form.querySelector('input[name=email]'); if (f && !f.value) {{ f.value = remembered; const p = form.querySelector('input[name=password]'); if (p) p.focus(); }} }}
const steps = form ? form.querySelectorAll('.step') : [];
function show(n) {{
  steps.forEach((s) => {{ s.hidden = s.dataset.step !== String(n); }});
  const bars = document.querySelectorAll('.progress i'); bars.forEach((b, i) => b.classList.toggle('on', i < n));
  say('');
  const first = form.querySelector('.step[data-step="' + n + '"] input, .step[data-step="' + n + '"] select'); if (first) first.focus();
}}
function advance() {{
  const here = form.querySelector('.step[data-step="1"]');
  for (const el of here.querySelectorAll('input,select,textarea')) {{ if (!el.reportValidity()) return; }}
  show(2);
}}
const nextButton = document.getElementById('next'); if (nextButton) nextButton.addEventListener('click', advance);
const backButton = document.getElementById('back'); if (backButton) backButton.addEventListener('click', () => show(1));
if (form) form.addEventListener('submit', async (event) => {{
  event.preventDefault();
  if (codeFor) {{
    if (preview) {{ say('This is a preview. Nothing is sent.'); return; }}
    const typed = form.querySelector('#code-input');
    try {{ done(await post('/code/verify', {{ email: codeFor, code: typed.value.trim() }})); }} catch (error) {{ say(error.message, true); }}
    return;
  }}
  if (!preview) {{
    if (DISCOVER && page === 'login' && !mfa) {{
      const typed = form.querySelector('input[name=email]').value.trim();
      if (typed.includes('@')) {{
        try {{
          const q = new URLSearchParams({{ email: typed, ...Object.fromEntries(Object.entries(carried).filter(([k, v]) => v && k !== 'token')) }});
          const r = await fetch(base + '/discover/provider?' + q);
          const j = await r.json();
          if (j.redirect) {{ say('Taking you to your company sign-in…'); location.href = j.redirect; return; }}
        }} catch (e) {{}}
      }}
    }}
  }}
  if (steps.length && !steps[0].hidden) {{ advance(); return; }}
  if (!form.reportValidity()) return;
  if (preview) {{ say('This is a preview. Nothing is sent.'); return; }}
  if (setup) {{ const b = form.querySelector('button.primary[type=submit]'); b.disabled = true; try {{ await setup.submit(new FormData(form)); }} catch (e) {{ say(e.message, true); }} b.disabled = false; return; }}
  const fd = new FormData(form);
  const data = {{}}; const fields = {{}};
  for (const [k, v] of fd.entries()) {{ if (k.startsWith('f_')) fields[k.slice(2)] = v; else data[k] = v; }}
  form.querySelectorAll('input[type=checkbox][name^=f_]').forEach((c) => {{ fields[c.name.slice(2)] = c.checked; }});
  data.accepted_terms = !!form.querySelector('input[name=accepted_terms]:checked');
  if (Object.keys(fields).length) data.fields = fields;
  const button = form.querySelector('button.primary[type=submit]'); button.disabled = true; button.classList.add('busy');
  say('');
  try {{
    if (mfa) done(await post('/signin', {{ mfa_token: mfa, code: data.code, remember_device: !!data.remember_device }}));
    else {{
      if (page === 'login') {{ try {{ if (data.remember) localStorage.setItem({env_key}, data.email); else localStorage.removeItem({env_key}); }} catch (e) {{}} }}
      done(await post('/{post_path}', data));
    }}
  }} catch (error) {{ say(error.message, true); }}
  button.disabled = false; button.classList.remove('busy');
}});
const magic = document.getElementById('magic');
if (magic) magic.addEventListener('click', async () => {{
  const email = form.querySelector('input[name=email]').value;
  if (!email || !email.includes('@')) {{ say('Enter your email address first.', true); return; }}
  if (preview) {{ say('This is a preview. Nothing is sent.'); return; }}
  try {{ done(await post('/magic', {{ email }})); }} catch (error) {{ say(error.message, true); }}
}});
"""
    script += SETUP_JS + EXTRA_METHODS_JS
    form_html = f'<form id="form" novalidate>{body}</form>' if body else ""
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{_e(title)} · {_e(name)}</title>
<style>
:root{{{root}}}{media}
*{{box-sizing:border-box}}html,body{{margin:0;min-height:100%}}
body{{font-family:var(--font);font-size:16px;line-height:1.5;background:var(--bg);color:var(--text);-webkit-font-smoothing:antialiased;min-height:100vh}}
[hidden]{{display:none!important}}
.wrap{{min-height:100vh;display:grid;grid-template-columns:{columns}}}
.pane{{display:flex;justify-content:center;align-items:center;padding:64px 32px;background:{pane_bg}}}
main{{width:100%;max-width:420px}}
.card{{{card_style}}}
.brand{{background:linear-gradient(160deg,color-mix(in srgb,var(--primary) 70%,#000),var(--primary) 70%,color-mix(in srgb,var(--primary) 60%,#fff));color:#fff;display:flex;align-items:flex-end;padding:64px;min-height:100vh;position:relative;overflow:hidden}}
.brand::after{{content:"";position:absolute;inset:auto -20% -30% auto;width:70%;aspect-ratio:1;border-radius:50%;background:rgba(255,255,255,.12)}}
.brand-in{{position:relative;z-index:1;max-width:440px}}.brand-name{{font-size:14px;letter-spacing:.14em;text-transform:uppercase;opacity:.8;margin-bottom:16px}}
.brand p{{font-size:34px;line-height:1.18;letter-spacing:-.025em;font-weight:650;margin:0}}
.logo{{display:block;max-height:44px;max-width:180px;margin:0 0 44px}}.wordmark{{font-weight:700;font-size:21px;letter-spacing:-.02em;margin:0 0 44px}}
h1{{font-size:30px;line-height:1.15;letter-spacing:-.025em;font-weight:700;margin:0 0 32px}}h1.tight{{margin-bottom:10px}}p.sub{{margin:0 0 32px;color:var(--muted);font-size:15.5px;line-height:1.55}}h1:last-child{{margin-bottom:0}}
.progress{{display:flex;gap:8px;margin:0 0 28px}}.progress i{{flex:1;height:4px;border-radius:4px;background:var(--line);transition:background .2s}}.progress i.on{{background:var(--primary)}}
form{{display:flex;flex-direction:column;gap:22px}}.step{{display:flex;flex-direction:column;gap:22px}}
.fld{{display:block;margin:0}}.lab{{display:flex;justify-content:space-between;font-size:14px;font-weight:600;margin-bottom:8px}}.opt{{font-weight:500;color:var(--muted);font-size:13px}}
.pair{{display:grid;grid-template-columns:1fr 1fr;gap:16px}}
small{{display:block;color:var(--muted);font-size:13px;margin-top:8px;line-height:1.45}}
input:not([type=checkbox]),select,textarea{{display:block;width:100%;min-height:50px;padding:13px 16px;font:inherit;font-size:16px;color:var(--text);background:var(--card);border:1px solid var(--line);border-radius:var(--radius);transition:border-color .15s,box-shadow .15s}}
textarea{{resize:vertical;min-height:96px}}
input:focus,select:focus,textarea:focus{{outline:0;border-color:var(--primary);box-shadow:0 0 0 4px color-mix(in srgb,var(--primary) 20%,transparent)}}
input.code{{letter-spacing:.4em;font-size:22px;text-align:center}}
.pw{{position:relative;display:block}}.pw input{{padding-right:50px}}.eye{{position:absolute;right:8px;top:50%;transform:translateY(-50%);width:36px;height:36px;border:0;background:none;color:var(--muted);cursor:pointer;border-radius:8px;display:grid;place-items:center}}.eye:hover{{background:var(--soft);color:var(--text)}}
.meter{{height:4px;border-radius:4px;background:var(--soft);overflow:hidden;margin:14px 0 0}}.meter i{{display:block;height:100%;width:0;background:#d4483b;transition:width .25s,background .25s}}
.meter i[data-level="2"]{{background:#e0a21b}}.meter i[data-level="3"]{{background:#79a82b}}.meter i[data-level="4"]{{background:#2e9b5b}}
.rules{{list-style:none;margin:14px 0 0;padding:0;display:grid;grid-template-columns:1fr 1fr;gap:8px 16px;font-size:13px;color:var(--muted)}}
.rules li{{display:flex;align-items:center;gap:8px}}.rules li::before{{content:"";width:14px;height:14px;flex:none;border-radius:50%;border:1.5px solid var(--line);background:transparent;transition:all .15s}}
.rules li.met{{color:var(--text)}}.rules li.met::before{{border-color:#2e9b5b;background:#2e9b5b url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 14 14'%3E%3Cpath d='M3.500 7.200l2.300 2.300 4.700-4.800' fill='none' stroke='white' stroke-width='1.800' stroke-linecap='round' stroke-linejoin='round'/%3E%3C/svg%3E") center/100% no-repeat}}
.check{{display:flex;gap:12px;align-items:flex-start;font-size:14.5px;line-height:1.5;color:var(--text)}}.check input{{width:18px;height:18px;margin:2px 0 0;accent-color:var(--primary);flex:none}}.check.quiet{{color:var(--muted);font-size:14px;align-items:center}}.check.quiet input{{margin:0}}
.row{{display:flex;justify-content:space-between;align-items:center;gap:12px;font-size:14.5px;margin-top:-6px}}
a{{color:var(--primary);text-decoration:none;font-weight:600}}a:hover{{text-decoration:underline}}
button{{font:inherit;cursor:pointer}}
.primary{{width:100%;min-height:52px;padding:14px;border:0;border-radius:var(--radius);background:var(--primary);color:#fff;font-weight:650;font-size:16px;margin-top:6px;position:relative;transition:filter .15s,transform .05s}}
.primary:hover{{filter:brightness(1.06)}}.primary:active{{transform:translateY(1px)}}.primary:disabled{{cursor:wait;opacity:.85}}
.primary.busy span{{opacity:0}}.primary.busy::after{{content:"";position:absolute;inset:0;margin:auto;width:20px;height:20px;border-radius:50%;border:2px solid rgba(255,255,255,.4);border-top-color:#fff;animation:spin .7s linear infinite}}
@keyframes spin{{to{{transform:rotate(360deg)}}}}
.ghost{{width:100%;margin-top:4px;background:none;border:0;color:var(--muted);font-size:14.5px;padding:10px}}.ghost:hover{{color:var(--text)}}
.btn-link{{display:inline-block;padding:14px 22px;border-radius:var(--radius);background:var(--primary);color:#fff;text-decoration:none}}
.social{{display:flex;align-items:center;justify-content:center;gap:12px;min-height:50px;padding:12px;margin-bottom:12px;border:1px solid var(--line);border-radius:var(--radius);color:var(--text);font-weight:600;font-size:15px;background:var(--card)}}.social:hover{{background:var(--soft);text-decoration:none}}
.or{{display:flex;align-items:center;gap:16px;color:var(--muted);font-size:13px;margin:28px 0}}.or::before,.or::after{{content:"";flex:1;height:1px;background:var(--line)}}
.links{{margin-top:32px;font-size:14.5px;color:var(--muted);text-align:center}}
.note{{font-size:14.5px;margin:18px 0 0;line-height:1.5}}.note:empty{{display:none}}.note.bad{{color:#c2413b}}.note.ok{{color:var(--muted)}}
.legal{{display:flex;align-items:center;justify-content:center;flex-wrap:wrap;gap:8px;margin-top:40px;font-size:13px;color:var(--muted)}}.legal a{{color:var(--muted);font-weight:500}}.secured{{display:inline-flex;align-items:center;gap:6px;padding:6px 10px;border:1px solid var(--line);border-radius:999px;background:color-mix(in srgb,var(--card) 76%,var(--bg));font-weight:650;color:var(--muted)}}.secured svg{{color:var(--primary);flex:none}}.legal .sep{{opacity:.45}}
@media (max-width:860px){{.wrap{{grid-template-columns:1fr}}.brand{{display:none}}.pane{{background:var(--bg);padding:40px 20px;align-items:flex-start}}.card{{background:var(--card);border:1px solid var(--line);border-radius:calc(var(--radius) + 10px);padding:36px 24px 28px}}}}
@media (max-width:420px){{.pair,.rules{{grid-template-columns:1fr}}}}
@media (prefers-reduced-motion:reduce){{*{{animation:none!important;transition:none!important}}}}
{preview_css}
{custom_css}
</style></head>
<body>{badge}
<div class="wrap">
  {panel}
  <div class="pane"><main>
    <div class="card">
      {logo}
      {progress}
      <h1{" class=tight" if sub else ""}>{_e(title)}</h1>
      {sub}
      {social if with_social else ""}{divider if with_social else ""}
      {form_html}
      {extra}
      <div id="note" class="note" role="status" aria-live="polite"></div>
      <div class="links">{links}</div>
    </div>
    <div class="legal">{legal}</div>
  </main></div>
</div>
<script nonce="{_e(nonce)}">{script}</script>
</body></html>"""
