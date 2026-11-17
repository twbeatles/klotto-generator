import csv
import json
import os
from typing import Any

from klotto.core.lotto_rules import normalize_numbers, normalize_positive_int
from klotto.data.pension720 import protect_spreadsheet_formula
from klotto.logging import logger

MAX_JSON_IMPORT_BYTES = 32 * 1024 * 1024


def _json_import_too_large(filepath: str) -> bool:
    try:
        return os.path.getsize(filepath) > MAX_JSON_IMPORT_BYTES
    except OSError:
        return False


# ============================================================
# 데이터 내보내기/가져오기
# ============================================================
class DataExporter:
    """데이터 내보내기/가져오기"""

    @staticmethod
    def _normalize_numbers(numbers: Any) -> list[Any]:
        normalized = normalize_numbers(numbers)
        if normalized:
            return normalized

        values = list(numbers) if isinstance(numbers, (list, tuple, set)) else []
        padded: list[Any] = []
        for value in values[:6]:
            parsed = normalize_positive_int(value)
            padded.append(parsed if parsed is not None else "")
        while len(padded) < 6:
            padded.append("")
        return padded

    @staticmethod
    def export_to_csv(
        data: list[dict[str, Any]], filepath: str, data_type: str = "favorites"
    ):
        """CSV로 내보내기"""
        try:
            with open(filepath, "w", encoding="utf-8-sig", newline="") as f:
                writer = csv.writer(f)
                if data_type == "favorites":
                    writer.writerow(
                        [
                            "번호1",
                            "번호2",
                            "번호3",
                            "번호4",
                            "번호5",
                            "번호6",
                            "메모",
                            "생성일",
                        ]
                    )
                    for item in data:
                        nums = DataExporter._normalize_numbers(item.get("numbers", []))
                        memo = protect_spreadsheet_formula(item.get("memo", ""))
                        created = protect_spreadsheet_formula(
                            item.get("created_at", "")
                        )
                        writer.writerow([*nums, memo, created])
                elif data_type == "history":
                    writer.writerow(
                        ["번호1", "번호2", "번호3", "번호4", "번호5", "번호6", "생성일"]
                    )
                    for item in data:
                        nums = DataExporter._normalize_numbers(item.get("numbers", []))
                        created = protect_spreadsheet_formula(
                            item.get("created_at", "")
                        )
                        writer.writerow([*nums, created])
                elif data_type == "winning_stats":
                    writer.writerow(
                        [
                            "회차",
                            "번호1",
                            "번호2",
                            "번호3",
                            "번호4",
                            "번호5",
                            "번호6",
                            "보너스",
                        ]
                    )
                    for item in data:
                        draw_no = protect_spreadsheet_formula(item.get("draw_no", ""))
                        nums = DataExporter._normalize_numbers(item.get("numbers", []))
                        bonus = protect_spreadsheet_formula(item.get("bonus", ""))
                        writer.writerow([draw_no, *nums, bonus])

            logger.info(f"Exported {len(data)} items to {filepath}")
            return True
        except Exception as e:
            logger.error(f"Failed to export CSV: {e}")
            return False

    @staticmethod
    def export_to_json(data: list[dict[str, Any]], filepath: str):
        """JSON으로 내보내기"""
        try:
            with open(filepath, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            logger.info(f"Exported {len(data)} items to {filepath}")
            return True
        except Exception as e:
            logger.error(f"Failed to export JSON: {e}")
            return False

    @staticmethod
    def export_any_json(data: Any, filepath: str):
        try:
            with open(filepath, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            logger.info(f"Exported JSON payload to {filepath}")
            return True
        except Exception as e:
            logger.error(f"Failed to export generic JSON: {e}")
            return False

    @staticmethod
    def import_from_json(filepath: str) -> list[dict[str, Any]] | None:
        """JSON에서 가져오기"""
        try:
            if _json_import_too_large(filepath):
                logger.error(f"Refusing oversized JSON import: {filepath}")
                return None
            with open(filepath, encoding="utf-8") as f:
                data = json.load(f)
            logger.info(f"Imported {len(data)} items from {filepath}")
            return data
        except Exception as e:
            logger.error(f"Failed to import JSON: {e}")
            return None

    @staticmethod
    def import_any_json(filepath: str) -> Any:
        try:
            if _json_import_too_large(filepath):
                logger.error(f"Refusing oversized generic JSON import: {filepath}")
                return None
            with open(filepath, encoding="utf-8") as f:
                data = json.load(f)
            logger.info(f"Imported generic JSON from {filepath}")
            return data
        except Exception as e:
            logger.error(f"Failed to import generic JSON: {e}")
            return None
