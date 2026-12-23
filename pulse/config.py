"""Load and validate pulse.toml."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path


class ConfigError(ValueError):
    """The config file is missing or has a mistake. The message says what to fix."""


@dataclass
class Project:
    name: str
    url: str
    method: str = "GET"
    expect_status: list[int] = field(default_factory=list)  # empty = any 2xx/3xx after redirects
    expect_text: str = ""
    timeout_seconds: float = 10.0
    latency_warn_ms: int = 1500
    retries: int = 1
    check_ssl: bool = True
    headers: dict[str, str] = field(default_factory=dict)
    # Optional deployment sources
    vercel_project: str = ""
    vercel_team: str = ""
    netlify_site: str = ""
    github_repo: str = ""
    github_workflow: str = ""


@dataclass
class Notify:
    on: str = "change"  # change | always | never
    slack_webhook_env: str = "SLACK_WEBHOOK_URL"
    discord_webhook_env: str = "DISCORD_WEBHOOK_URL"
    webhook_env: str = "PULSE_WEBHOOK_URL"
    email_to: list[str] = field(default_factory=list)
    email_from: str = ""


@dataclass
class Config:
    title: str = "Product Pulse"
    dashboard_url: str = ""
    ssl_warn_days: int = 14
    history_days: int = 90
    output_dir: Path = Path("reports")
    site_dir: Path = Path("site")
    projects: list[Project] = field(default_factory=list)
    notify: Notify = field(default_factory=Notify)
    source: Path | None = None

    def env(self, name: str) -> str:
        return os.environ.get(name, "").strip() if name else ""


_PROJECT_KEYS = set(Project.__dataclass_fields__)
_NOTIFY_KEYS = set(Notify.__dataclass_fields__)
_SETTINGS = {"title", "dashboard_url", "ssl_warn_days", "history_days", "timeout_seconds", "latency_warn_ms", "retries", "check_ssl"}


def load_config(path: str | Path = "pulse.toml") -> Config:
    p = Path(path)
    if not p.exists():
        raise ConfigError(f"No config file at {p}. Create one with: python -m pulse init")
    try:
        data = tomllib.loads(p.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"{p} isn't valid TOML: {e}") from None
    return parse_config(data, base=p.parent, source=p)


def parse_config(data: dict, base: Path = Path("."), source: Path | None = None) -> Config:
    settings = data.get("settings", {}) or {}
    unknown = set(settings) - _SETTINGS
    if unknown:
        raise ConfigError(f"Unknown [settings] key(s): {', '.join(sorted(unknown))}")
    defaults = {k: settings[k] for k in ("timeout_seconds", "latency_warn_ms", "retries", "check_ssl") if k in settings}

    output = data.get("output", {}) or {}
    cfg = Config(
        title=str(settings.get("title", "Product Pulse")),
        dashboard_url=str(settings.get("dashboard_url", "")),
        ssl_warn_days=int(settings.get("ssl_warn_days", 14)),
        history_days=int(settings.get("history_days", 90)),
        output_dir=(base / output.get("dir", "reports")),
        site_dir=(base / output.get("site_dir", "site")),
        source=source,
    )

    raw_projects = data.get("projects") or []
    if not raw_projects:
        raise ConfigError("Add at least one [[projects]] entry with a name and url.")
    seen: set[str] = set()
    for i, raw in enumerate(raw_projects, 1):
        unknown = set(raw) - _PROJECT_KEYS
        if unknown:
            raise ConfigError(f"Project {i}: unknown key(s) {', '.join(sorted(unknown))}")
        name, url = str(raw.get("name", "")).strip(), str(raw.get("url", "")).strip()
        if not name or not url:
            raise ConfigError(f"Project {i} needs both a name and a url.")
        if not url.startswith(("http://", "https://")):
            raise ConfigError(f"{name}: url must start with http:// or https:// (got {url!r}).")
        if name.lower() in seen:
            raise ConfigError(f"Two projects are called {name!r}. Names must be unique.")
        seen.add(name.lower())
        merged = {**defaults, **raw}
        es = merged.get("expect_status", [])
        merged["expect_status"] = [int(x) for x in (es if isinstance(es, list) else [es])]
        merged["method"] = str(merged.get("method", "GET")).upper()
        if merged["method"] not in {"GET", "HEAD"}:
            raise ConfigError(f"{name}: method must be GET or HEAD.")
        cfg.projects.append(Project(**merged))

    n = data.get("notify", {}) or {}
    unknown = set(n) - _NOTIFY_KEYS
    if unknown:
        raise ConfigError(f"Unknown [notify] key(s): {', '.join(sorted(unknown))}")
    if "email_to" in n and isinstance(n["email_to"], str):
        n = {**n, "email_to": [a.strip() for a in n["email_to"].split(",") if a.strip()]}
    cfg.notify = Notify(**n)
    if cfg.notify.on not in {"change", "always", "never"}:
        raise ConfigError('[notify] on must be "change", "always" or "never".')
    return cfg


EXAMPLE = '''# Product-Pulse configuration. Each [[projects]] entry is one site to watch.
# Secrets (tokens, webhook URLs, SMTP passwords) come from environment variables, never this file.

[settings]
title = "Product Pulse"
# dashboard_url = "https://YOUR-NAME.github.io/product-pulse-dashboard/"  # linked from alerts
timeout_seconds = 10      # per request
latency_warn_ms = 1500    # slower than this = degraded
retries = 1               # extra attempts before calling a site down
ssl_warn_days = 14        # certificate expiring sooner = degraded
history_days = 90         # how much check history to keep

[output]
dir = "reports"           # status_report.md, archive/, history.jsonl, status.json
site_dir = "site"         # the HTML dashboard

[notify]
on = "change"             # change | always | never
# Set any of these environment variables to enable a channel:
#   SLACK_WEBHOOK_URL, DISCORD_WEBHOOK_URL, PULSE_WEBHOOK_URL (JSON POST),
#   SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASSWORD (email, with email_to below)
# email_to = ["you@example.com"]

[[projects]]
name = "Example"
url = "https://example.com/"
expect_text = "Example Domain"   # optional: the page must contain this text

# [[projects]]
# name = "My Vercel app"
# url = "https://my-app.vercel.app/"
# vercel_project = "my-app"        # latest production deploy (needs VERCEL_TOKEN)
#
# [[projects]]
# name = "My Netlify site"
# url = "https://my-site.netlify.app/"
# netlify_site = "my-site.netlify.app"   # latest deploy (needs NETLIFY_TOKEN)
#
# [[projects]]
# name = "My GitHub Pages site"
# url = "https://me.github.io/repo/"
# github_repo = "me/repo"          # latest GitHub Actions run (GITHUB_TOKEN optional)
# github_workflow = "pages.yml"    # optional: one workflow file
'''
