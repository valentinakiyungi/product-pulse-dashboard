"""Check history (JSON Lines): previous status, uptime and incidents."""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

from .checks import DOWN, CheckResult


def _parse(ts: str) -> dt.datetime:
    return dt.datetime.fromisoformat(ts.replace("Z", "+00:00"))


def load(path: Path) -> list[dict]:
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue  # a half-written line from an interrupted run
    return rows


def append(path: Path, results: list[CheckResult], keep_days: int) -> list[dict]:
    """Add this run's results, drop rows older than keep_days, and return the full history."""
    rows = load(path)
    rows += [
        {"ts": r.checked_at, "project": r.project, "status": r.status, "http": r.http_status, "ms": r.latency_ms, "summary": r.summary}
        for r in results
    ]
    cutoff = dt.datetime.now(dt.UTC) - dt.timedelta(days=keep_days)
    rows = [r for r in rows if _parse(r["ts"]) >= cutoff]
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    tmp.replace(path)
    return rows


def last_status(rows: list[dict]) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for r in rows:
        out[r["project"]] = r
    return out


def uptime(rows: list[dict], project: str, days: float, now: dt.datetime | None = None) -> float | None:
    """Share of checks in the window that weren't down (degraded still counts as up). None = no data."""
    now = now or dt.datetime.now(dt.UTC)
    cutoff = now - dt.timedelta(days=days)
    mine = [r for r in rows if r["project"] == project and _parse(r["ts"]) >= cutoff]
    if not mine:
        return None
    return round(100 * sum(r["status"] != DOWN for r in mine) / len(mine), 2)


def recent(rows: list[dict], project: str, n: int = 60) -> list[dict]:
    return [r for r in rows if r["project"] == project][-n:]


def incidents(rows: list[dict], limit: int = 20) -> list[dict]:
    """Status changes, newest first: {"project", "ts", "from", "to", "summary"}."""
    prev: dict[str, str] = {}
    changes = []
    for r in rows:
        before = prev.get(r["project"])
        if before is not None and before != r["status"]:
            changes.append({"project": r["project"], "ts": r["ts"], "from": before, "to": r["status"], "summary": r.get("summary", "")})
        prev[r["project"]] = r["status"]
    return changes[::-1][:limit]
