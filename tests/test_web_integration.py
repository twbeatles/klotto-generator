from __future__ import annotations

import json
from pathlib import Path

import pytest

from klotto.config import APP_CONFIG, DHLOTTERY_API_URL
from klotto.core import draws as draws_module
from klotto.core import sync_service
from klotto.core.draws import (
    estimate_latest_draw,
    extract_single_draw_from_payload,
    get_max_allowed_draw_no,
    normalize_draw_date,
    normalize_legacy_draw_payload,
    parse_sync_payload,
)
from klotto.core.sync_service import LottoSyncWorker
from klotto.data.app_state import AppStateStore
from klotto.data.pension720 import PENSION720_OFFICIAL_LIST_URL
from klotto.net import http as http_module
from klotto.net.endpoints import (
    DHLOTTERY_QR_HOSTS,
    LOTTO_OFFICIAL_DRAW_API_URL,
    PENSION720_PROXY_LIST_PATH,
    derive_pension720_list_proxy_url,
    is_allowed_qr_host,
)
from klotto.net.http import (
    build_custom_single_fetch_urls,
    fetch_lotto_api_text,
    is_worker_proxy_url,
    normalize_proxy_url,
)
from klotto.qr_utils import parse_lotto_qr_url
from klotto.ui.scanner import is_lotto_qr_url


def _official_item(draw_no: int = 1234) -> dict:
    return {
        "ltEpsd": draw_no,
        "ltRflYmd": "20260103",
        "tm1WnNo": 1,
        "tm2WnNo": 2,
        "tm3WnNo": 3,
        "tm4WnNo": 4,
        "tm5WnNo": 5,
        "tm6WnNo": 6,
        "bnsWnNo": 7,
        "rnk1WnAmt": 100,
        "rnk1WnNope": 2,
        "rlvtEpslAmt": 0,
        "rlvtEpsdSumNtslAmt": 3000,
    }


def test_endpoints_are_single_source_of_truth():
    assert DHLOTTERY_API_URL == LOTTO_OFFICIAL_DRAW_API_URL + "{}"
    assert PENSION720_OFFICIAL_LIST_URL.endswith(
        "/pt720/selectPstPt720WnList.do"
    )
    assert LOTTO_OFFICIAL_DRAW_API_URL.startswith("https://www.dhlottery.co.kr")
    assert DHLOTTERY_QR_HOSTS == frozenset(
        {"m.dhlottery.co.kr", "www.dhlottery.co.kr", "dhlottery.co.kr"}
    )


def test_referer_follows_worker_upstream_intro():
    assert http_module.LOTTO_API_HEADERS["Referer"].endswith("/lt645/intro")


def test_normalize_proxy_url_preserves_query():
    url = "https://worker.example.dev/proxy/latest?draw_no=1180"
    assert normalize_proxy_url(url) == url
    assert normalize_proxy_url("http://localhost:8080") == "http://localhost:8080"
    assert normalize_proxy_url("socks5://proxy:1080") == ""


def test_worker_proxy_detection():
    assert is_worker_proxy_url("https://w.dev/proxy/latest?draw_no=1")
    assert is_worker_proxy_url("https://w.dev/x?u={url}")
    assert is_worker_proxy_url("https://w.dev/p/{draw_no}")
    assert not is_worker_proxy_url("http://localhost:8080")
    assert not is_worker_proxy_url("")


def test_custom_single_fetch_url_templates():
    urls = build_custom_single_fetch_urls(
        1180, "https://w.dev/proxy/latest?draw_no=5"
    )
    assert urls[0]["url"] == "https://w.dev/proxy/latest?draw_no=1180"

    urls = build_custom_single_fetch_urls(1180, "https://w.dev/proxy/latest")
    assert urls[0]["url"] == "https://w.dev/proxy/latest?draw_no=1180"

    urls = build_custom_single_fetch_urls(
        1180, "https://w.dev/fetch/{draw_no}/x"
    )
    assert urls[0]["url"] == "https://w.dev/fetch/1180/x"

    urls = build_custom_single_fetch_urls(1180, "https://w.dev/?u={url}")
    assert "srchLtEpsd%3D1180" in urls[0]["url"] or "srchLtEpsd=1180" in urls[0][
        "url"
    ]

    urls = build_custom_single_fetch_urls(1180, "https://w.dev/prefix/")
    assert urls[0]["url"].startswith("https://w.dev/prefix/")


def test_derive_pension720_proxy_url():
    derived = derive_pension720_list_proxy_url(
        "https://w.dev/proxy/latest?draw_no=1180"
    )
    assert derived == f"https://w.dev{PENSION720_PROXY_LIST_PATH}"
    assert derive_pension720_list_proxy_url("http://localhost:8080") == ""
    assert derive_pension720_list_proxy_url("") == ""


