from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, cast

from PySide6.QtCore import QThread, Signal

from klotto.config import APP_CONFIG
from klotto.core.draws import (
    convert_new_api_response,
    estimate_latest_draw,
    normalize_legacy_draw_payload,
    split_missing_draws,
)
from klotto.core.stats import (
    SYNC_DB_BATCH_SIZE,
    ensure_draws_schema,
    upsert_draw_record,
)
from klotto.logging import logger
from klotto.net.http import fetch_lotto_api_text

DB_LOCK_TIMEOUT_S = 30.0


class LottoSyncWorker(QThread):
    finished = Signal(object)
    error = Signal(str)
    progress = Signal(int, int)

    def __init__(
        self,
        db_path: Path,
        *,
        recent_window: int = 20,
        proxy_url: str = "",
        mode: str = "standard",
        historical_batch_size: int = 10,
    ):
        super().__init__()
        self.db_path = db_path
        self.recent_window = max(0, int(recent_window))
        self.proxy_url = str(proxy_url or "")
        self.mode = "full_repair" if str(mode) == "full_repair" else "standard"
        self.historical_batch_size = max(0, int(historical_batch_size))
        self._is_cancelled = False

    def cancel(self):
        self._is_cancelled = True

    def _get_existing_draws(self) -> set[int]:
        try:
            with sqlite3.connect(self.db_path, timeout=DB_LOCK_TIMEOUT_S) as conn:
                cursor = conn.cursor()
                cursor.execute("SELECT draw_no FROM draws")
                rows = cursor.fetchall()
            return {int(row[0]) for row in rows if row and row[0]}
        except sqlite3.OperationalError:
            return set()
        except Exception as exc:
            logger.error("Failed to read existing draws: %s", exc)
            return set()

    def _get_sync_targets(self, current_draw: int) -> dict[str, Any]:
        existing = self._get_existing_draws()
        latest_existing = max(existing) if existing else 0
        allowed_missing = set(APP_CONFIG["ALLOWED_MISSING_DRAWS"])
        missing = split_missing_draws(
            existing,
            current_draw,
            current_draw=current_draw,
            recent_window=self.recent_window,
            allowed_missing=allowed_missing,
        )

        if self.mode == "full_repair":
            targets = list(missing["all"])
        else:
            new_targets = [
                draw_no
                for draw_no in range(latest_existing + 1, current_draw + 1)
                if draw_no not in allowed_missing
            ]
            historical_batch = missing["historical"][: self.historical_batch_size]
            ordered_targets: list[int] = []
            seen: set[int] = set()
            for draw_no in [*new_targets, *missing["recent"], *historical_batch]:
                if draw_no > 0 and draw_no not in seen:
                    seen.add(draw_no)
                    ordered_targets.append(draw_no)
            targets = ordered_targets

        return {
            "targets": targets,
            "latest_existing": latest_existing,
            "recent_missing": list(missing["recent"]),
            "historical_missing": list(missing["historical"]),
        }

    def _draws_table_readable(self) -> bool:
        try:
            with sqlite3.connect(self.db_path, timeout=DB_LOCK_TIMEOUT_S) as conn:
                conn.execute("SELECT draw_no FROM draws LIMIT 1")
            return True
        except Exception as exc:
            logger.error("Draws table is not readable in %s: %s", self.db_path, exc)
            return False

    def _apply_records_to_db(
        self, records: list[dict[str, Any]]
    ) -> tuple[list[int], list[int]]:
        """가져온 레코드를 워커 스레드에서 DB에 배치 반영한다.

        GUI 스레드에서 건당 upsert하던 기존 방식의 프리즈를 없애기 위함이다.
        100건 단위로 커밋하므로 중단·충돌 시에도 앞부분은 보존된다.
        """
        applied: list[int] = []
        failed: list[int] = []
        if not records:
            return applied, failed
        try:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            with sqlite3.connect(self.db_path, timeout=DB_LOCK_TIMEOUT_S) as conn:
                ensure_draws_schema(conn)
                for index, record in enumerate(records):
                    if self._is_cancelled:
                        failed.extend(
                            int(item.get("draw_no", 0))
                            for item in records[index:]
                            if int(item.get("draw_no", 0) or 0) > 0
                        )
                        break
                    try:
                        upsert_draw_record(conn, record)
                        applied.append(int(record["draw_no"]))
                    except Exception as exc:
                        logger.error(
                            "Failed to apply draw %s to DB: %s",
                            record.get("draw_no"),
                            exc,
                        )
                        failed.append(int(record.get("draw_no", 0) or 0))
                    if len(applied) % SYNC_DB_BATCH_SIZE == 0:
                        conn.commit()
                conn.commit()
        except Exception as exc:
            logger.error("Failed to open sync DB %s: %s", self.db_path, exc)
            applied_ids = set(applied)
            failed.extend(
                int(record.get("draw_no", 0) or 0)
                for record in records
                if int(record.get("draw_no", 0) or 0) > 0
                and int(record.get("draw_no", 0) or 0) not in applied_ids
            )
        return applied, failed

    def _fetch_draw(self, draw_no: int) -> dict[str, Any] | None:
        attempts = 0
        while True:
            attempts += 1
            try:
                raw_data = fetch_lotto_api_text(draw_no, proxy_url=self.proxy_url)
                payload = json.loads(raw_data)
                legacy_payload = convert_new_api_response(payload)
                normalized = normalize_legacy_draw_payload(legacy_payload or {})
                if normalized:
                    return normalized
                return None
            except Exception as exc:
                logger.error(
                    "Fetch error for draw %s (attempt %s): %s", draw_no, attempts, exc
                )
                if attempts >= 2 or self._is_cancelled:
                    return None
                self.msleep(500)

    def _build_summary(
        self,
        *,
        targets: list[int],
        fetched_records: list[dict[str, Any]],
        failed_draws: list[int],
        cancelled: bool,
        recent_missing_count: int,
        historical_missing_count: int,
    ) -> dict[str, Any]:
        if cancelled:
            status = "cancelled"
        elif failed_draws and not fetched_records:
            status = "failure"
        elif failed_draws:
            status = "warning"
        else:
            status = "success"
        return {
            "status": status,
            "mode": self.mode,
            "target_count": len(targets),
            "attemptedDraws": list(targets),
            "fetched_records": list(fetched_records),
            "failed_draws": list(failed_draws),
            "recentMissingCount": int(recent_missing_count),
            "historicalMissingCount": int(historical_missing_count),
            "settledTickets": 0,
            "cancelled": cancelled,
        }

    def run(self):
        if not self.db_path:
            self.error.emit("DB 경로가 설정되지 않았습니다.")
            return

        self.db_path.parent.mkdir(parents=True, exist_ok=True)

        if self.db_path.exists() and not self._draws_table_readable():
            self.error.emit(
                "당첨번호 데이터베이스를 읽을 수 없습니다. 데이터 파일을 확인한 뒤 다시 시도해 주세요."
            )
            return

        current_draw = estimate_latest_draw()
        plan = self._get_sync_targets(current_draw)
        targets = list(plan["targets"])
        recent_missing_count = len(plan["recent_missing"])
        historical_missing_count = len(plan["historical_missing"])

        if not targets:
            logger.info(
                "DB is up to date (latest: %s, mode=%s)", current_draw, self.mode
            )
            self.finished.emit(
                self._build_summary(
                    targets=[],
                    fetched_records=[],
                    failed_draws=[],
                    cancelled=False,
                    recent_missing_count=recent_missing_count,
                    historical_missing_count=historical_missing_count,
                )
            )
            return

        fetched_records: list[dict[str, Any]] = []
        failed_draws: list[int] = []
        cancelled = False

        for draw_no in targets:
            if self._is_cancelled:
                cancelled = True
                break

            record = self._fetch_draw(draw_no)
            if record:
                fetched_records.append(record)
                logger.info("Fetched draw #%s for sync (%s)", draw_no, self.mode)
            else:
                failed_draws.append(draw_no)

            self.progress.emit(len(fetched_records) + len(failed_draws), len(targets))
            self.msleep(200)

        applied_draws, apply_failed = self._apply_records_to_db(fetched_records)
        for draw_no in apply_failed:
            if draw_no not in failed_draws:
                failed_draws.append(draw_no)

        summary = self._build_summary(
            targets=targets,
            fetched_records=fetched_records,
            failed_draws=failed_draws,
            cancelled=cancelled,
            recent_missing_count=recent_missing_count,
            historical_missing_count=historical_missing_count,
        )
        summary["dbApplied"] = True
        summary["appliedCounts"] = {
            "inserted": len(applied_draws),
            "updated": 0,
            "unchanged": 0,
            "invalid": 0,
        }
        summary["insertedDraws"] = list(applied_draws)
        self.finished.emit(summary)


