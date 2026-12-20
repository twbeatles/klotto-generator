from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any, cast

from PySide6.QtCore import QThread, Signal

from klotto.config import APP_CONFIG
from klotto.core.draws import (
    estimate_latest_draw,
    extract_single_draw_from_payload,
    get_max_allowed_draw_no,
    parse_sync_payload,
    split_missing_draws,
)
from klotto.core.stats import (
    SYNC_DB_BATCH_SIZE,
    ensure_draws_schema,
    upsert_draw_record,
)
from klotto.data.store.verification import (
    detect_draw_conflicts,
    resolve_fetch_source,
)
from klotto.logging import logger
from klotto.net.endpoints import MAX_PROXY_RANGE
from klotto.net.http import (
    fetch_lotto_api_text,
    fetch_proxy_range_payload,
    is_worker_proxy_url,
)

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
            max_new = max(
                1, int(APP_CONFIG.get("MAX_SYNC_NEW_DRAWS_PER_RUN", 60))
            )
            # 시계 오류 등으로 신규 구간이 비정상적으로 커져도 1회 실행이
            # 발산하지 않도록 오래된 회차부터 상한까지만 가져간다.
            new_targets = new_targets[:max_new]
            historical_batch = missing["historical"][: self.historical_batch_size]
            ordered_targets: list[int] = []
            seen: set[int] = set()
            for draw_no in [*new_targets, *missing["recent"], *historical_batch]:
                if draw_no > 0 and draw_no not in seen:
                    seen.add(draw_no)
                    ordered_targets.append(draw_no)
            targets = ordered_targets

        remaining = max(0, len(missing["all"]) - len(set(targets)))
        return {
            "targets": targets,
            "latest_existing": latest_existing,
            "recent_missing": list(missing["recent"]),
            "historical_missing": list(missing["historical"]),
            "remainingDraws": remaining,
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
                parsed = parse_sync_payload(raw_data)
                normalized = extract_single_draw_from_payload(parsed)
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

    @staticmethod
    def _normalize_range_row(item: Any) -> dict[str, Any] | None:
        """Worker range 행(정규 키)을 데스크톱 레코드로 매핑."""
        if not isinstance(item, dict):
            return None
        try:
            draw_no = int(item.get("draw_no", 0))
        except (TypeError, ValueError):
            return None
        numbers = item.get("numbers")
        try:
            bonus = int(item.get("bonus", 0))
        except (TypeError, ValueError):
            return None
        if (
            draw_no <= 0
            or not isinstance(numbers, list)
            or len(numbers) != 6
            or len({int(n) for n in numbers}) != 6
            or any(int(n) < 1 or int(n) > 45 for n in numbers)
            or bonus < 1
            or bonus > 45
            or bonus in [int(n) for n in numbers]
        ):
            return None
        date_value = item.get("date") if isinstance(item.get("date"), str) else ""
        return {
            "draw_no": draw_no,
            "date": date_value,
            "numbers": [int(n) for n in numbers],
            "bonus": bonus,
            "first_prize": int(item.get("prize_amount", 0) or 0),
            "first_winners": int(item.get("winners_count", 0) or 0),
            "total_sales": int(item.get("total_sales", 0) or 0),
        }

    def _fetch_range_chunk(
        self, from_no: int, to_no: int
    ) -> tuple[list[dict[str, Any]], list[int]]:
        """Worker range 한 창 조회. (성공 행, 실패 회차) 반환."""
        payload = fetch_proxy_range_payload(
            from_no, to_no, proxy_url=self.proxy_url
        )
        if not payload:
            return [], list(range(from_no, to_no + 1))
        rows = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(rows, list):
            legacy = payload.get("data", {}).get("list", []) if isinstance(payload, dict) else []
            converted = [
                extract_single_draw_from_payload({"data": {"list": [row]}})
                for row in (legacy if isinstance(legacy, list) else [])
            ]
            ok = [row for row in converted if row]
            missing = payload.get("missing", []) if isinstance(payload, dict) else []
            missing_nos = [int(n) for n in missing if int(n or 0) > 0]
            fetched_nos = {int(r["draw_no"]) for r in ok}
            failed = [n for n in range(from_no, to_no + 1) if n not in fetched_nos]
            return ok, sorted(set(failed) | set(missing_nos))
        ok_rows = []
        for row in rows:
            normalized = self._normalize_range_row(row)
            if normalized:
                ok_rows.append(normalized)
        fetched_nos = {int(r["draw_no"]) for r in ok_rows}
        missing = payload.get("missing", []) if isinstance(payload, dict) else []
        missing_nos = {
            int(n) for n in (missing if isinstance(missing, list) else []) if int(n or 0) > 0
        }
        failed = {n for n in range(from_no, to_no + 1) if n not in fetched_nos}
        return ok_rows, sorted(failed | missing_nos)

    def _load_existing_records(
        self, draw_nos: set[int]
    ) -> list[dict[str, Any]]:
        """충돌 비교용 기존 DB 행을 정규 레코드로 읽는다."""
        if not draw_nos:
            return []
        try:
            with sqlite3.connect(self.db_path, timeout=DB_LOCK_TIMEOUT_S) as conn:
                placeholders = ",".join("?" for _ in draw_nos)
                cursor = conn.cursor()
                cursor.execute(
                    f"SELECT draw_no, date, num1, num2, num3, num4, num5, num6,"
                    f" bonus FROM draws WHERE draw_no IN ({placeholders})",
                    tuple(sorted(draw_nos)),
                )
                rows = cursor.fetchall()
        except Exception as exc:
            logger.error("Failed to read existing draws for conflict check: %s", exc)
            return []
        records: list[dict[str, Any]] = []
        for row in rows:
            try:
                records.append(
                    {
                        "draw_no": int(row[0]),
                        "date": str(row[1] or ""),
                        "numbers": [int(row[index]) for index in range(2, 8)],
                        "bonus": int(row[8]),
                    }
                )
            except (TypeError, ValueError, IndexError):
                continue
        return records

    def _detect_conflicts(
        self, fetched_records: list[dict[str, Any]]
    ) -> list[int]:
        draw_nos = {
            int(record.get("draw_no", 0) or 0) for record in fetched_records
        } - {0}
        if not draw_nos:
            return []
        existing = self._load_existing_records(draw_nos)
        return detect_draw_conflicts(existing, fetched_records)

    def _build_summary(
        self,
        *,
        targets: list[int],
        fetched_records: list[dict[str, Any]],
        failed_draws: list[int],
        cancelled: bool,
        recent_missing_count: int,
        historical_missing_count: int,
        conflicting_draws: list[int] | None = None,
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
            "conflictingDraws": list(conflicting_draws or []),
            "fetchSource": resolve_fetch_source(self.proxy_url),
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
            up_to_date = self._build_summary(
                targets=[],
                fetched_records=[],
                failed_draws=[],
                cancelled=False,
                recent_missing_count=recent_missing_count,
                historical_missing_count=historical_missing_count,
            )
            up_to_date["remainingDraws"] = int(plan.get("remainingDraws", 0))
            self.finished.emit(up_to_date)
            return

        max_allowed = get_max_allowed_draw_no()
        future_targets = [draw_no for draw_no in targets if draw_no > max_allowed]
        if future_targets:
            logger.warning(
                "Skipping unreleased future draws %s (max allowed: %s)",
                future_targets,
                max_allowed,
            )
            targets = [draw_no for draw_no in targets if draw_no <= max_allowed]

        fetched_records: list[dict[str, Any]] = []
        failed_draws: list[int] = list(future_targets)
        cancelled = False

        remaining = list(targets)
        if remaining and is_worker_proxy_url(self.proxy_url):
            # Worker range 벌크 조회 fast-path (웹앱 /proxy/range 규칙).
            span_from, span_to = min(remaining), max(remaining)
            if span_to - span_from <= MAX_PROXY_RANGE * 4:
                cursor = span_from
                bulk_ok: dict[int, dict[str, Any]] = {}
                bulk_failed: set[int] = set()
                bulk_used = False
                while cursor <= span_to:
                    window_to = min(cursor + MAX_PROXY_RANGE - 1, span_to)
                    rows, failed = self._fetch_range_chunk(cursor, window_to)
                    bulk_used = True
                    for row in rows:
                        bulk_ok[int(row["draw_no"])] = row
                    bulk_failed.update(failed)
                    if self._is_cancelled:
                        cancelled = True
                        break
                    cursor = window_to + 1
                if bulk_used and bulk_ok:
                    for draw_no in remaining:
                        if self._is_cancelled:
                            cancelled = True
                            break
                        if draw_no in bulk_ok:
                            fetched_records.append(bulk_ok[draw_no])
                            logger.info(
                                "Fetched draw #%s for sync (%s, range)",
                                draw_no,
                                self.mode,
                            )
                        elif draw_no in bulk_failed:
                            record = self._fetch_draw(draw_no)
                            if record:
                                fetched_records.append(record)
                            else:
                                failed_draws.append(draw_no)
                        self.progress.emit(
                            len(fetched_records) + len(failed_draws),
                            len(targets) + len(future_targets),
                        )
                    remaining = []

        for draw_no in remaining:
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

        conflicting_draws = self._detect_conflicts(fetched_records)
        if conflicting_draws:
            logger.warning(
                "Draw conflicts detected (existing DB differs): %s",
                conflicting_draws,
            )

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
            conflicting_draws=conflicting_draws,
        )
        summary["remainingDraws"] = int(plan.get("remainingDraws", 0))
        if summary["remainingDraws"] > 0:
            logger.info(
                "Sync run capped: %s draws deferred to the next run",
                summary["remainingDraws"],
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
            "Background sync finished: status=%s inserted=%s updated=%s unchanged=%s invalid=%s failed=%s conflicts=%s source=%s cancelled=%s",
            summary.get("status"),
            inserted_count,
            updated_count,
            unchanged_count,
            invalid_count,
            len(failed_draws),
            summary.get("conflictingDraws", []),
            summary.get("fetchSource", ""),
            cancelled,
        )

    worker.finished.connect(on_finished)
    worker.start()
    return worker
