# Product-Pulse guide

Product-Pulse is a LangGraph agent that checks your sites, keeps their history, writes a Markdown status report and a status page, and alerts you when something changes.

```
load_history → health → evaluate → reporter ─┬→ notify → END
                                              └────────→ END   (nothing changed)
```

| Node | What it does |
|---|---|
| `load_history` | Reads the last recorded status of each project from `reports/history.jsonl` |
| `health` | Checks every project at once: HTTP status, response time, expected text, TLS certificate expiry, and the latest Vercel, Netlify or GitHub Actions deployment |
| `evaluate` | Works out the overall status and which projects changed since the last run |
| `reporter` | Writes `status_report.md`, a timestamped copy in `archive/`, `status.json` and the HTML dashboard |
| `notify` | Sends an alert to Slack, Discord, a webhook or email, only when a status changed (or every run, if you choose) |

## Run it on your computer

```bash
git clone https://github.com/valentinakiyungi/product-pulse-dashboard.git
cd product-pulse-dashboard
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"

python -m pulse run              # check once: writes reports/ and site/index.html
open site/index.html             # the status page (macOS; use xdg-open on Linux)
python -m pulse watch --every 5m # keep checking until Ctrl+C
python -m pulse check https://example.com --expect "Example Domain"   # quick one-off check
```

`python -m pulse init` writes a fresh example `pulse.toml`. `python -m pulse run --fail-on down` exits with code 1 when anything is down, which is handy in scripts.

## What counts as down or degraded

| Status | When |
|---|---|
| 🔴 Down | No response or connection error (after `retries`), HTTP 4xx/5xx or a code outside `expect_status`, the page is missing `expect_text`, or the TLS certificate has expired |
| 🟡 Degraded | Slower than `latency_warn_ms`, the certificate expires within `ssl_warn_days`, or the latest deployment failed |
| 🟢 Operational | Everything else |

Uptime counts degraded checks as up.

## Configure projects

Each site is a `[[projects]]` entry in `pulse.toml`:

```toml
[[projects]]
name = "CryptoLens"
url = "https://crypto-lens-zeta.vercel.app/"
expect_text = "CryptoLens"       # optional
expect_status = [200]            # optional; default is any 2xx or 3xx after redirects
latency_warn_ms = 2000           # optional; overrides [settings]
method = "GET"                   # or HEAD
vercel_project = "crypto-lens"   # optional deployment check (needs VERCEL_TOKEN)
# netlify_site = "my-site.netlify.app"   (needs NETLIFY_TOKEN)
# github_repo = "owner/repo"             (latest GitHub Actions run; GITHUB_TOKEN optional)
# github_workflow = "pages.yml"          (only that workflow)
```

A missing token doesn't mark a site as down; the report just notes that the deployment wasn't checked.

## Alerts

Set any of these environment variables (or GitHub repository secrets) to turn a channel on:

| Variable | Channel |
|---|---|
| `SLACK_WEBHOOK_URL` | Slack incoming webhook |
| `DISCORD_WEBHOOK_URL` | Discord webhook |
| `PULSE_WEBHOOK_URL` | Any URL; receives the alert and the full status as JSON |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD` | Email, sent to `email_to` in `[notify]` |

`[notify] on` is `"change"` (default), `"always"` or `"never"`. `python -m pulse run --no-notify` skips alerts once.

## Run it on a schedule with GitHub Actions

`.github/workflows/pulse.yml` checks every 30 minutes and publishes the status page to GitHub Pages.

1. In the repository, open **Settings → Pages** and set **Source** to **GitHub Actions**.
2. Optional: add alert and deployment secrets under **Settings → Secrets and variables → Actions**.
3. Run **Actions → Pulse checks → Run workflow** once. The page appears at `https://<you>.github.io/product-pulse-dashboard/`.

Each run reads the previous history back from the published site (`history.jsonl`), so uptime and incidents carry over without commits to the repository. GitHub may run scheduled workflows a few minutes late, and pauses them in repositories with no activity for 60 days.

## Use the graph in your own code

```python
from pulse.config import load_config
from pulse.agent import app, run

state = run(load_config("pulse.toml"), send_alerts=False)
print(state["label"])            # e.g. "All systems operational"
print(state["report_content"])   # the Markdown report
```

`graph.py` still exposes `app` for code that imported it from the first version.
