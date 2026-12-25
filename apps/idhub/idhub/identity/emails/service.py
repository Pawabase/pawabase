"""The messages idhub sends. Each environment may override subject and text.

Overrides live in the environment's auth settings::

    "emails": {"verify": {"subject": "Confirm your {project} account", "text": "... {link} ..."}}

Placeholders are ``{project}``, ``{link}``, ``{email}`` and, for invitations,
``{organization}`` and ``{role}``. :mod:`idhub.identity.emails.mailer` sends them.
"""

from __future__ import annotations

import html as html_lib
import re
from typing import Any

from gatekit import plan

from idhub.container import Idhub
from idhub.control.settings.config import AuthConfig

DEFAULTS: dict[str, dict[str, str]] = {
    "verify": {
        "subject": "Confirm your email for {project}",
        "text": "Welcome to {project}.\n\nConfirm your email address by opening this link:\n\n{link}\n\nIf you did not sign up, you can ignore this message.",
    },
    "recovery": {
        "subject": "Reset your {project} password",
        "text": "Someone asked to reset the password for {email}.\n\nChoose a new password here (the link works once, for {minutes} minutes):\n\n{link}\n\nIf this was not you, ignore this message; your password is unchanged.",
    },
    "magic": {
        "subject": "Your {project} sign-in link",
        "text": "Sign in to {project} with this link. It works once, for 15 minutes:\n\n{link}",
    },
    "email_code": {
        "subject": "Your {project} sign-in code",
        "text": "Your {project} sign-in code is {code}.\n\nIt works once and expires in {minutes} minutes. If you did not ask to sign in, you can ignore this message.",
    },
    "invite": {
        "subject": "You are invited to {organization} on {project}",
        "text": "You have been invited to join {organization} as {role}.\n\nAccept the invitation here:\n\n{link}",
    },
    "mfa_code": {
        "subject": "Your {project} verification code",
        "text": "Your {project} verification code is {code}.\n\nIt works once and expires in {minutes} minutes. If you did not just try to sign in, change your password.",
    },
    "password_changed": {
        "subject": "Your {project} password was changed",
        "text": "The password for {email} on {project} was just changed.\n\nIf this was you, there is nothing to do. If it was not, reset your password now and contact support.",
    },
    "new_device": {
        "subject": "New sign-in to {project}",
        "text": "Your {project} account ({email}) was just signed in to from a new device:\n\n{device}\n\nIf this was you, there is nothing to do. If it was not, change your password and sign out everywhere.",
    },
    "email_change": {
        "subject": "Confirm your new email for {project}",
        "text": "Confirm that this is your new email address for {project}:\n\n{link}",
    },
}


#: What each message says in its designed (HTML) form: heading, lines, the button's label (for a link), and a closing note.
CONTENT: dict[str, dict[str, Any]] = {
    "verify": {
        "heading": "Confirm your email",
        "lines": [
            "Welcome to {project}. Confirm this is your email address to finish setting up your account."
        ],
        "button": "Confirm email",
        "note": "If you didn't sign up for {project}, you can ignore this email.",
    },
    "recovery": {
        "heading": "Reset your password",
        "lines": [
            "Someone asked to reset the password for {email}. Choose a new one below. The link works once and expires in {minutes} minutes."
        ],
        "button": "Choose a new password",
        "note": "If this wasn't you, ignore this email. Your password stays the same.",
    },
    "magic": {
        "heading": "Sign in to {project}",
        "lines": ["Use the button below to sign in. It works once and expires in 15 minutes."],
        "button": "Sign in",
        "note": "If you didn't ask to sign in, you can ignore this email.",
    },
    "email_code": {
        "heading": "Your sign-in code",
        "lines": [
            "Enter this code to sign in to {project}. It works once and expires in {minutes} minutes."
        ],
        "code": True,
        "note": "If you didn't try to sign in, you can ignore this email.",
    },
    "invite": {
        "heading": "Join {organization}",
        "lines": ["You've been invited to join {organization} on {project} as {role}."],
        "button": "Accept the invitation",
    },
    "mfa_code": {
        "heading": "Your verification code",
        "lines": [
            "Enter this code to finish signing in to {project}. It works once and expires in {minutes} minutes."
        ],
        "code": True,
        "note": "If you didn't just try to sign in, change your password.",
    },
    "password_changed": {
        "heading": "Your password was changed",
        "lines": ["The password for {email} on {project} was just changed."],
        "note": "If this was you, there's nothing to do. If it wasn't, reset your password now and contact support.",
    },
    "new_device": {
        "heading": "New sign-in to your account",
        "lines": ["Your {project} account ({email}) was just signed in to from a new device."],
        "detail": "device",
        "note": "If this was you, there's nothing to do. If it wasn't, change your password and sign out everywhere.",
    },
    "email_change": {
        "heading": "Confirm your new email",
        "lines": ["Confirm that this is your new email address for {project}."],
        "button": "Confirm new email",
        "note": "If you didn't ask for this change, ignore this email.",
    },
}

