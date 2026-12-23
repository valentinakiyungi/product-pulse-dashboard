import asyncio
import json

import pytest

from pulse import deploys, history
from pulse.agent import build_graph, run
from pulse.checks import DEGRADED, DOWN, OPERATIONAL, check_all
from pulse.cli import main, parse_every
from pulse.config import ConfigError, parse_config


def cfg_for(server, tmp_path, projects, **settings):
    data = {"settings": {"retries": 0, "check_ssl": False, **settings},
            "output": {"dir": str(tmp_path / "reports"), "site_dir": str(tmp_path / "site")},
            "projects": projects}
    return parse_config(data)


def by_name(results):
    return {r.project: r for r in results}


def test_checks_classify_each_case(server, tmp_path):
    cfg = cfg_for(server, tmp_path, [
        {"name": "ok", "url": f"{server}/ok", "expect_text": "polemix"},
        {"name": "slow", "url": f"{server}/slow", "latency_warn_ms": 100},
        {"name": "error", "url": f"{server}/error"},
        {"name": "missing", "url": f"{server}/missing"},
        {"name": "wrong text", "url": f"{server}/ok", "expect_text": "LedgerHush"},
        {"name": "redirect", "url": f"{server}/redirect", "expect_status": 200},
        {"name": "expected 404", "url": f"{server}/missing", "expect_status": [404]},
        {"name": "head", "url": f"{server}/ok", "method": "HEAD"},
        {"name": "unreachable", "url": "http://127.0.0.1:9/", "timeout_seconds": 2},
    ])
    r = by_name(asyncio.run(check_all(cfg)))
    assert r["ok"].status == OPERATIONAL and r["ok"].http_status == 200
    assert r["slow"].status == DEGRADED and "Slow" in r["slow"].summary
    assert r["error"].status == DOWN and "503" in r["error"].summary
    assert r["missing"].status == DOWN and "404" in r["missing"].summary
    assert r["wrong text"].status == DOWN and "LedgerHush" in r["wrong text"].summary
    assert r["redirect"].status == OPERATIONAL and r["redirect"].final_url.endswith("/ok")
    assert r["expected 404"].status == OPERATIONAL
    assert r["head"].status == OPERATIONAL
    assert r["unreachable"].status == DOWN and r["unreachable"].http_status is None


def test_agent_writes_reports_detects_changes_and_alerts(server, tmp_path, monkeypatch, received):
    monkeypatch.setenv("SLACK_WEBHOOK_URL", f"{server}/slack")
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", f"{server}/discord")
    cfg = cfg_for(server, tmp_path, [{"name": "Flippy", "url": f"{server}/flip"}, {"name": "Steady", "url": f"{server}/ok"}])

    first = run(cfg)
    assert first["changes"] == [] and first.get("notifications") is None  # nothing to compare with yet
    second = run(cfg)
    assert [c["project"] for c in second["changes"]] == ["Flippy"]
    assert {s.split(":")[0] for s in second["notifications"]} == {"Slack", "Discord"}
    paths = [p for p, _ in received]
    assert "/slack" in paths and "/discord" in paths
    slack = dict(received)["/slack"]["text"]
    assert "Flippy" in slack and "→" in slack

    out = tmp_path / "reports"
    md = (out / "status_report.md").read_text()
    assert "## Changes since the last check" in md and "Flippy" in md and "| Steady |" not in md  # names are links
    assert len(history.load(out / "history.jsonl")) == 4
    data = json.loads((out / "status.json").read_text())
    assert {p["project"]: p["uptime"]["24h"] for p in data["projects"]} == {"Flippy": 50.0, "Steady": 100}
    assert data["incidents"][0]["project"] == "Flippy"
    page = (tmp_path / "site" / "index.html").read_text()
    assert "Flippy" in page and "</script>" in page and list((out / "archive").glob("*.md"))
    # The compiled LangGraph graph has the nodes the docs describe
    assert {"load_history", "health", "evaluate", "reporter", "notify"} <= set(build_graph().get_graph().nodes)


def test_notify_modes(server, tmp_path, monkeypatch, received):
    monkeypatch.setenv("SLACK_WEBHOOK_URL", f"{server}/slack")
    cfg = cfg_for(server, tmp_path, [{"name": "ok", "url": f"{server}/ok"}])
    cfg.notify.on = "always"
    assert run(cfg)["notifications"] == ["Slack: sent"]
    assert run(cfg, send_alerts=False).get("notifications") is None
    cfg.notify.on = "never"
    assert run(cfg).get("notifications") is None


