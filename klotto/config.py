import os
import sys
import tempfile
from pathlib import Path

from klotto.net.endpoints import LOTTO_OFFICIAL_DRAW_API_URL


# ============================================================
# PyInstaller 번들 경로 처리
# ============================================================
def _get_base_path() -> Path:
    """PyInstaller 번들 또는 개발 환경의 기본 경로 반환"""
    if getattr(sys, "frozen", False):
        # PyInstaller 번들 (onefile 모드)
        meipass = getattr(sys, "_MEIPASS", None)
        if isinstance(meipass, str):
            return Path(meipass)
        if isinstance(meipass, Path):
            return meipass
        return Path(".").resolve()
    else:
        # 개발 환경
        return Path(__file__).resolve().parent.parent


def copy_bundled_db(src: Path, dst: Path) -> bool:
    """번들 DB를 임시 파일 경유 원자 교체로 복사한다.

    복사 후 스키마 가독성을 검증하고, 실패하면 부분 파일을 남기지 않는다.
    성공 시 True, 실패 시 False.
    """
    import shutil
    import sqlite3

    tmp_path: Path | None = None
    try:
        dst.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(
            prefix=f"{dst.stem}-", suffix=".tmp", dir=str(dst.parent)
        )
        os.close(fd)
        tmp_path = Path(tmp_name)
        shutil.copy2(src, tmp_path)
        # sqlite3 커넥션의 with 블록은 트랜잭션만 정리하고 닫지 않으므로
        # Windows 파일 잠금을 풀기 위해 명시적으로 닫는다.
        conn = sqlite3.connect(tmp_path)
        try:
            conn.execute("SELECT draw_no FROM draws LIMIT 1").fetchone()
        finally:
            conn.close()
        os.replace(tmp_path, dst)
        return True
    except Exception:
        return False
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink()
            except OSError:
                pass


def _get_db_path() -> Path:
    """DB 경로 결정: 번들에 있으면 사용자 데이터 폴더로 복사 후 사용"""
    base = _get_base_path()
    bundled_db = base / "data" / "lotto_history.db"
    user_db = Path.home() / ".lotto_generator" / "lotto_history.db"

    # 번들에 DB가 있고 사용자 폴더에 없으면 원자 복사로 복사
    if bundled_db.exists() and not user_db.exists():
        copy_bundled_db(bundled_db, user_db)

    # 사용자 폴더의 DB 우선, 없으면 번들/개발 경로
    if user_db.exists():
        return user_db
    elif bundled_db.exists():
        return bundled_db
    else:
        # 개발 환경에서 data 폴더 경로
        return Path(__file__).resolve().parent.parent / "data" / "lotto_history.db"


def _get_user_data_dir() -> Path:
    return Path.home() / ".lotto_generator"


# ============================================================
# 상수 정의
# ============================================================
APP_CONFIG = {
    "APP_NAME": "로또·연금복권 프로",
    "PACKAGE_SLUG": "lotto-pension-pro-desktop",
    "VERSION": "3.0",
    "BACKUP_EXPORT_PREFIX": "lotto_pension_pro_backup_v5",
    "WINDOW_SIZE": (1480, 960),
    "APP_DATA_DIR": _get_user_data_dir(),
    "SETTINGS_FILE": _get_user_data_dir() / "settings.json",
    "FAVORITES_FILE": _get_user_data_dir() / "favorites.json",
    "HISTORY_FILE": _get_user_data_dir() / "history.json",
    "APP_STATE_FILE": _get_user_data_dir() / "app_state.json",
    "WINNING_STATS_FILE": _get_user_data_dir() / "winning_stats.json",
    "PENSION720_STATS_FILE": _get_base_path() / "data" / "pension720_stats.json",
    "LOTTO_HISTORY_DB": _get_db_path(),
    "MAX_SETS": 20,
    "MAX_FIXED_NUMS": 6,
    "OPTIMAL_SUM_RANGE": (100, 175),
    "API_TIMEOUT": 10,
    "MAX_HISTORY": 500,
    "WINNING_STATS_CACHE_SIZE": 100,
    "SYNC_RECENT_WINDOW": 20,
    "HISTORICAL_SYNC_BATCH_SIZE": 10,
    "MAX_SYNC_NEW_DRAWS_PER_RUN": 60,
    "ALLOWED_MISSING_DRAWS": [],
    "LATEST_DRAW_STALE_THRESHOLD": 2,
    "MAX_BACKTEST_SPAN": 120,
    "MAX_COMPARE_STRATEGIES": 5,
    "MAX_CAMPAIGN_WEEKS": 24,
    "MAX_CAMPAIGN_SETS_PER_WEEK": 20,
    "MAX_CAMPAIGN_TOTAL_TICKETS": 300,
    "MAX_PENSION720_TICKETS": 1000,
    "MAX_STRATEGY_PRESETS": 30,
}

