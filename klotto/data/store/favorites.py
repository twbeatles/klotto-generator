from __future__ import annotations

import datetime as dt
from collections.abc import Sequence
from typing import Any

from klotto.core.lotto_rules import normalize_numbers
from klotto.data.store.api import StoreAPI


class FavoritesStoreMixin(StoreAPI):
    def normalize_favorite_entry(self, raw: Any) -> dict[str, Any] | None:
        if not isinstance(raw, dict):
            return None
        numbers = normalize_numbers(raw.get("numbers"))
        if not numbers:
            return None
        return {
            "numbers": numbers,
            "memo": str(raw.get("memo") or "")[:200],
            "created_at": str(
                raw.get("created_at")
                or raw.get("date")
                or dt.datetime.now().isoformat()
            ),
        }

    def favorite_key(self, numbers: Sequence[int]) -> tuple[int, ...]:
        return tuple(numbers)

    def add_favorite(
        self, numbers: Sequence[int], memo: str = "", *, save: bool = True
    ) -> bool:
        normalized = normalize_numbers(numbers)
        if not normalized:
            return False
        key = self.favorite_key(normalized)
        if any(
            self.favorite_key(item["numbers"]) == key
            for item in self.state["favorites"]
        ):
            return False
        self.state["favorites"].insert(
            0,
            {
                "numbers": normalized,
                "memo": str(memo)[:200],
                "created_at": dt.datetime.now().isoformat(),
            },
        )
        if save:
            self.save()
        return True

    def add_favorites_many(self, entries: Sequence[dict[str, Any]]) -> int:
        added = 0
        for entry in entries:
            if self.add_favorite(
                entry.get("numbers", []), str(entry.get("memo") or ""), save=False
            ):
                added += 1
        if added:
            self.save()
        return added

    def remove_favorite(self, index: int) -> bool:
        if 0 <= index < len(self.state["favorites"]):
            self.state["favorites"].pop(index)
            self.save()
            return True
        return False

    def clear_favorites(self) -> None:
        self.state["favorites"] = []
        self.save()
