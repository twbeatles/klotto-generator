import datetime as dt
import json
import re
from collections.abc import Iterable, Mapping
from typing import Any
from zoneinfo import ZoneInfo

from klotto.core.lotto_rules import safe_int
from klotto.net.endpoints import MAX_FUTURE_DRAW_SLACK

try:
    KST = ZoneInfo("Asia/Seoul")
except Exception:
    KST = dt.timezone(dt.timedelta(hours=9), name="Asia/Seoul")
DRAW_BASE_DATE = dt.date(2002, 12, 7)
DRAW_OPEN_HOUR_KST = 22


def _coerce_kst_datetime(now: dt.datetime | None = None) -> dt.datetime:
    current = now or dt.datetime.now(tz=KST)
    if current.tzinfo is None:
        return current.replace(tzinfo=KST)
    return current.astimezone(KST)


def estimate_latest_draw(now: dt.datetime | None = None) -> int:
    """Estimate the latest available draw using the Saturday 22:00 KST release cutoff."""
    current = _coerce_kst_datetime(now)
    today = current.date()
    days_diff = (today - DRAW_BASE_DATE).days
    estimated_draw = days_diff // 7 + 1
    if current.weekday() == 5 and current.hour < DRAW_OPEN_HOUR_KST:
        estimated_draw -= 1
    return max(1, estimated_draw)


def split_missing_draws(
    existing_draws: Iterable[int],
    latest_draw: int,
    *,
    current_draw: int | None = None,
    recent_window: int = 20,
    allowed_missing: Iterable[int] = (),
) -> dict[str, list[int]]:
    normalized_latest = max(0, int(latest_draw or 0))
    if normalized_latest <= 0:
        return {"all": [], "recent": [], "historical": []}

    existing = {int(draw_no) for draw_no in existing_draws if int(draw_no) > 0}
    allowed = {int(draw_no) for draw_no in allowed_missing if int(draw_no) > 0}
    current = max(normalized_latest, int(current_draw or normalized_latest))
    recent_start = max(1, current - max(0, int(recent_window or 0)))
    missing_all = [
        draw_no
        for draw_no in range(1, normalized_latest + 1)
        if draw_no not in existing and draw_no not in allowed
    ]
    recent_missing = [draw_no for draw_no in missing_all if draw_no >= recent_start]
    historical_missing = [draw_no for draw_no in missing_all if draw_no < recent_start]
    return {
        "all": missing_all,
        "recent": recent_missing,
        "historical": historical_missing,
    }


def format_draw_date(date_str: str) -> str:
    if len(date_str) == 8 and date_str.isdigit():
        return f"{date_str[:4]}-{date_str[4:6]}-{date_str[6:8]}"
    return date_str


def normalize_draw_date(raw_value: Any = "") -> str:
    """웹앱 normalizeDrawDate와 같은 달력 검증 포함 정규화."""
    raw = str(raw_value or "").strip()
    if not raw:
        return ""
    normalized = (
        f"{raw[:4]}-{raw[4:6]}-{raw[6:8]}"
        if len(raw) == 8 and raw.isdigit()
        else raw
    )
    match = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", normalized)
    if not match:
        return ""
    year, month, day = (int(match.group(1)), int(match.group(2)),
                        int(match.group(3)))
    try:
        parsed = dt.date(year, month, day)
    except ValueError:
        return ""
    return parsed.isoformat()


def get_max_allowed_draw_no(now: dt.datetime | None = None) -> int:
    """프록시가 허용하는 미래 회차 상한 (추정 최신 + slack)."""
    return estimate_latest_draw(now) + MAX_FUTURE_DRAW_SLACK


def parse_sync_payload(raw_text: str) -> dict[str, Any] | list[Any] | None:
    """웹앱 parseSyncPayload와 같은 관대한 JSON 파싱.

    이중 인코딩, ``{"contents": ...}`` 래핑, 크롤러 접두사를 처리한다.
    """
    text = str(raw_text or "").strip()
    if not text:
        return None
    if text.startswith("Title:") and "Markdown Content:" in text:
        text = text.split("Markdown Content:", 1)[1].strip()
    try:
        parsed = json.loads(text)
    except (json.JSONDecodeError, ValueError):
        return None
    if isinstance(parsed, str):
        try:
            parsed = json.loads(parsed)
        except (json.JSONDecodeError, ValueError):
            return None
    if isinstance(parsed, dict):
        contents = parsed.get("contents")
        if isinstance(contents, str):
            try:
                parsed = json.loads(contents)
            except (json.JSONDecodeError, ValueError):
                return None
        elif contents is not None:
            parsed = contents
    if isinstance(parsed, (dict, list)):
        return parsed
    return None


def extract_single_draw_from_payload(payload: Any) -> dict[str, Any] | None:
    """hybrid/normalized/data 배열 등 여러 shape에서 1회차 추출."""
    if not isinstance(payload, (dict, list)):
        return None
    if isinstance(payload, dict):
        normalized = payload.get("normalized")
        if isinstance(normalized, list) and normalized:
            candidate = normalize_legacy_draw_payload(
                _to_legacy_payload(normalized[0])
            )
            if candidate:
                return candidate
        data = payload.get("data")
        if isinstance(data, dict) and isinstance(data.get("list"), list):
            items = data["list"]
            if items:
                candidate = normalize_legacy_draw_payload(
                    _to_legacy_payload(items[0])
                )
                if candidate:
                    return candidate
        if isinstance(data, list) and data:
            candidate = normalize_legacy_draw_payload(
                _to_legacy_payload(data[0])
            )
            if candidate:
                return candidate
        direct = normalize_legacy_draw_payload(_to_legacy_payload(payload))
        if direct:
            return direct
        return None
    if isinstance(payload, list) and payload:
        return normalize_legacy_draw_payload(_to_legacy_payload(payload[0]))
    return None


