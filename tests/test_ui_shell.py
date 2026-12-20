from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QApplication, QWidget

from klotto.config import APP_CONFIG
from klotto.data.app_state import AppStateStore
from klotto.ui.main_window import window as window_module
from klotto.ui.main_window.pages import check as check_page_module
from klotto.ui.main_window.pages import data as data_page_module
from klotto.ui.main_window.pages import (
    number_generation as number_generation_page_module,
)
from klotto.ui.main_window.pages import pension720 as pension720_page_module
from klotto.ui.widgets import strategy_editor as strategy_editor_module


class StubWinningInfoWidget(QWidget):
    dataLoaded = Signal(dict)

    def __init__(self, *args, **kwargs):
        super().__init__()


class FakeStatsManager:
    def __init__(self, winning_data: list[dict[str, Any]]):
        self.winning_data = [dict(item) for item in winning_data]
        self.reloaded = False

    def reload_from_db(self) -> None:
        self.reloaded = True

    def get_frequency_analysis(self) -> dict[str, list[tuple[int, int]]]:
        counts = {number: 0 for number in range(1, 46)}
        for draw in self.winning_data:
            for number in draw.get("numbers", []):
                counts[int(number)] += 1
        ordered = sorted(
            counts.items(), key=lambda item: (item[1], item[0]), reverse=True
        )
        return {
            "most_common": ordered[:10],
            "least_common": list(reversed(ordered[-10:])),
        }

    def upsert_winning_data(
        self, draw_no: int, numbers: list[int], bonus: int, **kwargs
    ):
        record = {
            "draw_no": draw_no,
            "numbers": list(numbers),
            "bonus": bonus,
            **kwargs,
        }
        for index, existing in enumerate(self.winning_data):
            if int(existing.get("draw_no", 0)) == int(draw_no):
                self.winning_data[index] = record
                return "updated"
        self.winning_data.append(record)
        self.winning_data.sort(
            key=lambda item: int(item.get("draw_no", 0)), reverse=True
        )
        return "inserted"

    def get_draw_data(self, draw_no: int):
        for item in self.winning_data:
            if int(item.get("draw_no", 0)) == int(draw_no):
                return dict(item)
        return None