def test_parse_sync_payload_variants():
    official = {"data": {"list": [_official_item(7)]}}
    assert parse_sync_payload(json.dumps(official)) == official
    # 이중 인코딩
    assert parse_sync_payload(json.dumps(json.dumps(official))) == official
    # contents 래핑
    assert (
        parse_sync_payload(json.dumps({"contents": json.dumps(official)}))
        == official
    )
    # 크롤러 접두사
    assert (
        parse_sync_payload("Title: x\nMarkdown Content:" + json.dumps(official))
        == official
    )
    assert parse_sync_payload("not json") is None
    assert parse_sync_payload("") is None


def test_extract_single_draw_shapes():
    official = {"data": {"list": [_official_item(11)]}}
    single_official = extract_single_draw_from_payload(official)
    assert single_official is not None and single_official["draw_no"] == 11

    hybrid = {
        "data": {"list": [_official_item(12)]},
        "normalized": [
            {
                "draw_no": 12,
                "date": "2026-01-03",
                "numbers": [1, 2, 3, 4, 5, 6],
                "bonus": 7,
            }
        ],
    }
    single_hybrid = extract_single_draw_from_payload(hybrid)
    assert single_hybrid is not None and single_hybrid["draw_no"] == 12

    flat = {
        "draw_no": 13,
        "date": "2026-01-03",
        "numbers": [1, 2, 3, 4, 5, 6],
        "bonus": 7,
    }
    single_flat = extract_single_draw_from_payload({"data": [flat]})
    assert single_flat is not None and single_flat["draw_no"] == 13


def test_draw_validation_rejects_duplicates_and_bonus_collision():
    dup = {
        "drwNo": 9,
        "drwNoDate": "2026-01-03",
        "drwtNo1": 1,
        "drwtNo2": 1,
        "drwtNo3": 3,
        "drwtNo4": 4,
        "drwtNo5": 5,
        "drwtNo6": 6,
        "bnusNo": 7,
    }
    assert normalize_legacy_draw_payload(dup) is None

    collision = dict(dup)
    collision["drwtNo2"] = 2
    collision["bnusNo"] = 6
    assert normalize_legacy_draw_payload(collision) is None


def test_normalize_draw_date_validates_calendar():
    assert normalize_draw_date("20260103") == "2026-01-03"
    assert normalize_draw_date("2026-13-40") == ""
    assert normalize_draw_date("not-a-date") == ""


def test_max_allowed_draw_is_estimate_plus_one():
    assert get_max_allowed_draw_no() == estimate_latest_draw() + 1


def test_fetch_lotto_api_text_uses_worker_template_first(
    monkeypatch: pytest.MonkeyPatch,
):
    seen: list[str] = []

    def fake_fetch_text(url, *, headers=None, timeout=None, proxy_url=""):
        seen.append(url)
        assert proxy_url == ""
        return json.dumps({"data": {"list": [_official_item(21)]}})

    monkeypatch.setattr(http_module, "fetch_text", fake_fetch_text)
    text = fetch_lotto_api_text(
        21, proxy_url="https://w.dev/proxy/latest?draw_no=5"
    )
    assert seen[0] == "https://w.dev/proxy/latest?draw_no=21"
    assert json.loads(text)["data"]["list"][0]["ltEpsd"] == 21


def _record(draw_no: int) -> dict:
    return {
        "draw_no": draw_no,
        "numbers": [1, 2, 3, 4, 5, 6],
        "bonus": 7,
        "date": "2026-01-03",
        "first_prize": 100,
        "first_winners": 1,
        "total_sales": 1000,
    }


def _create_db(path: Path, draw_nos: list[int]) -> None:
    import sqlite3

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
            [(draw_no,) for draw_no in draw_nos],
        )
        conn.commit()


