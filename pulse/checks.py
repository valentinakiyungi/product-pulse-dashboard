"""Health checks: HTTP status, response time, expected text, TLS certificate expiry."""

from __future__ import annotations

import asyncio
import datetime as dt
import socket
import ssl
import time
from dataclasses import asdict, dataclass, field
from urllib.parse import urlsplit

import httpx

from . import __version__
from .config import Config, Project
from .deploys import DeployInfo, deploy_status

OPERATIONAL, DEGRADED, DOWN = "operational", "degraded", "down"
RANK = {OPERATIONAL: 0, DEGRADED: 1, DOWN: 2}
USER_AGENT = f"Product-Pulse/{__version__} (+https://github.com/valentinakiyungi/product-pulse-dashboard)"


@dataclass
class CheckResult:
    project: str
    url: str
    status: str
    summary: str
    checked_at: str
    http_status: int | None = None
    latency_ms: int | None = None
    final_url: str = ""
    ssl_days_left: int | None = None
    deploy: dict | None = None
    problems: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def now_iso() -> str:
    return dt.datetime.now(dt.UTC).replace(microsecond=0).isoformat()


def worst(*statuses: str) -> str:
    return max(statuses, key=lambda s: RANK.get(s, 0), default=OPERATIONAL)


async def _http(client: httpx.AsyncClient, p: Project) -> tuple[httpx.Response | None, int | None, str]:
    """Returns (response, latency_ms, error). Retries connection errors and 5xx."""
    attempts, error, last = p.retries + 1, "", None
    for i in range(attempts):
        start = time.perf_counter()
        try:
            r = await client.request(p.method, p.url, headers=p.headers, timeout=p.timeout_seconds)
            ms = round((time.perf_counter() - start) * 1000)
            last = (r, ms, "")
            if r.status_code < 500:
                return last
        except httpx.TimeoutException:
            error = f"No response within {p.timeout_seconds:g} s"
        except httpx.ConnectError as e:
            error = _connect_reason(e)
        except httpx.ProxyError:
            error = "A network proxy refused the connection"
        except httpx.HTTPError as e:
            error = f"Request failed: {e.__class__.__name__}"
        if i + 1 < attempts:
            await asyncio.sleep(min(2.0, 0.5 * (i + 1)))
    return last if last else (None, None, error)


def _connect_reason(e: Exception) -> str:
    text = str(e).lower()
    if "name or service not known" in text or "nodename nor servname" in text or "getaddrinfo" in text:
        return "Domain name doesn't resolve"
    if "certificate" in text or "ssl" in text:
        return "TLS/SSL handshake failed (certificate problem)"
    if "refused" in text:
        return "Connection refused"
    return "Couldn't connect"


def ssl_days_left(url: str, timeout: float = 8.0) -> int | None:
    """Days until the site's TLS certificate expires, or None for http:// URLs / failures."""
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname:
        return None
    ctx = ssl.create_default_context()
    try:
        with socket.create_connection((parts.hostname, parts.port or 443), timeout=timeout) as sock:
            with ctx.wrap_socket(sock, server_hostname=parts.hostname) as tls:
                cert = tls.getpeercert()
    except (OSError, ssl.SSLError):
        return None
    not_after = cert.get("notAfter") if cert else None
    if not not_after:
        return None
    expires = dt.datetime.fromtimestamp(ssl.cert_time_to_seconds(not_after), dt.UTC)
    return (expires - dt.datetime.now(dt.UTC)).days


async def check_project(client: httpx.AsyncClient, p: Project, cfg: Config) -> CheckResult:
    http_task = asyncio.create_task(_http(client, p))
    ssl_task = asyncio.create_task(asyncio.to_thread(ssl_days_left, p.url)) if p.check_ssl else None
    deploy_task = asyncio.create_task(deploy_status(client, p, cfg)) if (p.vercel_project or p.netlify_site or p.github_repo) else None

    resp, latency, error = await http_task
    days = await ssl_task if ssl_task else None
    deploy: DeployInfo | None = await deploy_task if deploy_task else None

    problems: list[str] = []
    status = OPERATIONAL
    code = resp.status_code if resp is not None else None

    if resp is None:
        status, problems = DOWN, [error or "No response"]
    else:
        ok_codes = p.expect_status or None
        if ok_codes and code not in ok_codes:
            status = DOWN
            problems.append(f"HTTP {code} (expected {', '.join(map(str, ok_codes))})")
        elif not ok_codes and code >= 400:
            status = DOWN
            problems.append(f"HTTP {code} {resp.reason_phrase}".strip())
        if p.expect_text and p.method != "HEAD" and status != DOWN:
            if p.expect_text.lower() not in resp.text.lower():
                status = DOWN
                problems.append(f"Page doesn't contain “{p.expect_text}”")
        if status == OPERATIONAL and latency is not None and latency > p.latency_warn_ms:
            status = DEGRADED
            problems.append(f"Slow: {latency} ms (limit {p.latency_warn_ms} ms)")

    if days is not None:
        if days < 0:
            status = DOWN
            problems.append("TLS certificate has expired")
        elif days < cfg.ssl_warn_days:
            status = worst(status, DEGRADED)
            problems.append(f"TLS certificate expires in {days} day{'s' if days != 1 else ''}")

    if deploy and deploy.status != OPERATIONAL:
        status = worst(status, deploy.status)
        problems.append(deploy.summary)

    if not problems:
        summary = f"OK · HTTP {code} in {latency} ms"
    else:
        summary = "; ".join(problems)

    return CheckResult(
        project=p.name, url=p.url, status=status, summary=summary, checked_at=now_iso(),
        http_status=code, latency_ms=latency, final_url=str(resp.url) if resp is not None else "",
        ssl_days_left=days, deploy=deploy.to_dict() if deploy else None, problems=problems,
    )


async def check_all(cfg: Config) -> list[CheckResult]:
    limits = httpx.Limits(max_connections=20)
    async with httpx.AsyncClient(follow_redirects=True, headers={"User-Agent": USER_AGENT}, limits=limits) as client:
        return list(await asyncio.gather(*(check_project(client, p, cfg) for p in cfg.projects)))
