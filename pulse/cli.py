"""Command line: python -m pulse run | init | watch | check"""

from __future__ import annotations

import argparse
import re
import sys
import time
from pathlib import Path

from . import __version__
from .agent import run
from .checks import RANK
from .config import EXAMPLE, Config, ConfigError, Project, load_config
from .report import EMOJI, WORD


def _print_result(state) -> None:
    print(f"\n{EMOJI[state['overall']]} {state['label']}")
    width = max(len(r.project) for r in state["results"])
    for r in state["results"]:
        print(f"  {EMOJI[r.status]} {r.project.ljust(width)}  {r.summary}")
    for c in state.get("changes", []):
        print(f"  changed: {c['project']} {c['from']} → {c['to']}")
    print(f"\nReport:    {state['outputs']['report']}\nDashboard: {state['outputs']['site']}")
    for n in state.get("notifications") or []:
        print(f"Alert:     {n}")


def _overrides(cfg, args):
    if getattr(args, "out", None):
        cfg.output_dir = Path(args.out)
    if getattr(args, "site", None):
        cfg.site_dir = Path(args.site)
    return cfg


def cmd_run(args) -> int:
    cfg = _overrides(load_config(args.config), args)
    state = run(cfg, send_alerts=not args.no_notify)
    if not args.quiet:
        _print_result(state)
    if args.fail_on and RANK[state["overall"]] >= RANK[args.fail_on]:
        return 1
    return 0


def parse_every(text: str) -> int:
    m = re.fullmatch(r"\s*(\d+)\s*([smh]?)\s*", text)
    if not m:
        raise argparse.ArgumentTypeError("use a number with s, m or h, e.g. 30s, 5m, 1h")
    n, unit = int(m.group(1)), m.group(2) or "m"
    seconds = n * {"s": 1, "m": 60, "h": 3600}[unit]
    if seconds < 10:
        raise argparse.ArgumentTypeError("the shortest interval is 10s")
    return seconds


def cmd_watch(args) -> int:
    print(f"Checking every {args.every} s. Press Ctrl+C to stop.")
    try:
        while True:
            started = time.monotonic()
            try:
                cfg = _overrides(load_config(args.config), args)  # re-read, so edits apply without a restart
                state = run(cfg, send_alerts=not args.no_notify)
                print(f"{state['generated_at']}  {EMOJI[state['overall']]} {state['label']}"
                      + (f"  ({len(state['changes'])} changed)" if state["changes"] else ""))
            except ConfigError as e:
                print(f"Config problem, will retry: {e}", file=sys.stderr)
            time.sleep(max(0, args.every - (time.monotonic() - started)))
    except KeyboardInterrupt:
        print("\nStopped.")
        return 0


def cmd_init(args) -> int:
    p = Path(args.config)
    if p.exists() and not args.force:
        print(f"{p} already exists. Use --force to overwrite.", file=sys.stderr)
        return 1
    p.write_text(EXAMPLE, encoding="utf-8")
    print(f"Wrote {p}. Add your sites, then run: python -m pulse run")
    return 0


def cmd_check(args) -> int:
    import asyncio

    from .checks import check_all

    cfg = Config(projects=[Project(name=u, url=u, expect_text=args.expect or "") for u in args.urls])
    for r in asyncio.run(check_all(cfg)):
        print(f"{EMOJI[r.status]} {WORD[r.status]:<11} {r.url}  {r.summary}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="pulse", description="Check your sites and write status reports.")
    ap.add_argument("--version", action="version", version=f"Product-Pulse {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("run", help="check every project once, write reports and send alerts")
    r.add_argument("-c", "--config", default="pulse.toml")
    r.add_argument("--no-notify", action="store_true", help="don't send alerts this time")
    r.add_argument("--fail-on", choices=["degraded", "down"], help="exit with code 1 at this status or worse")
    r.add_argument("-q", "--quiet", action="store_true")
    r.add_argument("--out", help="folder for reports and history (overrides [output] dir)")
    r.add_argument("--site", help="folder for the HTML dashboard (overrides [output] site_dir)")
    r.set_defaults(fn=cmd_run)

    w = sub.add_parser("watch", help="run on a schedule until stopped")
    w.add_argument("-c", "--config", default="pulse.toml")
    w.add_argument("--every", type=parse_every, default=300, help="interval, e.g. 30s, 5m (default), 1h")
    w.add_argument("--no-notify", action="store_true")
    w.add_argument("--out")
    w.add_argument("--site")
    w.set_defaults(fn=cmd_watch)

    i = sub.add_parser("init", help="write an example pulse.toml")
    i.add_argument("-c", "--config", default="pulse.toml")
    i.add_argument("--force", action="store_true")
    i.set_defaults(fn=cmd_init)

    c = sub.add_parser("check", help="check URLs right now, without a config or reports")
    c.add_argument("urls", nargs="+")
    c.add_argument("--expect", help="text the page must contain")
    c.set_defaults(fn=cmd_check)

    args = ap.parse_args(argv)
    try:
        return args.fn(args)
    except ConfigError as e:
        print(f"Config problem: {e}", file=sys.stderr)
        return 2
