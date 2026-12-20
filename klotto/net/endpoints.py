"""Canonical registry of third-party lottery endpoints.

Single source of truth for official Donghaeng Lottery URLs, QR hosts, and
the Cloudflare Worker proxy conventions shared with the web app
(``lotto---webapp`` ``assets/modules/core/data/endpoints.js``).

Import from here instead of hardcoding official URLs in other modules.
"""

from __future__ import annotations

from urllib.parse import urlparse

DHLOTTERY_ORIGIN = "https://www.dhlottery.co.kr"

DHLOTTERY_HOSTNAME = "www.dhlottery.co.kr"

#: Browser network-probe target + default Worker Referer base.
DHLOTTERY_WEB_ROOT = DHLOTTERY_ORIGIN + "/"

#: Worker upstream Referer for Lotto 6/45 official JSON.
DHLOTTERY_LOTTO_INTRO_URL = DHLOTTERY_ORIGIN + "/lt645/intro"

#: Per-draw Lotto 6/45 official JSON. Append a draw number.
LOTTO_OFFICIAL_DRAW_API_URL = (
    DHLOTTERY_ORIGIN + "/lt645/selectPstLt645Info.do?srchLtEpsd="
)

#: Pension720+ official winning-list JSON.
PENSION720_OFFICIAL_LIST_URL = (
    DHLOTTERY_ORIGIN + "/pt720/selectPstPt720WnList.do"
)

#: Derived Worker path serving the pension winning list.
PENSION720_PROXY_LIST_PATH = "/proxy/pension720/list"

#: Worker range endpoint path prefix.
WORKER_RANGE_PATH = "/proxy/range"

#: Worker latest-draw endpoint path prefix.
WORKER_LATEST_PATH = "/proxy/latest"

#: Paper-ticket QR hosts printed on official tickets.
#: Lookalike subdomains (e.g. ``evil.dhlottery.co.kr``) must stay rejected.
DHLOTTERY_QR_HOSTS = frozenset(
    {"m.dhlottery.co.kr", "www.dhlottery.co.kr", "dhlottery.co.kr"}
)

#: ``?url=`` passthrough allowlist: same host, official data paths only.
ALLOWED_DHLOTTERY_PATH_PREFIXES = ("/lt645/", "/pt720/")

#: Future-draw slack accepted by the proxy (latest estimate + 1).
MAX_FUTURE_DRAW_SLACK = 1

#: Worker ``/proxy/range`` maximum window (mirrors ``proxy/worker.js``).
MAX_PROXY_RANGE = 40


def is_allowed_qr_host(host: str) -> bool:
    """Return True only for the exact official QR hosts."""
    return str(host or "").strip().lower() in DHLOTTERY_QR_HOSTS


def is_allowed_dhlottery_proxy_path(path: str) -> bool:
    """Return True for official data paths allowed through ``?url=``."""
    pathname = str(path or "")
    return pathname.startswith(ALLOWED_DHLOTTERY_PATH_PREFIXES)


def normalize_qr_host(url: str) -> str:
    """Extract the lowercase hostname of a QR URL (``""`` when invalid)."""
    try:
        return str(urlparse(str(url or "")).hostname or "").lower()
    except ValueError:
        return ""


def derive_pension720_list_proxy_url(lotto_proxy_url: str = "") -> str:
    """Derive the pension list URL from a lotto ``/proxy/latest`` URL.

    Mirrors ``derivePension720ListProxyUrl`` in the web app. Returns ``""``
    when the input is not a Worker-style lotto proxy URL.
    """
    raw = str(lotto_proxy_url or "").strip()
    if not raw or PENSION720_PROXY_LIST_PATH in raw:
        return raw if PENSION720_PROXY_LIST_PATH in raw else ""
    try:
        parsed = urlparse(raw)
    except ValueError:
        return ""
    if not parsed.scheme or not parsed.netloc:
        return ""
    if WORKER_LATEST_PATH in parsed.path:
        path = parsed.path.replace(WORKER_LATEST_PATH, PENSION720_PROXY_LIST_PATH)
        return f"{parsed.scheme}://{parsed.netloc}{path}"
    return ""


__all__ = [
    "ALLOWED_DHLOTTERY_PATH_PREFIXES",
    "DHLOTTERY_HOSTNAME",
    "DHLOTTERY_LOTTO_INTRO_URL",
    "DHLOTTERY_ORIGIN",
    "DHLOTTERY_QR_HOSTS",
    "DHLOTTERY_WEB_ROOT",
    "LOTTO_OFFICIAL_DRAW_API_URL",
    "MAX_FUTURE_DRAW_SLACK",
    "MAX_PROXY_RANGE",
    "PENSION720_OFFICIAL_LIST_URL",
    "PENSION720_PROXY_LIST_PATH",
    "WORKER_LATEST_PATH",
    "WORKER_RANGE_PATH",
    "derive_pension720_list_proxy_url",
    "is_allowed_dhlottery_proxy_path",
    "is_allowed_qr_host",
    "normalize_qr_host",
]