FONT = "-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif"
MONO = "ui-monospace,SFMono-Regular,Menlo,Consolas,monospace"
INK, MUTED, LINE, PAGE = "#18181b", "#71717a", "#e4e4e7", "#f4f4f5"


def _on(color: str) -> str:
    """White or near-black, whichever reads on *color*."""
    try:
        r, g, b = (int(color[i : i + 2], 16) / 255 for i in (1, 3, 5))
    except ValueError:
        return "#ffffff"
    lum = 0.2126 * r + 0.7152 * g + 0.0722 * b
    return INK if lum > 0.62 else "#ffffff"


def render_html(
    kind: str, values: dict[str, Any], brand: dict[str, str], custom_text: str | None = None
) -> str:
    """The message as a designed email: the app's name in its colour, a heading, a button or a code, a note, and a quiet footer.

    Every value is escaped. A custom text (the environment's own wording) keeps the layout: its paragraphs are shown, and a
    paragraph that is just the link becomes the button.
    """
    esc = html_lib.escape
    v = _Safe({key: esc(str(value)) for key, value in values.items()})
    content = CONTENT.get(kind, {})
    primary = brand.get("primary") or "#ff6b47"
    name = esc(brand.get("name") or "Pawabase")
    link = values.get("link") if isinstance(values.get("link"), str) else None

    def button(label: str) -> str:
        return (
            f'<table role="presentation" cellpadding="0" cellspacing="0" border="0" style="margin:24px 0 8px 0;"><tr>'
            f'<td style="border-radius:10px;background:{primary};">'
            f'<a href="{esc(link or "", quote=True)}" target="_blank" style="display:inline-block;padding:13px 26px;'
            f'font:600 15px/1.2 {FONT};color:{_on(primary)};text-decoration:none;border-radius:10px;">{esc(label)}</a>'
            f"</td></tr></table>"
        )

    para = f'<p style="margin:0 0 14px 0;font:400 15px/1.6 {FONT};color:#3f3f46;">{{}}</p>'
    body: list[str] = []
    heading = (content.get("heading") or "").format_map(v)
    if custom_text is not None:
        for chunk in [
            c.strip() for c in custom_text.format_map(_Safe(values)).split("\n\n") if c.strip()
        ]:
            if link and chunk == link:
                body.append(button(CONTENT.get(kind, {}).get("button") or "Open"))
            else:
                body.append(para.format(esc(chunk).replace("\n", "<br>")))
    else:
        body += [para.format(line.format_map(v)) for line in content.get("lines", [])]
        if content.get("detail") and values.get(content["detail"]):
            body.append(
                f'<div style="margin:4px 0 16px 0;padding:12px 14px;background:{PAGE};border-radius:10px;'
                f'font:400 14px/1.5 {FONT};color:{INK};">{v[content["detail"]]}</div>'
            )
        if content.get("code") and values.get("code"):
            body.append(
                f'<div style="margin:22px 0 10px 0;padding:18px 0;background:{PAGE};border:1px solid {LINE};border-radius:12px;'
                f'text-align:center;font:700 32px/1 {MONO};letter-spacing:8px;color:{INK};">{v["code"]}</div>'
            )
        if link and content.get("button"):
            body.append(button(content["button"]))
    if link:
        body.append(
            f'<p style="margin:18px 0 0 0;font:400 12px/1.6 {FONT};color:{MUTED};">If the button doesn\'t work, copy this link into '
            f'your browser:<br><a href="{esc(link, quote=True)}" style="color:{MUTED};word-break:break-all;">{esc(link)}</a></p>'
        )
    note = (content.get("note") or "").format_map(v) if custom_text is None else ""
    if note:
        body.append(
            f'<p style="margin:22px 0 0 0;padding-top:18px;border-top:1px solid {LINE};font:400 13px/1.6 {FONT};color:{MUTED};">{note}</p>'
        )
    powered = (
        ""
        if name.lower() == "pawabase" or brand.get("unbranded")
        else f' &middot; Powered by <a href="https://pawabase.com" style="color:{MUTED};">Pawabase</a>'
    )
    preheader = esc((content.get("lines") or [""])[0].format_map(_Safe(values)))[:140]
    initial = esc((brand.get("name") or "P")[:1].upper())
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
        f'<meta name="color-scheme" content="light"><title>{heading}</title></head>'
        f'<body style="margin:0;padding:0;background:{PAGE};">'
        f'<div style="display:none;max-height:0;overflow:hidden;opacity:0;">{preheader}</div>'
        f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="background:{PAGE};"><tr>'
        '<td align="center" style="padding:36px 16px;">'
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="max-width:520px;">'
        f'<tr><td style="padding:0 4px 18px 4px;">'
        f'<table role="presentation" cellpadding="0" cellspacing="0" border="0"><tr>'
        f'<td style="width:30px;height:30px;border-radius:8px;background:{primary};text-align:center;'
        f'font:700 15px/30px {FONT};color:{_on(primary)};">{initial}</td>'
        f'<td style="padding-left:10px;font:700 16px/1 {FONT};color:{INK};letter-spacing:-0.01em;">{name}</td>'
        "</tr></table></td></tr>"
        f'<tr><td style="background:#ffffff;border:1px solid {LINE};border-radius:16px;padding:34px 32px 30px 32px;">'
        f'<h1 style="margin:0 0 14px 0;font:700 22px/1.3 {FONT};color:{INK};letter-spacing:-0.02em;">{heading}</h1>'
        + "".join(body)
        + "</td></tr>"
        f'<tr><td style="padding:18px 4px 0 4px;text-align:center;font:400 12px/1.6 {FONT};color:{MUTED};">'
        f"Sent by {name}{powered}</td></tr>"
        "</table></td></tr></table></body></html>"
    )