LOTTO_COLORS = {
    "1-10": {"bg": "#FBC400", "text": "black", "gradient": "#FFD700"},
    "11-20": {"bg": "#2980B9", "text": "white", "gradient": "#3498DB"},
    "21-30": {"bg": "#C0392B", "text": "white", "gradient": "#E74C3C"},
    "31-40": {"bg": "#7F8C8D", "text": "white", "gradient": "#95A5A6"},
    "41-45": {"bg": "#27AE60", "text": "white", "gradient": "#2ECC71"},
}

DHLOTTERY_API_URL = LOTTO_OFFICIAL_DRAW_API_URL + "{}"

THEMES = {
    "light": {
        "name": "라이트",
        "bg_primary": "#FFFFFF",  # Pure white for modern feel
        "bg_secondary": "#F7F9FC",  # Very light cool gray
        "bg_tertiary": "#EDF1F7",  # Slightly darker for inputs/cards
        "bg_hover": "#E4E9F2",
        "text_primary": "#222B45",  # Deep navy, almost black
        "text_secondary": "#8F9BB3",  # Cool gray
        "text_muted": "#C5CEE0",
        "border": "#E4E9F2",
        "border_light": "#EDF1F7",
        "accent": "#3366FF",  # Vibrant blue
        "accent_hover": "#274BDB",
        "accent_light": "#D6E4FF",  # Very light blue for backgrounds
        "success": "#00D68F",  # Vibrant green
        "success_light": "#DBF9ED",
        "warning": "#FFAA00",
        "warning_light": "#FFF5DB",
        "danger": "#FF3D71",
        "danger_light": "#FFD6D9",
        "neutral": "#8F9BB3",
        "shadow": "rgba(44, 51, 73, 0.1)",
        "shadow_medium": "rgba(44, 51, 73, 0.2)",
        "glow": "rgba(51, 102, 255, 0.3)",
        "card_bg": "#FFFFFF",
        "result_row_alt": "#F7F9FC",
    },
    "dark": {
        "name": "다크",
        "bg_primary": "#192038",  # Deep blue-gray
        "bg_secondary": "#222B45",  # Card background
        "bg_tertiary": "#2E3A59",  # Input background
        "bg_hover": "#3D4D75",
        "text_primary": "#FFFFFF",
        "text_secondary": "#8F9BB3",
        "text_muted": "#586582",
        "border": "#2E3A59",
        "border_light": "#252F4F",
        "accent": "#3366FF",  # Same vibrant blue
        "accent_hover": "#598BFF",  # Lighter on hover for dark mode
        "accent_light": "#1A2138",  # Dark tone
        "success": "#00D68F",
        "success_light": "#00422D",
        "warning": "#FFAA00",
        "warning_light": "#4D3400",
        "danger": "#FF3D71",
        "danger_light": "#4D1222",
        "neutral": "#596987",
        "shadow": "rgba(0, 0, 0, 0.4)",
        "shadow_medium": "rgba(0, 0, 0, 0.6)",
        "glow": "rgba(51, 102, 255, 0.4)",
        "card_bg": "#222B45",
        "result_row_alt": "#1F2640",
    },
}
