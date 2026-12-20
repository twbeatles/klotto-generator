from __future__ import annotations

import json
import urllib.request
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from klotto.config import APP_CONFIG
from klotto.net.endpoints import (
    DHLOTTERY_LOTTO_INTRO_URL,
    LOTTO_OFFICIAL_DRAW_API_URL,
    WORKER_LATEST_PATH,
    WORKER_RANGE_PATH,
    derive_pension720_list_proxy_url,
)

LOTTO_API_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Referer": DHLOTTERY_LOTTO_INTRO_URL,
    "Accept": "application/json, text/javascript, */*; q=0.01",
    "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7",
    "X-Requested-With": "XMLHttpRequest",
}

WORKER_PROXY_MARKERS = ("/proxy/", "{draw_no}", "{url}")


def normalize_proxy_url(value: Any) -> str:
    raw = str(value or "").strip()
    if not raw:
        return ""
    parts = urlsplit(raw)
    if parts.scheme.lower() not in {"http", "https"} or not parts.netloc:
        return ""
    return urlunsplit(
        (
            parts.scheme.lower(),
            parts.netloc,
            parts.path or "",
            parts.query or "",
            "",
        )
    )


def is_worker_proxy_url(value: Any) -> bool:
    """Worker-style proxy URL인가 (전달 프록시와 구분)."""
    text = str(value or "")
    return any(marker in text for marker in WORKER_PROXY_MARKERS)


def build_custom_single_fetch_urls(
    draw_no: int,
    proxy_url: str = "",
    *,
    source: str = "고급 연결 주소",
) -> list[dict[str, str]]:
    """웹앱 providers.js와 같은 Worker 템플릿 해석."""
    custom_proxy = str(proxy_url or "").strip()
    if not custom_proxy:
        return []
    target_url = f"{LOTTO_OFFICIAL_DRAW_API_URL}{draw_no}"
    if "{draw_no}" in custom_proxy:
        return [
            {
                "label": source,
                "url": custom_proxy.replace("{draw_no}", str(draw_no)),
            }
        ]
    if WORKER_LATEST_PATH in custom_proxy:
        if "draw_no=" in custom_proxy:
            import re

            url = re.sub(
                r"draw_no=\d*", f"draw_no={draw_no}", custom_proxy, count=1
            )
            return [{"label": source, "url": url}]
        delim = "&" if "?" in custom_proxy else "?"
        return [{"label": source, "url": f"{custom_proxy}{delim}draw_no={draw_no}"}]
    if "{url}" in custom_proxy:
        return [
            {
                "label": source,
                "url": custom_proxy.replace("{url}", target_url),
            }
        ]
    from urllib.parse import quote

    return [
        {"label": source, "url": f"{custom_proxy}{quote(target_url, safe='')}"}
    ]


def build_builtin_single_fetch_urls(draw_no: int) -> list[dict[str, str]]:
    """직접 공식 API 호출 (릴레이 폴백 없이 데스크톱 기본)."""
    return [
        {
            "label": "공식 API",
            "url": f"{LOTTO_OFFICIAL_DRAW_API_URL}{draw_no}",
        }
    ]


def build_url_opener(proxy_url: str = "") -> urllib.request.OpenerDirector:
    normalized = normalize_proxy_url(proxy_url)
    if not normalized or is_worker_proxy_url(normalized):
        return urllib.request.build_opener()
    return urllib.request.build_opener(
        urllib.request.ProxyHandler(
            {
                "http": normalized,
                "https": normalized,
            }
        )
    )


def fetch_text(
    url: str,
    *,
    headers: Mapping[str, str] | None = None,
    timeout: int | None = None,
    proxy_url: str = "",
) -> str:
    # Worker-style URL은 전달 프록시가 아니라 직접 조회 대상이다.
    effective_proxy = "" if is_worker_proxy_url(proxy_url) else proxy_url
    request = urllib.request.Request(url, headers=dict(headers or {}))
    opener = build_url_opener(effective_proxy)
    with opener.open(request, timeout=timeout) as response:
        return response.read().decode("utf-8")


def _fetch_candidate_text(
    url: str, *, headers: Mapping[str, str], timeout: int | None
) -> str | None:
    try:
        return fetch_text(url, headers=headers, timeout=timeout, proxy_url="")
    except Exception:
        return None


def fetch_lotto_api_text(draw_no: int, *, proxy_url: str = "") -> str:
    normalized = normalize_proxy_url(proxy_url)
    if normalized and is_worker_proxy_url(normalized):
        candidates = [
            *build_custom_single_fetch_urls(draw_no, normalized),
            *build_builtin_single_fetch_urls(draw_no),
        ]
        seen: set[str] = set()
        for candidate in candidates:
            url = candidate.get("url", "")
            if not url or url in seen:
                continue
            seen.add(url)
            text = _fetch_candidate_text(
                url,
                headers=LOTTO_API_HEADERS,
                timeout=int(APP_CONFIG["API_TIMEOUT"]),
            )
            if text:
                return text
        # 모두 실패하면 기존처럼 공식 URL 직접 조회가 예외를 올리도록 한다.
        return fetch_text(
            f"{LOTTO_OFFICIAL_DRAW_API_URL}{draw_no}",
            headers=LOTTO_API_HEADERS,
            timeout=int(APP_CONFIG["API_TIMEOUT"]),
            proxy_url="",
        )
    return fetch_text(
        f"{LOTTO_OFFICIAL_DRAW_API_URL}{draw_no}",
        headers=LOTTO_API_HEADERS,
        timeout=int(APP_CONFIG["API_TIMEOUT"]),
        proxy_url=proxy_url,
    )


def fetch_proxy_range_payload(
    from_no: int, to_no: int, *, proxy_url: str = ""
) -> dict[str, Any] | None:
    """Worker ``/proxy/range`` 벌크 조회. 실패 시 None."""
    normalized = normalize_proxy_url(proxy_url)
    if not normalized or WORKER_RANGE_PATH not in normalized:
        try:
            base = normalized.split("/proxy/")[0] if "/proxy/" in normalized else ""
        except Exception:
            return None
        if not base:
            return None
        range_url = f"{base}{WORKER_RANGE_PATH}?from={from_no}&to={to_no}"
    else:
        base = normalized.split("/proxy/")[0]
        range_url = f"{base}{WORKER_RANGE_PATH}?from={from_no}&to={to_no}"
    try:
        text = fetch_text(
            range_url,
            headers=LOTTO_API_HEADERS,
            timeout=int(APP_CONFIG["API_TIMEOUT"]),
            proxy_url="",
        )
        payload = json.loads(text)
        return payload if isinstance(payload, dict) else None
    except Exception:
        return None


def derive_pension_proxy_url(lotto_proxy_url: str = "") -> str:
    """연금복권 Worker URL 유도 (웹앱과 동일 규칙)."""
    return derive_pension720_list_proxy_url(lotto_proxy_url)


__all__ = [
    "LOTTO_API_HEADERS",
    "WORKER_PROXY_MARKERS",
    "build_builtin_single_fetch_urls",
    "build_custom_single_fetch_urls",
    "build_url_opener",
    "derive_pension_proxy_url",
    "fetch_lotto_api_text",
    "fetch_proxy_range_payload",
    "fetch_text",
    "is_worker_proxy_url",
    "normalize_proxy_url",
]