class _Safe(dict):
    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


#: What a message cannot do without: the link or the code it exists to carry.
NEEDS = {
    "verify": "link", "recovery": "link", "magic": "link", "email_code": "code", "invite": "link", "mfa_code": "code", "email_change": "link",
}  # fmt: skip
WORDS = {"subject": 200, "text": 5000}
_PLACEHOLDER = re.compile(r"\{([a-z_]*)\}")


def clean(emails: Any, *, strict: bool = True) -> dict[str, dict[str, str]]:
    """The project's own wording, checked so that no message can fail to be written or arrive without its link. Raises ``ValueError``."""
    if not isinstance(emails, dict):
        raise ValueError("emails is an object of messages")
    out: dict[str, dict[str, str]] = {}
    for kind, words in emails.items():
        if kind not in DEFAULTS:
            raise ValueError(f"{kind!r} is not a sign-in email")
        if not isinstance(words, dict):
            raise ValueError(f"emails.{kind} is an object with subject and text")
        kept = {}
        for name, most in WORDS.items():
            value = words.get(name)
            if not value:
                continue
            if not isinstance(value, str) or len(value) > most:
                raise ValueError(f"emails.{kind}.{name} is text of at most {most:,} characters")
            if re.search(r"[{}]", _PLACEHOLDER.sub("", value)):
                raise ValueError(f"emails.{kind}.{name} has a brace that is not part of a placeholder like {{project}}")
            kept[name] = value
        needed = NEEDS.get(kind)
        if needed and "text" in kept and f"{{{needed}}}" not in kept["text"]:
            raise ValueError(f"emails.{kind}.text must contain {{{needed}}}")
        if kept:
            out[kind] = kept
    return out


def _brand(config: AuthConfig) -> dict[str, str]:
    """The fixed Pawabase identity plus the two colour tokens exposed in Studio."""
    branding = config.branding or {}
    return {
        "name": config.project_name or "Pawabase",
        "logo_url": "",
        "unbranded": "" if plan.shows_brand(config.project_limits) else "1",
        "primary": branding.get("primary") or "#ff6b47",
        "background": branding.get("background") or "#090a0b",
    }


async def send(k: Idhub, config: AuthConfig, kind: str, to: str, **values: Any) -> None:
    override = config.emails.get(kind) or {}
    template = {**DEFAULTS[kind], **override}
    if kind == "recovery" and "minutes" not in values:
        values["minutes"] = config.policy("recovery")["link_minutes"]
    values = _Safe(project=config.project_name or "Pawabase", email=to, **values)
    subject = template["subject"].format_map(values)
    text = template["text"].format_map(values)
    html = render_html(kind, dict(values), _brand(config), override.get("text"))
    await k.mail.send(to=to, subject=subject, text=text, html=html, kind=kind, name=config.project_name or "Pawabase")
