"""Outgoing email over SMTP, configured on the Settings page."""
from __future__ import annotations

import logging
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr, make_msgid

from . import settings_store as S

log = logging.getLogger("kestrel.mail")


def enabled() -> bool:
    return bool(S.get("smtp_host") and S.get("smtp_from"))


def send(to: str, subject: str, text: str, html: str | None = None) -> None:
    """Raises on failure so callers can report it; background callers log instead."""
    if not enabled():
        raise RuntimeError("Email is not configured (Settings → Email)")
    msg = EmailMessage()
    sender = S.get("smtp_from")
    msg["From"] = sender if "<" in sender else formataddr(("Kestrel", sender))
    msg["To"] = to
    msg["Subject"] = subject
    msg["Message-ID"] = make_msgid(domain=(sender.split("@")[-1].strip(">") or "kestrel.local"))
    msg.set_content(text)
    if html:
        msg.add_alternative(html, subtype="html")
    host, port, sec = S.get("smtp_host"), int(S.get("smtp_port")), S.get("smtp_security")
    user, pw = S.get("smtp_user"), S.get("smtp_password")
    ctx = ssl.create_default_context()
    if sec == "ssl":
        server = smtplib.SMTP_SSL(host, port, timeout=20, context=ctx)
    else:
        server = smtplib.SMTP(host, port, timeout=20)
    try:
        server.ehlo()
        if sec == "starttls":
            server.starttls(context=ctx)
            server.ehlo()
        if user:
            server.login(user, pw)
        server.send_message(msg)
    finally:
        try:
            server.quit()
        except smtplib.SMTPException:
            pass


def send_quietly(to: str, subject: str, text: str, html: str | None = None) -> None:
    try:
        send(to, subject, text, html)
        log.info("sent '%s' to %s", subject, to)
    except Exception as e:  # noqa: BLE001 - background task: log, never crash
        log.error("email to %s failed: %s", to, e)


def button_email(title: str, intro: str, cta: str, url: str, outro: str = "") -> tuple[str, str]:
    text = f"{title}\n\n{intro}\n\n{cta}: {url}\n\n{outro}".strip() + "\n\n— Kestrel"
    html = f"""<div style="font-family:Inter,-apple-system,Segoe UI,Helvetica,Arial,sans-serif;max-width:520px;margin:0 auto;color:#262626">
<p style="font-weight:700;font-size:18px;margin:0 0 2px">Kestrel</p><p style="color:#6e6e6e;font-size:12px;margin:0 0 22px">AI usage governance</p>
<h2 style="font-size:20px;margin:0 0 10px">{title}</h2><p style="line-height:1.6">{intro}</p>
<p style="margin:24px 0"><a href="{url}" style="border:1px solid #e2c58c;background:#f7e9cc;color:#7a520a;padding:10px 18px;border-radius:6px;text-decoration:none;font-weight:600">{cta}</a></p>
<p style="color:#6e6e6e;font-size:13px;line-height:1.6">{outro}</p>
<p style="color:#9a9a9a;font-size:12px">If the button does not work, paste this link into your browser:<br>{url}</p></div>"""
    return text, html
