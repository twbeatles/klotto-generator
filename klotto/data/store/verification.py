"""동기화 신뢰도 추적 (웹앱 verification.js 대응).

중계 릴레이가 아닌 직접/Worker 조회만 사용하므로 출처 자체는 신뢰되지만,
기존 DB 행과 새로 가져온 행이 다르면 해당 회차를 미검증으로 표시하고
다음 성공 동기화에서 일치할 때 검증 완료한다.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from klotto.data.store.api import StoreAPI
from klotto.net.http import is_worker_proxy_url

#: 미검증 목록 상한 (웹앱 MAX_UNVERIFIED_DRAWNOS와 동일).
MAX_UNVERIFIED_DRAWNOS = 200

#: 신뢰 가능한 조회 출처.
TRUSTED_FETCH_SOURCES = frozenset({"official", "official_cache", "custom_proxy", "static"})


def normalize_unverified_draw_nos(raw: Any) -> list[int]:
    """미검증 회차 목록 정규화 (양의 정수, 정렬, 상한)."""
    if not isinstance(raw, (list, tuple)):
        return []
    seen: set[int] = set()
    for item in raw:
        try:
            draw_no = int(item)
        except (TypeError, ValueError):
            continue
        if draw_no > 0:
            seen.add(draw_no)
    return sorted(seen)[-MAX_UNVERIFIED_DRAWNOS:]


def resolve_fetch_source(proxy_url: str = "") -> str:
    """연결 주소에서 조회 출처를 판별한다."""
    if is_worker_proxy_url(proxy_url):
        return "custom_proxy"
    return "official"


def detect_draw_conflicts(
    existing: Iterable[Any],
    incoming: Iterable[Any],
) -> list[int]:
    """같은 회차인데 번호/보너스가 다르면 충돌로 보고한다."""
    previous = {
        int(item.get("draw_no", 0)): item
        for item in existing
        if isinstance(item, Mapping) and int(item.get("draw_no", 0) or 0) > 0
    }
    conflicts: set[int] = set()
    for item in incoming:
        if not isinstance(item, Mapping):
            continue
        try:
            draw_no = int(item.get("draw_no", 0) or 0)
        except (TypeError, ValueError):
            continue
        if draw_no <= 0:
            continue
        old = previous.get(draw_no)
        if old is None:
            continue
        old_numbers = [int(n) for n in (old.get("numbers") or [])]
        new_numbers = [int(n) for n in (item.get("numbers") or [])]
        try:
            old_bonus = int(old.get("bonus", 0) or 0)
            new_bonus = int(item.get("bonus", 0) or 0)
        except (TypeError, ValueError):
            conflicts.add(draw_no)
            continue
        if old_numbers != new_numbers or old_bonus != new_bonus:
            conflicts.add(draw_no)
    return sorted(conflicts)


class VerificationMixin(StoreAPI):
    def get_unverified_draw_nos(self) -> list[int]:
        raw = self.state.get("syncMeta", {}).get("unverifiedDrawNos")
        return normalize_unverified_draw_nos(raw)

    def is_draw_unverified(self, draw_no: int) -> bool:
        try:
            target = int(draw_no)
        except (TypeError, ValueError):
            return False
        return target in self.get_unverified_draw_nos()

    def mark_draws_unverified(self, draw_nos: Iterable[Any]) -> list[int]:
        merged = normalize_unverified_draw_nos(
            [*self.get_unverified_draw_nos(), *draw_nos]
        )
        self.state["syncMeta"] = {**self.state["syncMeta"], "unverifiedDrawNos": merged}
        self.save()
        return merged

    def mark_draws_verified(self, draw_nos: Iterable[Any]) -> list[int]:
        drop: set[int] = set()
        for item in draw_nos or []:
            try:
                parsed = int(item)
            except (TypeError, ValueError):
                continue
            if parsed > 0:
                drop.add(parsed)
        if not drop:
            return self.get_unverified_draw_nos()
        remaining = [
            draw_no for draw_no in self.get_unverified_draw_nos() if draw_no not in drop
        ]
        self.state["syncMeta"] = {
            **self.state["syncMeta"],
            "unverifiedDrawNos": remaining,
        }
        self.save()
        return remaining

    def clear_unverified_draws(self) -> None:
        self.state["syncMeta"] = {**self.state["syncMeta"], "unverifiedDrawNos": []}
        self.save()

    @staticmethod
    def is_trusted_fetch_source(source: str = "") -> bool:
        return str(source or "") in TRUSTED_FETCH_SOURCES

    @staticmethod
    def resolve_fetch_source(proxy_url: str = "") -> str:
        return resolve_fetch_source(proxy_url)


__all__ = [
    "MAX_UNVERIFIED_DRAWNOS",
    "TRUSTED_FETCH_SOURCES",
    "VerificationMixin",
    "detect_draw_conflicts",
    "normalize_unverified_draw_nos",
    "resolve_fetch_source",
]