def _configure_app_paths(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> AppStateStore:
    state_dir = tmp_path / "state"
    monkeypatch.setitem(APP_CONFIG, "FAVORITES_FILE", state_dir / "favorites.json")
    monkeypatch.setitem(APP_CONFIG, "HISTORY_FILE", state_dir / "history.json")
    monkeypatch.setitem(APP_CONFIG, "SETTINGS_FILE", state_dir / "settings.json")
    monkeypatch.setitem(APP_CONFIG, "APP_STATE_FILE", state_dir / "app_state.json")
    return AppStateStore(state_dir / "app_state.json")


@pytest.fixture(scope="session")
def qapp() -> Iterator[QApplication]:
    app = QApplication.instance() or QApplication([])
    assert isinstance(app, QApplication)
    yield app
    try:
        app.closeAllWindows()
        app.processEvents()
        app.processEvents()
    except Exception:
        pass


def _build_app(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    winning_data: list[dict[str, Any]],
    *,
    expected_latest_draw: int,
    generator_options: dict[str, Any] | None = None,
):
    store = _configure_app_paths(monkeypatch, tmp_path)
    if generator_options:
        store.state["generatorOptions"] = store.normalize_generator_options(
            generator_options
        )
        store.save()
    fake_stats = FakeStatsManager(winning_data)
    monkeypatch.setattr(window_module, "get_shared_store", lambda: store)
    monkeypatch.setattr(window_module, "WinningStatsManager", lambda: fake_stats)
    monkeypatch.setattr(
        number_generation_page_module, "WinningInfoWidget", StubWinningInfoWidget
    )
    monkeypatch.setattr(
        window_module, "estimate_latest_draw", lambda: expected_latest_draw
    )
    app = window_module.LottoApp()
    return app, store, fake_stats


def test_navigation_and_data_health_gate(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    app, store, fake_stats = _build_app(
        monkeypatch,
        tmp_path,
        [
            {
                "draw_no": 3,
                "numbers": [1, 2, 3, 4, 5, 6],
                "bonus": 7,
                "date": "2026-04-01",
            },
            {
                "draw_no": 1,
                "numbers": [7, 8, 9, 10, 11, 12],
                "bonus": 13,
                "date": "2026-03-18",
            },
        ],
        expected_latest_draw=4,
    )
    try:
        assert app.windowTitle() == f"{APP_CONFIG['APP_NAME']} v{APP_CONFIG['VERSION']}"
        assert app.nav_list.count() == 8
        app.nav_list.setCurrentRow(3)
        assert app.stack.currentIndex() == 3

        assert store.state["dataHealth"]["availability"] == "partial"
        assert not app.ai_page.generate_btn.isEnabled()
        assert not app.backtest_page.run_btn.isEnabled()

        fake_stats.winning_data = [
            {
                "draw_no": 3,
                "numbers": [1, 2, 3, 4, 5, 6],
                "bonus": 7,
                "date": "2026-04-01",
            },
            {
                "draw_no": 2,
                "numbers": [7, 8, 9, 10, 11, 12],
                "bonus": 13,
                "date": "2026-03-25",
            },
            {
                "draw_no": 1,
                "numbers": [14, 15, 16, 17, 18, 19],
                "bonus": 20,
                "date": "2026-03-18",
            },
        ]
        app.refresh_all_views()

        assert store.state["dataHealth"]["availability"] == "full"
        assert app.ai_page.generate_btn.isEnabled()
        assert app.backtest_page.run_btn.isEnabled()
    finally:
        app.close()


def test_data_page_remove_and_clear_actions(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    app, store, _fake_stats = _build_app(
        monkeypatch,
        tmp_path,
        [
            {
                "draw_no": 3,
                "numbers": [1, 2, 3, 4, 5, 6],
                "bonus": 7,
                "date": "2026-04-01",
            },
            {
                "draw_no": 2,
                "numbers": [7, 8, 9, 10, 11, 12],
                "bonus": 13,
                "date": "2026-03-25",
            },
            {
                "draw_no": 1,
                "numbers": [14, 15, 16, 17, 18, 19],
                "bonus": 20,
                "date": "2026-03-18",
            },
        ],
        expected_latest_draw=3,
    )
    try:
        store.add_favorite([1, 2, 3, 4, 5, 6], memo="fav")
        store.add_history_entry([7, 8, 9, 10, 11, 12], created_at="2026-04-15T10:00:00")
        store.add_tickets_bulk(
            [
                {
                    "id": "ticket-1",
                    "numbers": [3, 8, 13, 21, 34, 42],
                    "targetDrawNo": 3,
                    "source": "generator",
                    "campaignId": "campaign-1",
                    "quantity": 1,
                }
            ],
            winning_data=app.stats_manager.winning_data,
        )
        store.add_campaign(
            {
                "id": "campaign-1",
                "name": "April campaign",
                "startDrawNo": 3,
                "weeks": 1,
                "setsPerWeek": 1,
            }
        )
        app.refresh_all_views()

        app.data_page.tabs.setCurrentIndex(0)
        app.data_page.tables["favorites"].selectRow(0)
        app.data_page.remove_selected()
        assert store.state["favorites"] == []

        app.data_page.tabs.setCurrentIndex(2)
        app.data_page.clear_current_tab()
        assert store.state["ticketBook"] == []
        assert store.state["campaigns"] == []
    finally:
        app.close()


def test_backup_export_uses_lotto_pension_prefix(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    app, _store, _fake_stats = _build_app(
        monkeypatch,
        tmp_path,
        [
            {
                "draw_no": 1,
                "numbers": [1, 2, 3, 4, 5, 6],
                "bonus": 7,
                "date": "2026-04-01",
            }
        ],
        expected_latest_draw=1,
    )
    dialog_defaults: list[str] = []
    exported: list[tuple[dict[str, Any], str]] = []

    def fake_get_save_file_name(_parent, _title, default_name, _filter):
        dialog_defaults.append(default_name)
        return str(tmp_path / "backup.json"), ""

    monkeypatch.setattr(
        window_module.QFileDialog, "getSaveFileName", fake_get_save_file_name
    )
    monkeypatch.setattr(
        data_page_module.DataExporter,
        "export_any_json",
        staticmethod(
            lambda payload, filepath: exported.append((payload, filepath)) or True
        ),
    )
    try:
        app.data_page.export_backup()

        assert dialog_defaults
        assert dialog_defaults[0].startswith(f"{APP_CONFIG['BACKUP_EXPORT_PREFIX']}_")
        assert dialog_defaults[0].endswith(".json")
        assert exported[0][0]["app"] == APP_CONFIG["APP_NAME"]
    finally:
        app.close()


def test_refresh_all_views_preserves_form_state(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    app, store, _fake_stats = _build_app(
        monkeypatch,
        tmp_path,
        [
            {
                "draw_no": 3,
                "numbers": [1, 2, 3, 4, 5, 6],
                "bonus": 7,
                "date": "2026-04-01",
            },
            {
                "draw_no": 2,
                "numbers": [7, 8, 9, 10, 11, 12],
                "bonus": 13,
                "date": "2026-03-25",
            },
            {
                "draw_no": 1,
                "numbers": [14, 15, 16, 17, 18, 19],
                "bonus": 20,
                "date": "2026-03-18",
            },
        ],
        expected_latest_draw=3,
    )
    try:
        app.generator_page.set_count_spin.setValue(9)
        app.generator_page.fixed_input.setPlainText("1, 2")
        app.generator_page.exclude_input.setPlainText("3, 4")
        app.ai_page.set_count_spin.setValue(7)
        app.ai_page.fixed_input.setPlainText("5, 6")
        app.backtest_page.start_draw_spin.setValue(1)
        app.backtest_page.end_draw_spin.setValue(2)
        app.backtest_page.qty_spin.setValue(4)
        selected_before = set()
        if app.backtest_page.strategy_list.count() > 0:
            first_item = app.backtest_page.strategy_list.item(0)
            assert first_item is not None
            first_item.setSelected(True)
            selected_before.add(
                str(first_item.data(window_module.Qt.ItemDataRole.UserRole))
            )
        if app.backtest_page.strategy_list.count() > 1:
            second_item = app.backtest_page.strategy_list.item(1)
            assert second_item is not None
            second_item.setSelected(True)
            selected_before.add(
                str(second_item.data(window_module.Qt.ItemDataRole.UserRole))
            )

        app.refresh_all_views()

        assert app.generator_page.set_count_spin.value() == 9
        assert app.generator_page.fixed_input.toPlainText() == "1, 2"
        assert app.generator_page.exclude_input.toPlainText() == "3, 4"
        assert app.ai_page.set_count_spin.value() == 7
        assert app.ai_page.fixed_input.toPlainText() == "5, 6"
        assert app.backtest_page.start_draw_spin.value() == 1
        assert app.backtest_page.end_draw_spin.value() == 2
        assert app.backtest_page.qty_spin.value() == 4
        assert store.state["generatorOptions"]["num_sets"] == 9
        assert store.state["generatorOptions"]["fixed_nums"] == "1, 2"
        assert store.state["generatorOptions"]["exclude_nums"] == "3, 4"
        assert {
            str(item.data(window_module.Qt.ItemDataRole.UserRole))
            for item in app.backtest_page.strategy_list.selectedItems()
        } == selected_before
    finally:
        app.close()


def test_generation_input_conflict_warns_before_task(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    app, _store, _fake_stats = _build_app(
        monkeypatch,
        tmp_path,
        [
            {
                "draw_no": 3,
                "numbers": [1, 2, 3, 4, 5, 6],
                "bonus": 7,
                "date": "2026-04-01",
            },
            {
                "draw_no": 2,
                "numbers": [7, 8, 9, 10, 11, 12],
                "bonus": 13,
                "date": "2026-03-25",
            },
            {
                "draw_no": 1,
                "numbers": [14, 15, 16, 17, 18, 19],
                "bonus": 20,
                "date": "2026-03-18",
            },
        ],
        expected_latest_draw=3,
    )
    warnings: list[tuple[Any, ...]] = []
    monkeypatch.setattr(
        window_module.QMessageBox,
        "warning",
        lambda *args, **_kwargs: warnings.append(args),
    )
    try:
        app.generator_page.fixed_input.setPlainText("1")
        app.generator_page.exclude_input.setPlainText("1")

        app.generator_page.run_generation()

        assert warnings
        assert "겹칩니다" in str(warnings[0][2])
        assert app.generator_page._task is None
    finally:
        app.close()


def test_generator_options_restore_and_persist(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    app, store, _fake_stats = _build_app(
        monkeypatch,
        tmp_path,
        [
            {
                "draw_no": 2,
                "numbers": [1, 2, 3, 4, 5, 6],
                "bonus": 7,
                "date": "2026-04-01",
            },
            {
                "draw_no": 1,
                "numbers": [7, 8, 9, 10, 11, 12],
                "bonus": 13,
                "date": "2026-03-25",
            },
        ],
        expected_latest_draw=2,
        generator_options={
            "num_sets": 7,
            "fixed_nums": "1, 2",
            "exclude_nums": "10-12",
            "check_consecutive": False,
            "consecutive_limit": 2,
        },
    )
    try:
        assert app.generator_page.set_count_spin.value() == 7
        assert app.generator_page.fixed_input.toPlainText() == "1, 2"
        assert app.generator_page.exclude_input.toPlainText() == "10-12"
        assert app.generator_page.strategy_editor.max_consecutive_spin.value() == -1

        app.generator_page.set_count_spin.setValue(6)
        app.generator_page.fixed_input.setPlainText("3")
        app.generator_page.exclude_input.setPlainText("20")
        app.generator_page.strategy_editor.max_consecutive_spin.setValue(1)
        app.generator_page._persist_generator_options()

        assert store.state["generatorOptions"] == {
            "num_sets": 6,
            "fixed_nums": "3",
            "exclude_nums": "20",
            "check_consecutive": True,
            "consecutive_limit": 1,
        }
    finally:
        app.close()


def test_settings_page_saves_proxy_and_alert_preferences(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    app, store, _fake_stats = _build_app(
        monkeypatch,
        tmp_path,
        [
            {
                "draw_no": 3,
                "numbers": [1, 2, 3, 4, 5, 6],
                "bonus": 7,
                "date": "2026-04-01",
            },
            {
                "draw_no": 2,
                "numbers": [7, 8, 9, 10, 11, 12],
                "bonus": 13,
                "date": "2026-03-25",
            },
            {
                "draw_no": 1,
                "numbers": [14, 15, 16, 17, 18, 19],
                "bonus": 20,
                "date": "2026-03-18",
            },
        ],
        expected_latest_draw=3,
    )
    try:
        app.settings_page.proxy_input.setText("not-a-proxy")
        app.settings_page._save_proxy()
        assert store.state["proxyUrl"] == ""

        app.settings_page.proxy_input.setText("http://localhost:8080")
        app.settings_page._save_proxy()
        assert store.state["proxyUrl"] == "http://localhost:8080"

        app.settings_page.enable_in_app_chk.setChecked(False)
        app.settings_page.notify_new_result_chk.setChecked(False)
        assert store.state["alertPrefs"]["enableInApp"] is False
        assert store.state["alertPrefs"]["notifyOnNewResult"] is False
    finally:
        app.close()


def test_sync_finish_settles_existing_tickets_and_updates_success_meta(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    app, store, _fake_stats = _build_app(
        monkeypatch,
        tmp_path,
        [
            {
                "draw_no": 3,
                "numbers": [7, 8, 9, 10, 11, 12],
                "bonus": 13,
                "date": "2026-04-01",
            },
            {
                "draw_no": 2,
                "numbers": [14, 15, 16, 17, 18, 19],
                "bonus": 20,
                "date": "2026-03-25",
            },
            {
                "draw_no": 1,
                "numbers": [21, 22, 23, 24, 25, 26],
                "bonus": 27,
                "date": "2026-03-18",
            },
        ],
        expected_latest_draw=4,
    )
    try:
        store.add_tickets_bulk(
            [
                {
                    "numbers": [1, 2, 3, 4, 5, 6],
                    "targetDrawNo": 4,
                    "source": "generator",
                    "quantity": 1,
                }
            ],
            winning_data=app.stats_manager.winning_data,
        )
        assert store.state["ticketBook"][0]["checked"] is None

        app._sync_start_latest_draw = 3
        app._on_sync_finished(
            {
                "mode": "standard",
                "fetched_records": [
                    {
                        "draw_no": 4,
                        "numbers": [1, 2, 3, 4, 5, 6],
                        "bonus": 7,
                        "date": "2026-04-08",
                        "first_prize": 1000000000,
                        "first_winners": 10,
                        "total_sales": 5000000000,
                    }
                ],
                "failed_draws": [],
                "recentMissingCount": 1,
                "historicalMissingCount": 0,
                "cancelled": False,
            }
        )

        assert store.state["ticketBook"][0]["checked"]["rank"] == 1
        assert store.state["syncMeta"]["mode"] == "standard"
        assert store.state["syncMeta"]["lastSuccessDrawNo"] == 4
        assert (
            "새 최신 회차 4회 결과를 반영했습니다."
            in app.settings_page.log.toPlainText()
        )
        assert store.state["dataHealth"]["availability"] == "full"
    finally:
        app.close()


def test_sync_warning_updates_warning_meta_without_touching_last_success(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    app, store, _fake_stats = _build_app(
        monkeypatch,
        tmp_path,
        [
            {
                "draw_no": 3,
                "numbers": [7, 8, 9, 10, 11, 12],
                "bonus": 13,
                "date": "2026-04-01",
            },
            {
                "draw_no": 2,
                "numbers": [14, 15, 16, 17, 18, 19],
                "bonus": 20,
                "date": "2026-03-25",
            },
            {
                "draw_no": 1,
                "numbers": [21, 22, 23, 24, 25, 26],
                "bonus": 27,
                "date": "2026-03-18",
            },
        ],
        expected_latest_draw=4,
    )
    try:
        store.state["syncMeta"]["lastSuccessAt"] = ""
        store.state["syncMeta"]["lastSuccessDrawNo"] = 0
        app._on_sync_finished(
            {
                "mode": "standard",
                "fetched_records": [
                    {
                        "draw_no": 4,
                        "numbers": [1, 2, 3, 4, 5, 6],
                        "bonus": 7,
                        "date": "2026-04-08",
                        "first_prize": 1000000000,
                        "first_winners": 10,
                        "total_sales": 5000000000,
                    }
                ],
                "failed_draws": [5],
                "recentMissingCount": 1,
                "historicalMissingCount": 0,
                "cancelled": False,
            }
        )

        assert store.state["syncMeta"]["lastSuccessAt"] == ""
        assert store.state["syncMeta"]["lastSuccessDrawNo"] == 0
        assert store.state["syncMeta"]["lastWarningAt"] != ""
        assert "5" in store.state["syncMeta"]["lastWarningMessage"]
    finally:
        app.close()


def test_strategy_presets_can_be_saved_loaded_and_deleted(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    app, store, _fake_stats = _build_app(
        monkeypatch,
        tmp_path,
        [
            {
                "draw_no": 3,
                "numbers": [1, 2, 3, 4, 5, 6],
                "bonus": 7,
                "date": "2026-04-01",
            },
            {
                "draw_no": 2,
                "numbers": [7, 8, 9, 10, 11, 12],
                "bonus": 13,
                "date": "2026-03-25",
            },
            {
                "draw_no": 1,
                "numbers": [14, 15, 16, 17, 18, 19],
                "bonus": 20,
                "date": "2026-03-18",
            },
        ],
        expected_latest_draw=3,
    )
    try:
        editor = app.generator_page.strategy_editor
        editor.lookback_spin.setValue(33)
        monkeypatch.setattr(
            strategy_editor_module.QInputDialog,
            "getText",
            lambda *args, **kwargs: ("테스트 프리셋", True),
        )
        editor.save_current_preset()

        presets = store.get_strategy_presets("generator")
        assert len(presets) == 1
        assert presets[0]["name"] == "테스트 프리셋"

        editor.lookback_spin.setValue(44)
        preset_index = editor.preset_combo.findData(presets[0]["id"])
        editor.preset_combo.setCurrentIndex(preset_index)
        editor.load_selected_preset()
        assert editor.lookback_spin.value() == 33

        monkeypatch.setattr(
            strategy_editor_module.QMessageBox,
            "question",
            lambda *args, **kwargs: (
                strategy_editor_module.QMessageBox.StandardButton.Yes
            ),
        )
        editor.delete_selected_preset()
        assert store.get_strategy_presets("generator") == []
    finally:
        app.close()


def test_sync_meta_distinguishes_failure_and_cancelled(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    app, store, _fake_stats = _build_app(
        monkeypatch,
        tmp_path,
        [
            {
                "draw_no": 3,
                "numbers": [7, 8, 9, 10, 11, 12],
                "bonus": 13,
                "date": "2026-04-01",
            },
            {
                "draw_no": 2,
                "numbers": [14, 15, 16, 17, 18, 19],
                "bonus": 20,
                "date": "2026-03-25",
            },
            {
                "draw_no": 1,
                "numbers": [21, 22, 23, 24, 25, 26],
                "bonus": 27,
                "date": "2026-03-18",
            },
        ],
        expected_latest_draw=4,
    )
    try:
        app._on_sync_finished(
            {
                "mode": "standard",
                "fetched_records": [],
                "failed_draws": [4],
                "cancelled": False,
            }
        )
        assert store.state["syncMeta"]["lastFailureAt"]
        assert "4" in store.state["syncMeta"]["lastFailureMessage"]

        app._on_sync_finished(
            {
                "mode": "standard",
                "fetched_records": [],
                "failed_draws": [],
                "cancelled": True,
            }
        )
        assert store.state["syncMeta"]["lastWarningAt"]
        assert (
            store.state["syncMeta"]["lastWarningMessage"] == "동기화가 취소되었습니다."
        )
    finally:
        app.close()


def test_qr_scan_and_excel_buttons_call_connected_flows(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    db_path = tmp_path / "lotto_history.db"
    db_path.write_bytes(b"placeholder")
    monkeypatch.setitem(APP_CONFIG, "LOTTO_HISTORY_DB", db_path)
    app, _store, _fake_stats = _build_app(
        monkeypatch,
        tmp_path,
        [
            {
                "draw_no": 1,
                "numbers": [1, 2, 3, 4, 5, 6],
                "bonus": 7,
                "date": "2026-04-01",
            }
        ],
        expected_latest_draw=1,
    )
    qr_payloads: list[Any] = []
    excel_paths: list[Path] = []

    class FakeScanner:
        def __init__(self, *_args, **_kwargs):
            self.scanned_data = {"draw_no": 1, "sets": [[1, 2, 3, 4, 5, 6]]}

        def exec(self):
            return window_module.QDialog.DialogCode.Accepted

    class FakeWinningCheckDialog:
        def __init__(self, *_args, qr_payload=None, **_kwargs):
            qr_payloads.append(qr_payload)

        def exec(self):
            return None

    import scripts.export_to_excel as excel_module

    monkeypatch.setattr(check_page_module, "QRCodeScannerDialog", FakeScanner)
    monkeypatch.setattr(check_page_module, "WinningCheckDialog", FakeWinningCheckDialog)
    monkeypatch.setattr(excel_module, "ensure_openpyxl", lambda: True)
    monkeypatch.setattr(
        excel_module,
        "export_to_excel",
        lambda path: excel_paths.append(Path(path)) or True,
    )
    monkeypatch.setattr(
        data_page_module.QFileDialog,
        "getSaveFileName",
        lambda *_args, **_kwargs: (str(tmp_path / "out.xlsx"), ""),
    )
    try:
        app.check_page.open_qr_scanner()
        app.data_page.export_winning_excel()

        assert qr_payloads == [{"draw_no": 1, "sets": [[1, 2, 3, 4, 5, 6]]}]
        assert excel_paths == [tmp_path / "out.xlsx"]
    finally:
        app.close()


def test_backtest_strategy_list_refreshes_when_experimental_toggle_changes(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    app, _store, _fake_stats = _build_app(
        monkeypatch,
        tmp_path,
        [
            {
                "draw_no": 3,
                "numbers": [1, 2, 3, 4, 5, 6],
                "bonus": 7,
                "date": "2026-04-01",
            },
            {
                "draw_no": 2,
                "numbers": [7, 8, 9, 10, 11, 12],
                "bonus": 13,
                "date": "2026-03-25",
            },
            {
                "draw_no": 1,
                "numbers": [14, 15, 16, 17, 18, 19],
                "bonus": 20,
                "date": "2026-03-18",
            },
        ],
        expected_latest_draw=3,
    )
    try:
        initial_count = app.backtest_page.strategy_list.count()
        app.backtest_page.strategy_editor.experimental_chk.setChecked(True)
        ids = []
        for index in range(app.backtest_page.strategy_list.count()):
            item = app.backtest_page.strategy_list.item(index)
            if item is not None:
                ids.append(str(item.data(window_module.Qt.ItemDataRole.UserRole)))

        assert app.backtest_page.strategy_list.count() > initial_count
        assert "skip_hit_weighted" in ids
    finally:
        app.close()


def test_pension720_page_gate_and_recommendation_flow(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    monkeypatch.setattr(
        pension720_page_module, "load_pension720_static_data", lambda: []
    )
    app, store, _fake_stats = _build_app(
        monkeypatch,
        tmp_path,
        [
            {
                "draw_no": 3,
                "numbers": [1, 2, 3, 4, 5, 6],
                "bonus": 7,
                "date": "2026-04-01",
            },
            {
                "draw_no": 2,
                "numbers": [7, 8, 9, 10, 11, 12],
                "bonus": 13,
                "date": "2026-03-25",
            },
            {
                "draw_no": 1,
                "numbers": [14, 15, 16, 17, 18, 19],
                "bonus": 20,
                "date": "2026-03-18",
            },
        ],
        expected_latest_draw=3,
    )
    try:
        assert not app.pension720_page.recommend_btn.isEnabled()
        assert not app.pension720_page.check_latest_btn.isEnabled()

        app.pension720_page.pension720_stats = [
            {
                "draw_no": 315,
                "date": "2026-05-14",
                "group": 2,
                "digits": [5, 3, 7, 5, 3, 0],
                "number": "537530",
                "bonus_digits": [3, 5, 8, 1, 2, 7],
                "bonus_number": "358127",
            },
            {
                "draw_no": 314,
                "date": "2026-05-07",
                "group": 2,
                "digits": [0, 6, 0, 7, 2, 7],
                "number": "060727",
                "bonus_digits": [2, 9, 3, 1, 6, 0],
                "bonus_number": "293160",
            },
            {
                "draw_no": 313,
                "date": "2026-04-30",
                "group": 5,
                "digits": [7, 2, 6, 4, 9, 3],
                "number": "726493",
                "bonus_digits": [8, 8, 2, 0, 3, 3],
                "bonus_number": "882033",
            },
        ]
        app.pension720_page.target_draw_spin.setValue(315)
        app.pension720_page.strategy_combo.setCurrentIndex(
            app.pension720_page.strategy_combo.findData("trailing_match")
        )
        app.pension720_page.seed_edit.setText("720")
        app.pension720_page.groups_edit.setText("2")
        app.pension720_page.fixed_digits_edit.setText("1=0")
        app.pension720_page.count_spin.setValue(2)
        app.pension720_page.refresh_view_state()

        rows = window_module.Pension720Engine(
            app.pension720_page.pension720_stats
        ).recommend({"setCount": 2, "request": app.pension720_page.build_request()})
        app.pension720_page._on_recommendations_ready(rows)

        assert app.pension720_page.recommendations_table.rowCount() == 2
        app.pension720_page.recommendations_table.selectRow(0)
        app.pension720_page.save_selected_recommendation()
        assert len(store.state["pension720Tickets"]) == 1
        assert store.state["pension720Tickets"][0]["number"].startswith("0")

        app.pension720_page.run_saved_ticket_check()
        assert app.pension720_page.check_table.rowCount() == 1
    finally:
        app.close()


def _sample_winning_data() -> list[dict[str, Any]]:
    return [
        {"draw_no": 3, "numbers": [1, 2, 3, 4, 5, 6], "bonus": 7, "date": "2026-04-01"},
        {
            "draw_no": 2,
            "numbers": [7, 8, 9, 10, 11, 12],
            "bonus": 13,
            "date": "2026-03-25",
        },
        {
            "draw_no": 1,
            "numbers": [14, 15, 16, 17, 18, 19],
            "bonus": 20,
            "date": "2026-03-18",
        },
    ]


def test_lotto_campaign_over_cap_blocked_before_task(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    app, store, _fake_stats = _build_app(
        monkeypatch, tmp_path, _sample_winning_data(), expected_latest_draw=3
    )
    warnings: list[tuple[Any, ...]] = []
    monkeypatch.setattr(
        number_generation_page_module.QMessageBox,
        "warning",
        lambda *args, **_kwargs: warnings.append(args),
    )
    monkeypatch.setattr(
        number_generation_page_module.QMessageBox,
        "information",
        lambda *args, **_kwargs: None,
    )
    try:
        app.generator_page.campaign_weeks_spin.setValue(24)
        app.generator_page.campaign_sets_spin.setValue(20)

        app.generator_page.run_campaign_generation()

        assert warnings
        assert "300" in str(warnings[0][2])
        assert app.generator_page._task is None
        assert store.state["ticketBook"] == []
        assert store.state["campaigns"] == []
    finally:
        app.close()


def test_lotto_campaign_ready_rejects_oversize_payload(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    app, store, _fake_stats = _build_app(
        monkeypatch, tmp_path, _sample_winning_data(), expected_latest_draw=3
    )
    warnings: list[tuple[Any, ...]] = []
    monkeypatch.setattr(
        number_generation_page_module.QMessageBox,
        "warning",
        lambda *args, **_kwargs: warnings.append(args),
    )
    monkeypatch.setattr(
        number_generation_page_module.QMessageBox,
        "information",
        lambda *args, **_kwargs: None,
    )
    try:
        app.generator_page._on_campaign_generated(
            {
                "tickets": [
                    {
                        "numbers": [1, 2, 3, 4, 5, 6],
                        "targetDrawNo": 4,
                        "source": "generator",
                        "quantity": 1,
                    },
                    {
                        "numbers": [7, 8, 9, 10, 11, 12],
                        "targetDrawNo": 4,
                        "source": "generator",
                        "quantity": 1,
                    },
                ],
                "startDrawNo": 4,
                "weeks": 24,
                "setsPerWeek": 20,
                "request": {
                    "strategyId": "random_baseline",
                    "params": {},
                    "filters": {},
                },
            }
        )

        assert warnings
        assert store.state["ticketBook"] == []
        assert store.state["campaigns"] == []
    finally:
        app.close()


def test_cancel_sync_flags_active_worker(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    from klotto.core.sync_service import LottoSyncWorker as _SyncWorker

    app, _store, _fake_stats = _build_app(
        monkeypatch, tmp_path, _sample_winning_data(), expected_latest_draw=3
    )
    worker = _SyncWorker(tmp_path / "cancel.db")
    app._active_sync_worker = worker
    try:
        app.cancel_sync()
        assert worker._is_cancelled is True
    finally:
        app.close()


def test_sync_cancel_button_wires_to_worker(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    from klotto.core.sync_service import LottoSyncWorker as _SyncWorker

    app, _store, _fake_stats = _build_app(
        monkeypatch, tmp_path, _sample_winning_data(), expected_latest_draw=3
    )
    worker = _SyncWorker(tmp_path / "cancel.db")
    app._active_sync_worker = worker
    try:
        assert not app.settings_page.cancel_btn.isEnabled()
        app.settings_page.set_sync_in_progress(True)
        assert app.settings_page.cancel_btn.isEnabled()
        app.settings_page.cancel_btn.click()
        assert worker._is_cancelled is True
        app.settings_page.set_sync_progress(1, 4)
        assert app.settings_page.sync_progress.value() == 1
        assert app.settings_page.sync_progress.maximum() == 4
        app.settings_page.set_sync_in_progress(False)
        assert not app.settings_page.cancel_btn.isEnabled()
    finally:
        app.close()


def test_close_cancels_running_sync_worker(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    import sqlite3 as _sqlite3
    import time as _time

    from klotto.core import sync_service as _sync_service
    from klotto.core.sync_service import LottoSyncWorker as _SyncWorker

    app, _store, _fake_stats = _build_app(
        monkeypatch, tmp_path, _sample_winning_data(), expected_latest_draw=3
    )
    db_path = tmp_path / "close_sync.db"
    with _sqlite3.connect(db_path) as conn:
        conn.execute("CREATE TABLE draws (draw_no INTEGER PRIMARY KEY)")
        conn.executemany("INSERT INTO draws (draw_no) VALUES (?)", [(1,), (2,)])
        conn.commit()
    monkeypatch.setattr(_sync_service, "estimate_latest_draw", lambda: 5)

    def _slow_fetch(draw_no: int):
        _time.sleep(0.5)
        return {
            "draw_no": draw_no,
            "numbers": [1, 2, 3, 4, 5, 6],
            "bonus": 7,
            "date": "2026-04-01",
            "first_prize": 0,
            "first_winners": 0,
            "total_sales": 0,
        }

    worker = _SyncWorker(
        db_path, recent_window=1, mode="standard", historical_batch_size=10
    )
    monkeypatch.setattr(worker, "_fetch_draw", _slow_fetch)
    worker.start()
    app._active_sync_worker = worker
    try:
        assert worker.isRunning()
        app.close()
        assert worker._is_cancelled is True
        assert not worker.isRunning()
    finally:
        if worker.isRunning():
            worker.cancel()
            worker.wait(10000)


def test_join_or_terminate_falls_back_to_terminate(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch
):
    from PySide6.QtCore import QThread

    class _StubThread(QThread):
        def __init__(self) -> None:
            super().__init__()
            self.cancelled = False
            self.terminated = False

        def cancel(self) -> None:
            self.cancelled = True

        def terminate(self) -> None:  # type: ignore[override]
            self.terminated = True

    waits = iter([False, True])
    monkeypatch.setattr(
        window_module.LottoApp,
        "_wait_for_thread",
        staticmethod(lambda thread, timeout_s: next(waits)),
    )
    thread = _StubThread()
    try:
        assert (
            window_module.LottoApp._join_or_terminate(thread, 15.0, "Test thread")
            is True
        )
        assert thread.cancelled is True
        assert thread.terminated is True
    finally:
        thread.deleteLater()


def test_start_sync_reports_busy_instead_of_silence(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    app, _store, _fake_stats = _build_app(
        monkeypatch, tmp_path, _sample_winning_data(), expected_latest_draw=3
    )
    try:
        app._sync_applying = True
        app.start_sync("standard")
        assert "반영하는 중" in app.statusBar().currentMessage()
    finally:
        app._sync_applying = False
        app.close()


def test_finalize_mentions_remaining_draws(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    app, _store, _fake_stats = _build_app(
        monkeypatch, tmp_path, _sample_winning_data(), expected_latest_draw=3
    )
    try:
        app._sync_start_latest_draw = 1
        app._on_sync_finished(
            {
                "mode": "standard",
                "dbApplied": True,
                "fetched_records": [],
                "failed_draws": [],
                "appliedCounts": {
                    "inserted": 2,
                    "updated": 0,
                    "unchanged": 0,
                    "invalid": 0,
                },
                "insertedDraws": [1, 2],
                "remainingDraws": 231,
                "cancelled": False,
            }
        )
        assert "남은 231개" in app.settings_page.log.toPlainText()
    finally:
        app.close()


def test_save_failure_surfaces_status_message(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    app, store, _fake_stats = _build_app(
        monkeypatch, tmp_path, _sample_winning_data(), expected_latest_draw=3
    )
    try:
        monkeypatch.setattr(store, "save", lambda: False)
        store.last_save_error = "injected failure"
        assert app.save_store_or_notify("테스트 저장") is False
        assert "테스트 저장하지 못했어요" in app.statusBar().currentMessage()
    finally:
        # 종료 시 저장 실패 경고 모달이 뜨지 않도록 복원 후 닫는다.
        monkeypatch.setattr(store, "save", lambda: True)
        store.last_save_error = None
        app.close()


def test_generated_shortfall_status_mentions_request(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    app, _store, _fake_stats = _build_app(
        monkeypatch, tmp_path, _sample_winning_data(), expected_latest_draw=3
    )
    try:
        app.generator_page._last_requested_count = 5
        app.generator_page._on_generated(
            [
                {
                    "numbers": [1, 2, 3, 4, 5, 6],
                    "score": 1.0,
                    "sum": 21,
                    "explanation": {},
                    "request": {},
                },
                {
                    "numbers": [7, 8, 9, 10, 11, 12],
                    "score": 0.5,
                    "sum": 57,
                    "explanation": {},
                    "request": {},
                },
            ]
        )

        status_bar = app.statusBar()
        assert status_bar is not None
        assert "2" in status_bar.currentMessage()
        assert "5" in status_bar.currentMessage()
    finally:
        app.close()


def test_pension720_saved_table_shows_settled_status(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    app, store, _fake_stats = _build_app(
        monkeypatch, tmp_path, _sample_winning_data(), expected_latest_draw=3
    )
    try:
        app.pension720_page.pension720_stats = [
            {
                "draw_no": 3,
                "date": "2026-05-14",
                "group": 2,
                "digits": [5, 3, 7, 5, 3, 0],
                "number": "537530",
                "bonus_digits": [3, 5, 8, 1, 2, 7],
                "bonus_number": "358127",
            }
        ]
        store.add_pension720_ticket(
            {
                "group": 2,
                "number": "537530",
                "source": "recommendation",
                "targetDrawNo": 3,
            }
        )
        store.add_pension720_ticket(
            {
                "group": 2,
                "number": "000001",
                "source": "recommendation",
                "targetDrawNo": 99,
            }
        )

        settled = app.pension720_page._settle_saved_pension_tickets()
        app.pension720_page.render_saved_tables()

        assert settled == 1
        assert app.pension720_page.saved_table.columnCount() == 7
        statuses = []
        for row in range(app.pension720_page.saved_table.rowCount()):
            cell = app.pension720_page.saved_table.item(row, 6)
            statuses.append(cell.text() if cell is not None else "")
        assert any("1등" in status for status in statuses)
        assert "대기" in statuses
    finally:
        app.close()


def test_import_backup_writes_preimport_snapshot(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    import json as _json

    app, store, _fake_stats = _build_app(
        monkeypatch, tmp_path, _sample_winning_data(), expected_latest_draw=3
    )
    backup = tmp_path / "backup.json"
    backup.write_text(
        _json.dumps(
            {
                "state": {
                    "history": [
                        {"numbers": [1, 2, 3, 4, 5, 6], "date": "2026-04-01T10:00:00"}
                    ]
                }
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        data_page_module.QFileDialog,
        "getOpenFileName",
        lambda *args, **_kwargs: (str(backup), ""),
    )
    monkeypatch.setattr(
        data_page_module.QInputDialog,
        "getItem",
        lambda *args, **_kwargs: ("merge 방식으로 불러오기(권장)", True),
    )
    shown: list[tuple] = []
    monkeypatch.setattr(
        data_page_module.QMessageBox,
        "information",
        lambda *args, **_kwargs: shown.append(args),
    )
    try:
        app.data_page.import_backup()

        snapshots = list((tmp_path / "state").glob("app_state.preimport-*.json"))
        assert len(snapshots) == 1
        assert len(store.state["history"]) == 1
        assert shown and "즐겨찾기" in shown[-1][2] and "구매 목록" in shown[-1][2]
    finally:
        app.close()


def test_close_removes_theme_listener(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    from klotto.ui.theme import ThemeManager

    app, _store, _fake_stats = _build_app(
        monkeypatch, tmp_path, _sample_winning_data(), expected_latest_draw=3
    )
    assert app.apply_theme in ThemeManager._listeners
    app.close()
    assert app.apply_theme not in ThemeManager._listeners


def test_apply_theme_skips_save_when_unchanged(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    app, store, _fake_stats = _build_app(
        monkeypatch, tmp_path, _sample_winning_data(), expected_latest_draw=3
    )
    saves: list[int] = []
    original_save = store.save

    def _counting_save() -> bool:
        saves.append(1)
        return original_save()

    monkeypatch.setattr(store, "save", _counting_save)
    try:
        app.apply_theme()
        assert saves == []
    finally:
        app.close()


def test_pension720_campaign_ready_rejects_oversize_payload(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    app, store, _fake_stats = _build_app(
        monkeypatch, tmp_path, _sample_winning_data(), expected_latest_draw=3
    )
    warnings: list[tuple[Any, ...]] = []
    monkeypatch.setattr(
        pension720_page_module.QMessageBox,
        "warning",
        lambda *args, **_kwargs: warnings.append(args),
    )
    try:
        app.pension720_page._on_campaign_ready(
            {
                "campaignId": "p720_campaign_test",
                "tickets": [
                    {
                        "group": 2,
                        "number": "060727",
                        "score": 1.0,
                        "source": "campaign",
                        "targetDrawNo": 316,
                        "campaignId": "p720_campaign_test",
                    },
                ],
                "request": {"strategyId": "mixed_balance", "params": {}, "filters": {}},
                "startDrawNo": 316,
                "weeks": 24,
                "setsPerDraw": 20,
            }
        )

        assert warnings
        assert store.state["pension720Tickets"] == []
        assert store.state["pension720Campaigns"] == []
    finally:
        app.close()


def test_report_save_state_surfaces_failure(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    app, store, _fake_stats = _build_app(
        monkeypatch, tmp_path, _sample_winning_data(), expected_latest_draw=3
    )
    shown: list[tuple] = []
    monkeypatch.setattr(app, "show_status", lambda *args, **_kwargs: shown.append(args))
    try:
        store.last_save_error = "disk is full (simulated)"
        app.report_save_state()
        assert shown and "disk is full (simulated)" in shown[-1][0]

        store.last_save_error = None
        shown.clear()
        app.report_save_state()
        assert shown == []
    finally:
        app.close()


def test_sync_finish_applies_large_batch_in_chunks(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    import time as _time

    app, _store, fake_stats = _build_app(
        monkeypatch, tmp_path, _sample_winning_data(), expected_latest_draw=3
    )
    before = len(fake_stats.winning_data)
    records = [
        {
            "draw_no": 100 + index,
            "numbers": [1, 2, 3, 4, 5, 6],
            "bonus": 7,
            "date": "2026-05-01",
            "first_prize": 0,
            "first_winners": 0,
            "total_sales": 0,
        }
        for index in range(250)
    ]
    try:
        app._on_sync_finished(
            {
                "fetched_records": records,
                "failed_draws": [],
                "cancelled": False,
                "mode": "standard",
            }
        )
        assert app._sync_applying is True
        deadline = _time.monotonic() + 30.0
        while app._sync_applying and _time.monotonic() < deadline:
            qapp.processEvents()
            _time.sleep(0.01)
        assert app._sync_applying is False
        assert len(fake_stats.winning_data) == before + 250
        assert app.store.state["syncMeta"]["lastSuccessDrawNo"] == 349
    finally:
        app.close()


def test_restore_preimport_snapshot_roundtrip(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    import json as _json

    from PySide6.QtWidgets import QMessageBox as _QMessageBox

    app, store, _fake_stats = _build_app(
        monkeypatch, tmp_path, _sample_winning_data(), expected_latest_draw=3
    )
    store.add_history_entry([1, 2, 3, 4, 5, 6], created_at="2026-04-01T10:00:00")
    backup = tmp_path / "backup.json"
    backup.write_text(
        _json.dumps(
            {
                "state": {
                    "history": [
                        {
                            "numbers": [7, 8, 9, 10, 11, 12],
                            "date": "2026-04-02T10:00:00",
                        }
                    ]
                }
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        data_page_module.QFileDialog,
        "getOpenFileName",
        lambda *args, **_kwargs: (str(backup), ""),
    )
    monkeypatch.setattr(
        data_page_module.QInputDialog,
        "getItem",
        lambda *args, **_kwargs: ("merge 방식으로 불러오기(권장)", True),
    )
    monkeypatch.setattr(
        data_page_module.QMessageBox, "information", lambda *args, **_kwargs: None
    )
    try:
        app.data_page.import_backup()
        assert len(store.state["history"]) == 2
        snapshots = app.data_page.list_preimport_snapshots()
        assert len(snapshots) == 1

        store.clear_history()
        assert store.state["history"] == []
        monkeypatch.setattr(
            data_page_module.QInputDialog,
            "getItem",
            lambda *args, **_kwargs: (snapshots[0].name, True),
        )
        monkeypatch.setattr(
            data_page_module.QMessageBox,
            "question",
            lambda *args, **_kwargs: _QMessageBox.StandardButton.Yes,
        )
        app.data_page.restore_preimport_snapshot()
        assert [entry["numbers"] for entry in store.state["history"]] == [
            [1, 2, 3, 4, 5, 6]
        ]
    finally:
        app.close()


def test_sync_finished_with_db_applied_reloads_and_finalizes(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    app, store, fake_stats = _build_app(
        monkeypatch, tmp_path, _sample_winning_data(), expected_latest_draw=3
    )
    try:
        assert fake_stats.reloaded is False
        app._on_sync_finished(
            {
                "fetched_records": [
                    {
                        "draw_no": 100,
                        "numbers": [1, 2, 3, 4, 5, 6],
                        "bonus": 7,
                        "date": "2026-05-01",
                        "first_prize": 0,
                        "first_winners": 0,
                        "total_sales": 0,
                    }
                ],
                "failed_draws": [],
                "cancelled": False,
                "mode": "standard",
                "dbApplied": True,
                "appliedCounts": {
                    "inserted": 1,
                    "updated": 0,
                    "unchanged": 0,
                    "invalid": 0,
                },
                "insertedDraws": [100],
            }
        )
        assert fake_stats.reloaded is True
        assert app._sync_applying is False
        assert store.state["syncMeta"]["lastSuccessAt"] != ""
    finally:
        app.close()


def test_wait_for_thread_joins_finishing_task(qapp: QApplication):
    import time as _time

    from klotto.ui.main_window import window as _window_module
    from klotto.ui.main_window.task_thread import TaskThread

    task = TaskThread(lambda: _time.sleep(0.3))
    task.start()
    try:
        assert _window_module.LottoApp._wait_for_thread(task, 5.0) is True
        assert not task.isRunning()
    finally:
        if task.isRunning():
            task.wait(5000)


def test_wait_for_thread_times_out_on_stuck_task(qapp: QApplication):
    import time as _time

    from klotto.ui.main_window import window as _window_module
    from klotto.ui.main_window.task_thread import TaskThread

    task = TaskThread(lambda: _time.sleep(2.0))
    task.start()
    try:
        assert _window_module.LottoApp._wait_for_thread(task, 0.2) is False
    finally:
        task.wait(5000)
        assert not task.isRunning()


def test_sync_conflict_marks_unverified_and_warns(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    app, store, _fake_stats = _build_app(
        monkeypatch,
        tmp_path,
        [
            {
                "draw_no": 4,
                "numbers": [1, 2, 3, 4, 5, 6],
                "bonus": 7,
                "date": "2026-04-08",
            },
        ],
        expected_latest_draw=4,
    )
    try:
        store.mark_draws_unverified([2])
        app._on_sync_finished(
            {
                "mode": "standard",
                "fetched_records": [
                    {
                        "draw_no": 4,
                        "numbers": [11, 12, 13, 14, 15, 16],
                        "bonus": 7,
                        "date": "2026-04-08",
                        "first_prize": 1000000000,
                        "first_winners": 10,
                        "total_sales": 5000000000,
                    }
                ],
                "failed_draws": [],
                "conflictingDraws": [4],
                "fetchSource": "official",
                "recentMissingCount": 0,
                "historicalMissingCount": 0,
                "cancelled": False,
            }
        )

        assert store.state["syncMeta"]["lastWarningAt"] != ""
        assert "4" in store.state["syncMeta"]["lastWarningMessage"]
        assert store.get_unverified_draw_nos() == [2, 4]
        log_text = app.settings_page.log.toPlainText()
        assert "확인 필요" in log_text
        assert "검증 대기" in app.settings_page.sync_label.text()
    finally:
        app.close()


def test_sync_success_verifies_previously_unverified(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    app, store, _fake_stats = _build_app(
        monkeypatch,
        tmp_path,
        [
            {
                "draw_no": 4,
                "numbers": [1, 2, 3, 4, 5, 6],
                "bonus": 7,
                "date": "2026-04-08",
            },
        ],
        expected_latest_draw=4,
    )
    try:
        store.mark_draws_unverified([4])
        app._on_sync_finished(
            {
                "mode": "standard",
                "fetched_records": [
                    {
                        "draw_no": 4,
                        "numbers": [1, 2, 3, 4, 5, 6],
                        "bonus": 7,
                        "date": "2026-04-08",
                        "first_prize": 1000000000,
                        "first_winners": 10,
                        "total_sales": 5000000000,
                    }
                ],
                "failed_draws": [],
                "conflictingDraws": [],
                "fetchSource": "official",
                "recentMissingCount": 0,
                "historicalMissingCount": 0,
                "cancelled": False,
            }
        )

        assert store.state["syncMeta"]["lastSuccessAt"] != ""
        assert store.get_unverified_draw_nos() == []
    finally:
        app.close()
