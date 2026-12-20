from __future__ import annotations

import sqlite3
from pathlib import Path

from klotto.config import copy_bundled_db


def _write_draws_db(path: Path, draw_nos: list[int]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE draws (draw_no INTEGER PRIMARY KEY)")
        conn.executemany(
            "INSERT INTO draws (draw_no) VALUES (?)",
            [(draw_no,) for draw_no in draw_nos],
        )
        conn.commit()


def test_copy_bundled_db_verifies_schema(tmp_path: Path):
    src = tmp_path / "src" / "lotto_history.db"
    dst = tmp_path / "dst" / "lotto_history.db"
    _write_draws_db(src, [1, 2, 3])

    assert copy_bundled_db(src, dst) is True

    with sqlite3.connect(dst) as conn:
        stored = {row[0] for row in conn.execute("SELECT draw_no FROM draws")}
    assert stored == {1, 2, 3}


def test_copy_bundled_db_leaves_no_partial_file(tmp_path: Path):
    src = tmp_path / "src" / "lotto_history.db"
    src.parent.mkdir(parents=True, exist_ok=True)
    src.write_bytes(b"not a sqlite file")
    dst = tmp_path / "dst" / "lotto_history.db"

    assert copy_bundled_db(src, dst) is False
    assert not dst.exists()
    assert list((tmp_path / "dst").glob("*.tmp")) == []