def _to_legacy_payload(item: Any) -> dict[str, Any]:
    """정규/원본 키를 레거시 페이로드 키로 매핑."""
    if not isinstance(item, Mapping):
        return {}
    get = item.get
    numbers = get("numbers")
    if not isinstance(numbers, (list, tuple)) or len(numbers) != 6:
        numbers = [
            get("drwtNo1", get("tm1WnNo")),
            get("drwtNo2", get("tm2WnNo")),
            get("drwtNo3", get("tm3WnNo")),
            get("drwtNo4", get("tm4WnNo")),
            get("drwtNo5", get("tm5WnNo")),
            get("drwtNo6", get("tm6WnNo")),
        ]
    else:
        numbers = list(numbers)
    draw_no = get("draw_no", get("drwNo", get("ltEpsd")))
    date_value = get("date", get("drwNoDate", get("ltRflYmd", "")))
    bonus = get("bonus", get("bnusNo", get("bnsWnNo")))
    return {
        "drwNo": draw_no,
        "drwNoDate": date_value,
        "drwtNo1": numbers[0] if len(numbers) > 0 else None,
        "drwtNo2": numbers[1] if len(numbers) > 1 else None,
        "drwtNo3": numbers[2] if len(numbers) > 2 else None,
        "drwtNo4": numbers[3] if len(numbers) > 3 else None,
        "drwtNo5": numbers[4] if len(numbers) > 4 else None,
        "drwtNo6": numbers[5] if len(numbers) > 5 else None,
        "bnusNo": bonus,
        "firstWinamnt": get(
            "first_prize", get("firstWinamnt", get("rnk1WnAmt", 0))
        ),
        "firstPrzwnerCo": get(
            "first_winners", get("firstPrzwnerCo", get("rnk1WnNope", 0))
        ),
        "totSellamnt": get(
            "total_sales", get("totSellamnt", get("rlvtEpsdSumNtslAmt", 0))
        ),
    }


def convert_new_api_response(payload: Mapping[str, Any]) -> dict[str, Any] | None:
    """Convert the current API response shape into the legacy widget payload."""
    try:
        data_list = payload.get("data", {}).get("list", [])
        if not data_list:
            return None

        item = data_list[0]
        return {
            "returnValue": "success",
            "drwNo": item.get("ltEpsd"),
            "drwNoDate": format_draw_date(str(item.get("ltRflYmd", ""))),
            "drwtNo1": item.get("tm1WnNo"),
            "drwtNo2": item.get("tm2WnNo"),
            "drwtNo3": item.get("tm3WnNo"),
            "drwtNo4": item.get("tm4WnNo"),
            "drwtNo5": item.get("tm5WnNo"),
            "drwtNo6": item.get("tm6WnNo"),
            "bnusNo": item.get("bnsWnNo"),
            "firstWinamnt": item.get("rnk1WnAmt", 0),
            "firstPrzwnerCo": item.get("rnk1WnNope", 0),
            "totSellamnt": item.get("rlvtEpsdSumNtslAmt", 0),
        }
    except Exception:
        return None


def normalize_legacy_draw_payload(payload: Mapping[str, Any]) -> dict[str, Any] | None:
    """Normalize the legacy widget payload into a canonical draw record."""
    draw_no = safe_int(payload.get("drwNo"))
    numbers = [
        safe_int(payload.get("drwtNo1")),
        safe_int(payload.get("drwtNo2")),
        safe_int(payload.get("drwtNo3")),
        safe_int(payload.get("drwtNo4")),
        safe_int(payload.get("drwtNo5")),
        safe_int(payload.get("drwtNo6")),
    ]
    bonus = safe_int(payload.get("bnusNo"))
    if (
        draw_no <= 0
        or any(number < 1 or number > 45 for number in numbers)
        or len(set(numbers)) != 6
        or bonus < 1
        or bonus > 45
        or bonus in numbers
    ):
        return None

    raw_date = payload.get("drwNoDate")
    date_value = normalize_draw_date(raw_date) if raw_date else ""
    return {
        "draw_no": draw_no,
        "date": date_value,
        "numbers": numbers,
        "bonus": bonus,
        "first_prize": safe_int(payload.get("firstWinamnt")),
        "first_winners": safe_int(payload.get("firstPrzwnerCo")),
        "total_sales": safe_int(payload.get("totSellamnt")),
    }


__all__ = [
    "DRAW_BASE_DATE",
    "DRAW_OPEN_HOUR_KST",
    "KST",
    "_coerce_kst_datetime",
    "convert_new_api_response",
    "estimate_latest_draw",
    "extract_single_draw_from_payload",
    "format_draw_date",
    "get_max_allowed_draw_no",
    "normalize_draw_date",
    "normalize_legacy_draw_payload",
    "parse_sync_payload",
    "split_missing_draws",
]