def start_background_sync(stats_manager=None) -> LottoSyncWorker | None:
    db_path = cast(Path, APP_CONFIG.get("LOTTO_HISTORY_DB"))
    if not db_path:
        return None

    worker = LottoSyncWorker(
        db_path,
        recent_window=int(APP_CONFIG["SYNC_RECENT_WINDOW"]),
        proxy_url="",
        mode="standard",
        historical_batch_size=int(APP_CONFIG["HISTORICAL_SYNC_BATCH_SIZE"]),
    )

    def on_finished(summary: dict[str, Any]):
        fetched_records = summary.get("fetched_records", [])
        failed_draws = summary.get("failed_draws", [])
        cancelled = bool(summary.get("cancelled", False))

        inserted_count = 0
        updated_count = 0
        unchanged_count = 0
        invalid_count = 0

        if stats_manager:
            for record in fetched_records:
                status = stats_manager.upsert_winning_data(
                    record["draw_no"],
                    record["numbers"],
                    record["bonus"],
                    draw_date=record.get("date"),
                    first_prize=record.get("first_prize"),
                    first_winners=record.get("first_winners"),
                    total_sales=record.get("total_sales"),
                )
                if status == "inserted":
                    inserted_count += 1
                elif status == "updated":
                    updated_count += 1
                elif status == "unchanged":
                    unchanged_count += 1
                else:
                    invalid_count += 1
        else:
            inserted_count = len(fetched_records)

        logger.info(
            "Background sync finished: status=%s inserted=%s updated=%s unchanged=%s invalid=%s failed=%s cancelled=%s",
            summary.get("status"),
            inserted_count,
            updated_count,
            unchanged_count,
            invalid_count,
            len(failed_draws),
            cancelled,
        )

    worker.finished.connect(on_finished)
    worker.start()
    return worker
