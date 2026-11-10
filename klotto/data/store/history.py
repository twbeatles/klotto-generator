from __future__ import annotations

import datetime as dt
from typing import Any, Dict, List, Optional, Sequence, Tuple

from klotto.config import APP_CONFIG
from klotto.core.lotto_rules import normalize_numbers
from klotto.data.store.api import StoreAPI



class HistoryStoreMixin(StoreAPI):
    def normalize_stored_number_entry(self, raw: Any) -> Optional[Dict[str, Any]]:
        if not isinstance(raw, dict):
            if isinstance(raw, (list, tuple, set)):
                numbers = normalize_numbers(raw)
                if not numbers:
                    return None
                return {'numbers': numbers, 'date': dt.datetime.now().isoformat()}
            return None
        numbers = normalize_numbers(raw.get('numbers'))
        if not numbers:
            return None
        raw_date = raw.get('date') or raw.get('created_at') or dt.datetime.now().isoformat()
        return {'numbers': numbers, 'date': str(raw_date)}

    def merge_history_entries(self, existing: Sequence[Any], incoming: Sequence[Any]) -> List[Dict[str, Any]]:
        merged: List[Dict[str, Any]] = []
        seen: set[tuple[tuple[int, ...], str]] = set()
        for item in [*(existing or []), *(incoming or [])]:
            entry = self.normalize_stored_number_entry(item)
            if not entry:
                continue
            key = (tuple(entry['numbers']), str(entry.get('date') or ''))
            if key in seen:
                continue
            seen.add(key)
            merged.append(entry)
        merged.sort(key=lambda item: str(item.get('date') or ''), reverse=True)
        max_history = int(APP_CONFIG['MAX_HISTORY'])
        return merged[:max_history]

    def add_history_entry(self, numbers: Sequence[int], created_at: Optional[str] = None, *, save: bool = True) -> bool:
        normalized = normalize_numbers(numbers)
        if not normalized:
            return False
        self.state['history'] = self.merge_history_entries(
            [{'numbers': normalized, 'date': created_at or dt.datetime.now().isoformat()}],
            self.state['history'],
        )
        if save:
            self.save()
        return True

    def add_history_many(self, entries: Sequence[Any]) -> List[List[int]]:
        normalized_entries = []
        added_sets: List[List[int]] = []
        for entry in entries:
            normalized = self.normalize_stored_number_entry(entry if isinstance(entry, dict) else {'numbers': entry})
            if not normalized:
                continue
            normalized_entries.append(normalized)
            added_sets.append(list(normalized['numbers']))
        if normalized_entries:
            self.state['history'] = self.merge_history_entries(normalized_entries, self.state['history'])
            self.save()
        return added_sets

    def get_history_number_keys(self) -> set[Tuple[int, ...]]:
        return {tuple(entry['numbers']) for entry in self.state['history'] if isinstance(entry, dict) and normalize_numbers(entry.get('numbers'))}

    def clear_history(self) -> None:
        self.state['history'] = []
        self.save()