def test_deploy_providers(server, tmp_path, monkeypatch):
    monkeypatch.setattr(deploys, "VERCEL_API", server)
    monkeypatch.setattr(deploys, "NETLIFY_API", server)
    monkeypatch.setattr(deploys, "GITHUB_API", server)
    monkeypatch.setenv("VERCEL_TOKEN", "t")
    monkeypatch.setenv("NETLIFY_TOKEN", "t")
    cfg = cfg_for(server, tmp_path, [
        {"name": "vercel", "url": f"{server}/ok", "vercel_project": "crypto-lens"},
        {"name": "netlify", "url": f"{server}/ok", "netlify_site": "site"},
        {"name": "github", "url": f"{server}/ok", "github_repo": "me/repo"},
    ])
    r = by_name(asyncio.run(check_all(cfg)))
    assert r["vercel"].status == DEGRADED and r["vercel"].deploy["state"] == "ERROR"
    assert r["netlify"].status == OPERATIONAL and r["netlify"].deploy["state"] == "ready"
    assert r["github"].status == DEGRADED and "Pages" in r["github"].summary
    # Without a token the site isn't penalised
    monkeypatch.delenv("VERCEL_TOKEN")
    r = by_name(asyncio.run(check_all(cfg)))
    assert r["vercel"].status == OPERATIONAL and "VERCEL_TOKEN" in r["vercel"].deploy["summary"]


def test_config_errors_explain_the_fix(tmp_path):
    with pytest.raises(ConfigError, match="at least one"):
        parse_config({})
    with pytest.raises(ConfigError, match="http"):
        parse_config({"projects": [{"name": "a", "url": "example.com"}]})
    with pytest.raises(ConfigError, match="unknown key"):
        parse_config({"projects": [{"name": "a", "url": "https://a", "expected_text": "x"}]})
    with pytest.raises(ConfigError, match="unique"):
        parse_config({"projects": [{"name": "A", "url": "https://a"}, {"name": "a", "url": "https://b"}]})
    with pytest.raises(ConfigError, match="change"):
        parse_config({"projects": [{"name": "a", "url": "https://a"}], "notify": {"on": "sometimes"}})
    assert main(["run", "-c", str(tmp_path / "nope.toml")]) == 2


def test_cli_init_and_run(server, tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert main(["init"]) == 0 and (tmp_path / "pulse.toml").exists()
    assert main(["init"]) == 1  # won't overwrite
    (tmp_path / "pulse.toml").write_text(
        f'[settings]\nretries = 0\ncheck_ssl = false\n[[projects]]\nname = "Down"\nurl = "{server}/error"\n', encoding="utf-8")
    assert main(["run", "--no-notify"]) == 0
    assert main(["run", "--no-notify", "--fail-on", "down", "-q"]) == 1
    out = capsys.readouterr().out
    assert "Down" in out and (tmp_path / "reports" / "status_report.md").exists() and (tmp_path / "site" / "index.html").exists()
    assert parse_every("30s") == 30 and parse_every("5m") == 300 and parse_every("2") == 120


def test_bundled_config_is_valid():
    from pathlib import Path

    from pulse.config import load_config

    cfg = load_config(Path(__file__).parent.parent / "pulse.toml")
    assert len(cfg.projects) >= 3 and all(p.url.startswith("https://") for p in cfg.projects)


def test_graph_shim_still_imports():
    import graph

    assert hasattr(graph, "app") and hasattr(graph, "build_graph")


def test_history_survives_a_fresh_runner(server, tmp_path, monkeypatch):
    """What the GitHub Actions workflow does: each run starts empty and restores history from the published site."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "pulse.toml").write_text(
        f'[settings]\nretries = 0\ncheck_ssl = false\n[[projects]]\nname = "Flippy"\nurl = "{server}/flip"\n', encoding="utf-8")
    assert main(["run", "--no-notify", "-q", "--out", "r1", "--site", "s1"]) == 0
    (tmp_path / "r2").mkdir()
    (tmp_path / "r2" / "history.jsonl").write_bytes((tmp_path / "s1" / "history.jsonl").read_bytes())
    assert main(["run", "--no-notify", "-q", "--out", "r2", "--site", "s2"]) == 0
    data = json.loads((tmp_path / "s2" / "status.json").read_text())
    assert len(data["projects"][0]["recent"]) == 2 and data["incidents"]
    assert (tmp_path / "s2" / "status_report.md").exists()
