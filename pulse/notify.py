"""Send a short alert to Slack, Discord, a generic webhook or email."""

from __future__ import annotations

import os
import smtplib
from email.message import EmailMessage

import httpx

from .config import Config
from .report import EMOJI, WORD, overall_label


def message(cfg: Config, results, changes: list[dict]) -> tuple[str, str]:
    """(subject, body) in plain text that reads well in Slack, Discord and email."""
    _, label = overall_label(results)
    if changes:
        lines = [f"{EMOJI[c['to']]} {c['project']}: {WORD[c['from']]} → {WORD[c['to']]}. {c['summary']}" for c in changes]
        first = changes[0]
        subject = (f"{first['project']} is {WORD[first['to']].lower()}" if len(changes) == 1 else f"{len(changes)} status changes") + f" · {cfg.title}"
    else:
        lines = [f"{EMOJI[r.status]} {r.project}: {r.summary}" for r in results]
        subject = f"{label} · {cfg.title}"
    body = f"{cfg.title}: {label}\n" + "\n".join(lines)
    if cfg.dashboard_url:
        body += f"\nDashboard: {cfg.dashboard_url}"
    return subject, body


def send(cfg: Config, results, changes: list[dict], data: dict) -> list[str]:
    """Returns a line per channel saying what happened. Never raises: an alert failure shouldn't fail the run."""
    subject, body = message(cfg, results, changes)
    sent: list[str] = []
    n = cfg.notify

    def post(name: str, url: str, payload: dict) -> None:
        try:
            r = httpx.post(url, json=payload, timeout=10)
            r.raise_for_status()
            sent.append(f"{name}: sent")
        except httpx.HTTPError as e:
            sent.append(f"{name}: failed ({e.__class__.__name__})")

    if url := cfg.env(n.slack_webhook_env):
        post("Slack", url, {"text": body})
    if url := cfg.env(n.discord_webhook_env):
        post("Discord", url, {"content": body[:1990]})
    if url := cfg.env(n.webhook_env):
        post("Webhook", url, {"subject": subject, "text": body, "changes": changes, "status": data})
    if n.email_to and os.environ.get("SMTP_HOST"):
        sent.append(_email(cfg, subject, body))
    return sent


def _email(cfg: Config, subject: str, body: str) -> str:
    host, port = os.environ["SMTP_HOST"], int(os.environ.get("SMTP_PORT", "587"))
    user, password = os.environ.get("SMTP_USER", ""), os.environ.get("SMTP_PASSWORD", "")
    msg = EmailMessage()
    msg["Subject"], msg["To"] = subject, ", ".join(cfg.notify.email_to)
    msg["From"] = cfg.notify.email_from or user or "product-pulse@localhost"
    msg.set_content(body)
    try:
        if port == 465:
            server = smtplib.SMTP_SSL(host, port, timeout=15)
        else:
            server = smtplib.SMTP(host, port, timeout=15)
            if os.environ.get("SMTP_STARTTLS", "1") != "0":
                server.starttls()
        with server:
            if user:
                server.login(user, password)
            server.send_message(msg)
        return f"Email: sent to {len(cfg.notify.email_to)}"
    except (OSError, smtplib.SMTPException) as e:
        return f"Email: failed ({e.__class__.__name__})"
