from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from klotto.config import APP_CONFIG
from klotto.core import sync_service
from klotto.core.sync_service import LottoSyncWorker
from klotto.data.app_state import AppStateStore
from klotto.data.store.verification import (
    MAX_UNVERIFIED_DRAWNOS,
    detect_draw_conflicts,
    normalize_unverified_draw_nos,
    resolve_fetch_source,
)


def _row(draw_no: int, numbers: list[int] | None = None, bonus: int = 7) -> dict:
    return {
        "draw_no": draw_no,
        "date": "2026-01-03",
        "numbers": list(numbers or [1, 2, 3, 4, 5, 6]),
        "bonus": bonus,
    }


def test_normalize_unverified_draw_nos_filters_and_caps():
    assert normalize_unverified_draw_nos([3, 1, 2, 2, 0, -5, "x", None]) == [1, 2, 3]
    assert normalize_unverified_draw_nos("not-a-list") == []
    long_list = list(range(1, MAX_UNVERIFIED_DRAWNOS + 50))
    normalized = normalize_unverified_draw_nos(long_list)
    assert len(normalized) == MAX_UNVERIFIED_DRAWNOS
    assert normalized[-1] == MAX_UNVERIFIED_DRAWNOS + 49


def test_resolve_fetch_source_and_trust():
    assert resolve_fetch_source("https://w.dev/proxy/latest") == "custom_proxy"
    assert resolve_fetch_source("http://localhost:8080") == "official"
    assert resolve_fetch_source("") == "official"
    assert AppStateStore.is_trusted_fetch_source("official") is True
    assert AppStateStore.is_trusted_fetch_source("custom_proxy") is True
    assert AppStateStore.is_trusted_fetch_source("static") is True
    assert AppStateStore.is_trusted_fetch_source("third_party") is False


def test_detect_draw_conflicts():
    existing = [_row(3), _row(4)]
    assert detect_draw_conflicts(existing, [_row(3), _row(4)]) == []
    # 새로 생긴 회차는 충돌이 아니다.
    assert detect_draw_conflicts(existing, [_row(5)]) == []
    # 번호가 다르면 충돌이다.
    assert detect_draw_conflicts(existing, [_row(3, [7, 8, 9, 10, 11, 12])]) == [3]
    # 보너스가 다르면 충돌이다.
    assert detect_draw_conflicts(existing, [_row(4, bonus=9)]) == [4]
    assert detect_draw_conflicts("bad-input", [_row(3)]) == []


def _make_store(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> AppStateStore:
    state_dir = tmp_path / "state"
    monkeypatch.setitem(APP_CONFIG, "FAVORITES_FILE", state_dir / "favorites.json")
    monkeypatch.setitem(APP_CONFIG, "HISTORY_FILE", state_dir / "history.json")
    monkeypatch.setitem(APP_CONFIG, "SETTINGS_FILE", state_dir / "settings.json")
    monkeypatch.setitem(APP_CONFIG, "APP_STATE_FILE", state_dir / "app_state.json")
    return AppStateStore(state_dir / "app_state.json")


def test_store_unverified_roundtrip(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    store = _make_store(monkeypatch, tmp_path)
    assert store.get_unverified_draw_nos() == []

    assert store.mark_draws_unverified([5, 3, 5, 0, -1]) == [3, 5]
    assert store.is_draw_unverified(3) is True
    assert store.is_draw_unverified(4) is False

    assert store.mark_draws_verified([3]) == [5]
    assert store.is_draw_unverified(3) is False

    store.clear_unverified_draws()
    assert store.get_unverified_draw_nos() == []


def test_merge_state_normalizes_unverified(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    store = _make_store(monkeypatch, tmp_path)
    merged = store.merge_state(
        {
            "syncMeta": {
                "unverifiedDrawNos": [9, 9, 2, "bad", -1],
                "mode": "manual_import",
            }
        }
    )
    assert merged["syncMeta"]["unverifiedDrawNos"] == [2, 9]
    assert merged["syncMeta"]["mode"] == "manual_import"


def _create_db(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path) as conn:
        conn.execute(
            "CREATE TABLE draws (draw_no INTEGER PRIMARY KEY, date TEXT,"
            " num1 INTEGER, num2 INTEGER, num3 INTEGER, num4 INTEGER,"
            " num5 INTEGER, num6 INTEGER, bonus INTEGER, prize_amount INTEGER,"
            " winners_count INTEGER, total_sales INTEGER)"
        )
        conn.executemany(
            "INSERT INTO draws (draw_no, date, num1, num2, num3, num4, num5,"
            " num6, bonus, prize_amount, winners_count, total_sales)"
            " VALUES (?, '2026-01-01', 1, 2, 3, 4, 5, 6, 7, 100, 1, 1000)",
            [(row["draw_no"],) for row in rows],
        )
        conn.commit()


def test_worker_reports_conflicts_and_source(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    db_path = tmp_path / "lotto.db"
    _create_db(db_path, [_row(3)])

    monkeypatch.setattr(sync_service, "estimate_latest_draw", lambda: 4)
    from klotto.core import draws as draws_module

    monkeypatch.setattr(draws_module, "estimate_latest_draw", lambda *a, **k: 4)

    worker = LottoSyncWorker(db_path, proxy_url="https://w.dev/proxy/latest")
    changed = _row(3, [11, 12, 13, 14, 15, 16])
    monkeypatch.setattr(worker, "_fetch_draw", lambda draw_no: changed)

    results: list[dict] = []
    worker.finished.connect(lambda payload: results.append(payload))
    worker.error.connect(lambda message: pytest.fail(message))
    worker.run()

    assert results[0]["conflictingDraws"] == [3]
    assert results[0]["fetchSource"] == "custom_proxy"
    assert results[0]["status"] == "success"


def test_worker_clean_sync_has_no_conflicts(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    db_path = tmp_path / "lotto.db"
    _create_db(db_path, [_row(3)])

    monkeypatch.setattr(sync_service, "estimate_latest_draw", lambda: 4)
    from klotto.core import draws as draws_module

    monkeypatch.setattr(draws_module, "estimate_latest_draw", lambda *a, **k: 4)

    worker = LottoSyncWorker(db_path, proxy_url="")
    monkeypatch.setattr(worker, "_fetch_draw", lambda draw_no: _row(4))

    results: list[dict] = []
    worker.finished.connect(lambda payload: results.append(payload))
    worker.error.connect(lambda message: pytest.fail(message))
    worker.run()

    assert results[0]["conflictingDraws"] == []
    assert results[0]["fetchSource"] == "official"