def test_sync_worker_range_fast_path(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    db_path = tmp_path / "lotto.db"
    _create_db(db_path, [1, 2])

    monkeypatch.setattr(sync_service, "estimate_latest_draw", lambda: 4)
    monkeypatch.setattr(
        draws_module, "estimate_latest_draw", lambda *a, **k: 4
    )

    def fake_range(from_no, to_no, *, proxy_url=""):
        assert "/proxy/range" in proxy_url or proxy_url
        rows = [
            {
                "draw_no": 3,
                "date": "2026-01-03",
                "numbers": [1, 2, 3, 4, 5, 6],
                "bonus": 7,
                "prize_amount": 100,
                "winners_count": 1,
                "total_sales": 1000,
            },
            {
                "draw_no": 4,
                "date": "2026-01-03",
                "numbers": [1, 2, 3, 4, 5, 6],
                "bonus": 7,
                "prize_amount": 100,
                "winners_count": 1,
                "total_sales": 1000,
            },
        ]
        return {"data": rows, "missing": []}

    monkeypatch.setattr(sync_service, "fetch_proxy_range_payload", fake_range)

    calls: list[int] = []
    worker = LottoSyncWorker(
        db_path, proxy_url="https://w.dev/proxy/latest?draw_no=4"
    )
    monkeypatch.setattr(
        worker, "_fetch_draw", lambda draw_no: calls.append(draw_no) or None
    )
    results: list[dict] = []
    worker.finished.connect(lambda payload: results.append(payload))
    worker.error.connect(lambda message: pytest.fail(message))
    worker.run()

    assert calls == []
    assert results[0]["status"] == "success"
    assert {r["draw_no"] for r in results[0]["fetched_records"]} == {3, 4}


def test_sync_worker_skips_unreleased_future_draws(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    db_path = tmp_path / "lotto.db"
    _create_db(db_path, [1])
    monkeypatch.setattr(sync_service, "estimate_latest_draw", lambda: 5)
    monkeypatch.setattr(
        draws_module, "estimate_latest_draw", lambda *a, **k: 5
    )

    worker = LottoSyncWorker(db_path, proxy_url="")
    monkeypatch.setattr(
        worker,
        "_get_sync_targets",
        lambda current: {
            "targets": [9999],
            "recent_missing": [],
            "historical_missing": [],
        },
    )
    results: list[dict] = []
    worker.finished.connect(lambda payload: results.append(payload))
    worker.run()
    assert results[0]["failed_draws"] == [9999]
    assert results[0]["fetched_records"] == []


def test_qr_host_allowlist():
    assert parse_lotto_qr_url(
        "http://m.dhlottery.co.kr/?v=1234m010203040506"
    )["draw_no"] == 1234
    assert is_lotto_qr_url("http://m.dhlottery.co.kr/?v=1m010203040506") is True
    assert is_allowed_qr_host("m.dhlottery.co.kr") is True
    with pytest.raises(ValueError):
        parse_lotto_qr_url(
            "http://evil.dhlottery.co.kr/?v=1234m010203040506"
        )
    with pytest.raises(ValueError):
        parse_lotto_qr_url("https://example.com/?v=1234m010203040506")
    assert is_lotto_qr_url("https://example.com/hello") is False
    assert (
        is_lotto_qr_url("http://evil.dhlottery.co.kr/?v=1m010203040506") is False
    )


def test_backup_accepts_webapp_flat_payload(tmp_path: Path, monkeypatch):
    state_file = tmp_path / "app_state.json"
    monkeypatch.setitem(APP_CONFIG, "APP_STATE_FILE", state_file)
    store = AppStateStore(state_file)

    request = {
        "strategyId": "ensemble_weighted",
        "evidenceTier": "t1",
        "params": {},
        "filters": {},
    }
    webapp_payload = {
        "version": 5,
        "exportedAt": "2026-01-01T00:00:00",
        "favorites": [{"numbers": [1, 2, 3, 4, 5, 6], "memo": "web"}],
        "history": [],
        "ticketBook": [
            {
                "numbers": [1, 2, 3, 4, 5, 6],
                "targetDrawNo": 120,
                "source": "import",
                "quantity": 1,
            }
        ],
        "campaigns": [],
        "pension720Tickets": [
            {
                "group": 1,
                "number": "123456",
                "targetDrawNo": 10,
                "source": "import",
            }
        ],
        "pension720Campaigns": [],
        "alertPrefs": {},
        "settings": {
            "theme": "dark",
            "customProxy": "https://w.dev/proxy/latest",
            "strategyPrefs": {"generator": request},
        },
        "localUpdates": [
            {
                "draw_no": 120,
                "date": "2026-01-03",
                "numbers": [1, 2, 3, 4, 5, 6],
                "bonus": 7,
            }
        ],
        "strategyPresets": [],
    }
    result = store.import_backup_payload(webapp_payload, mode="overwrite")
    assert result["favorites"] == 1
    assert result["pension720Tickets"] == 1
    assert result["webappLocalUpdates"] == 1
    assert store.state["theme"] == "dark"
    assert store.state["proxyUrl"] == "https://w.dev/proxy/latest"

    exported = store.export_backup_payload()
    assert exported["version"] == 5
    assert isinstance(exported["favorites"], list)
    assert exported["favorites"]
    # 웹앱 스키마로 바로 읽을 수 있는 평면 키를 포함한다.
    assert "ticketBook" in exported and "settings" in exported
