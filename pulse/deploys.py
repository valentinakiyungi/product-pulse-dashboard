"""Latest deployment status from Vercel, Netlify or GitHub Actions."""

from __future__ import annotations

import os
from dataclasses import asdict, dataclass

import httpx

from .config import Config, Project

# Overridable for tests and self-hosted mirrors.
VERCEL_API = os.environ.get("PULSE_VERCEL_API", "https://api.vercel.com")
NETLIFY_API = os.environ.get("PULSE_NETLIFY_API", "https://api.netlify.com")
GITHUB_API = os.environ.get("PULSE_GITHUB_API", "https://api.github.com")


@dataclass
class DeployInfo:
    provider: str
    status: str  # operational | degraded | down (as a contribution to the site's status)
    state: str  # the provider's own word, e.g. READY, error, failure
    summary: str
    url: str = ""
    created_at: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


def _skip(provider: str, why: str) -> DeployInfo:
    # A missing token or an API hiccup shouldn't mark the site itself as down.
    return DeployInfo(provider, "operational", "unknown", f"{provider}: {why}")


async def vercel(client: httpx.AsyncClient, p: Project) -> DeployInfo:
    token = os.environ.get("VERCEL_TOKEN", "")
    if not token:
        return _skip("Vercel", "set VERCEL_TOKEN to check deployments")
    params = {"projectId": p.vercel_project, "limit": "1", "target": "production"}
    if p.vercel_team:
        params["teamId"] = p.vercel_team
    try:
        r = await client.get(f"{VERCEL_API}/v6/deployments", params=params, headers={"Authorization": f"Bearer {token}"}, timeout=10)
        r.raise_for_status()
        items = r.json().get("deployments") or []
    except (httpx.HTTPError, ValueError) as e:
        return _skip("Vercel", f"couldn't read deployments ({_why(e)})")
    if not items:
        return _skip("Vercel", "no production deployments found")
    d = items[0]
    state = str(d.get("state") or d.get("readyState") or "UNKNOWN").upper()
    url = f"https://{d['url']}" if d.get("url") else ""
    created = _ms_to_iso(d.get("created") or d.get("createdAt"))
    if state == "ERROR":
        return DeployInfo("Vercel", "degraded", state, "Latest Vercel deployment failed", url, created)
    if state == "CANCELED":
        return DeployInfo("Vercel", "operational", state, "Latest Vercel deployment was canceled", url, created)
    word = "ready" if state == "READY" else state.lower()
    return DeployInfo("Vercel", "operational", state, f"Latest Vercel deployment {word}", url, created)


async def netlify(client: httpx.AsyncClient, p: Project) -> DeployInfo:
    token = os.environ.get("NETLIFY_TOKEN", "")
    if not token:
        return _skip("Netlify", "set NETLIFY_TOKEN to check deploys")
    try:
        r = await client.get(f"{NETLIFY_API}/api/v1/sites/{p.netlify_site}/deploys", params={"per_page": "1"},
                             headers={"Authorization": f"Bearer {token}"}, timeout=10)
        r.raise_for_status()
        items = r.json() or []
    except (httpx.HTTPError, ValueError) as e:
        return _skip("Netlify", f"couldn't read deploys ({_why(e)})")
    if not items:
        return _skip("Netlify", "no deploys found")
    d = items[0]
    state = str(d.get("state", "unknown")).lower()
    url, created = d.get("deploy_ssl_url") or d.get("deploy_url") or "", d.get("created_at", "")
    if state == "error":
        msg = d.get("error_message") or "build error"
        return DeployInfo("Netlify", "degraded", state, f"Latest Netlify deploy failed: {msg}", url, created)
    return DeployInfo("Netlify", "operational", state, f"Latest Netlify deploy {state}", url, created)


async def github(client: httpx.AsyncClient, p: Project) -> DeployInfo:
    headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
    if os.environ.get("GITHUB_TOKEN"):
        headers["Authorization"] = f"Bearer {os.environ['GITHUB_TOKEN']}"
    path = f"/repos/{p.github_repo}/actions/workflows/{p.github_workflow}/runs" if p.github_workflow else f"/repos/{p.github_repo}/actions/runs"
    try:
        r = await client.get(f"{GITHUB_API}{path}", params={"per_page": "1", "exclude_pull_requests": "true"}, headers=headers, timeout=10)
        r.raise_for_status()
        runs = r.json().get("workflow_runs") or []
    except (httpx.HTTPError, ValueError) as e:
        return _skip("GitHub Actions", f"couldn't read workflow runs ({_why(e)})")
    if not runs:
        return _skip("GitHub Actions", "no workflow runs yet")
    run = runs[0]
    name, conclusion, state = run.get("name") or "workflow", run.get("conclusion"), run.get("status", "")
    url, created = run.get("html_url", ""), run.get("created_at", "")
    if conclusion in {"failure", "timed_out", "startup_failure"}:
        return DeployInfo("GitHub Actions", "degraded", conclusion, f"Latest “{name}” run failed", url, created)
    if conclusion is None:
        return DeployInfo("GitHub Actions", "operational", state or "in_progress", f"“{name}” is running", url, created)
    return DeployInfo("GitHub Actions", "operational", conclusion, f"Latest “{name}” run: {conclusion}", url, created)


async def deploy_status(client: httpx.AsyncClient, p: Project, cfg: Config) -> DeployInfo | None:
    if p.vercel_project:
        return await vercel(client, p)
    if p.netlify_site:
        return await netlify(client, p)
    if p.github_repo:
        return await github(client, p)
    return None


def _why(e: Exception) -> str:
    if isinstance(e, httpx.HTTPStatusError):
        code = e.response.status_code
        return {401: "token rejected", 403: "access denied or rate limited", 404: "not found"}.get(code, f"HTTP {code}")
    return e.__class__.__name__


def _ms_to_iso(v) -> str:
    import datetime as dt

    if isinstance(v, (int, float)):
        return dt.datetime.fromtimestamp(v / 1000, dt.UTC).replace(microsecond=0).isoformat()
    return str(v or "")
