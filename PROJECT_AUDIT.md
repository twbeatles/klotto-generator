# Project Audit — klotto-generator (로또·연금복권 프로 v3.0)

- 감사 일시: 2026-12-20 (UTC)
- 감사 기준: `main` HEAD `40cd89d` (2026-11-17, "Rollout S1-S3 lint/bug fixes + S5 ruff format")
- 직전 감사: 2026-10-06판 (`PROJECT_AUDIT.md` 구판, 기준 `869183e` 이후 변경 94파일 추적)
- 감사 방식: 읽기 전용 코드 감사 + CodeGraph MCP 6회 + 저장소 자체 게이트 실행. 제품 코드 수정 없음.
- 실행한 검증: `pytest -q` 94 passed, `ruff check` 통과, `pyright` 0 errors, `scripts/check_utf8.py` 107 files 통과, `scripts/verify_db.py` (읽기 전용), 회차 추정치 계산(읽기 전용).
- 운영 데이터 변경 없음. 네트워크 동기화·스크래핑·DB 쓰기·패키지 설치를 실행하지 않음. 작업 종료 시 `git status`에 감사로 인한 변경 없음.
- "로또 히스토리 최신버전 갱신"은 코드 기준을 최신 HEAD로 갱신했다는 의미로 처리했다. 당첨 DB·엑셀 등 운영 데이터는 감사 제약에 따라 갱신하지 않았고, 그 결과 데이터 시차는 관찰 사실로만 기록한다(§2, §5).

## 1. Executive Summary

전체 상태: **양호하나 잔존 위험 있음 (Good with residuals)**. 직전 감사(2026-10-06)의 Critical/High 1건과 Medium 4건에 대한 remediation이 코드와 회귀 테스트로 확인되었다. 최초·전체 동기화 프리즈, 백업 합치기 수량 증가, stale allowlist, 손상 상태 교체, prefs 롤백, 스냅샷 복원 경로 없음은 이번 HEAD에서 해소되거나 완화되었다.

현재 실제 존재하는 문제는 **조용한 저장 실패 1건(Medium)과 종료·단일인스턴스·동기화 계획의 잔존 엣지 4건(Low)** 이다. 평상시에는 드러나지 않으며, 터져도 DB 파일 파손형 손상보다는 "저장됐다고 믿었는데 안 된" 형태의 유실·오해에 가깝다. 데이터 손상 가능성은 **낮음** 으로 판단한다.

가장 중요한 문제 3개:

1. `store.save()` 반환값이 전 코드베이스에서 무시되고 `last_save_error`가 UI에 노출되지 않아, 디스크 가득 참·권한·락 경합 시 저장이 조용히 유실된다 (ISSUE-001, Medium, Confirmed).
2. 종료 시 15초/5초 join 타임아웃 만료 후에도 "닫기 강행"하므로, fetch Stall 중 종료하면 실행 중 `QThread` 파괴 abort가 이론상 남는다 (ISSUE-002, Medium, Likely).
3. 단일 인스턴스 가드가 예외 시 fail-open이고 명시적 해제가 없어, 가드가 꺼진 채 중복 실행되는 경로가 있다 (ISSUE-003, Low, Confirmed).

가장 먼저 수정할 영역: `store.save()` 호출 규약(실패 전파 또는 중앙 토스트), `closeEvent` 타임아웃 만료 처리, `acquire_app_lock` fail-open 제거.

## 2. Project Understanding

### 목적

PySide6 데스크톱 앱. 로또 6/45와 연금복권 720+의 번호 생성·전략 백테스트·당첨 확인·데이터 동기화·백업/내보내기를 제공한다. 참고 문서 중 실제로 존재하는 것은 [README.md](/C:/twbeatles-repos/klotto-generator/README.md) 뿐이다. `AGENTS.md`·`CLAUDE.md`·`GEMINI.md`는 리포지터리에 없고, [.gitignore](/C:/twbeatles-repos/klotto-generator/.gitignore:54-65)는 `/AGENTS.md`·`/.agents/`·`/.claude/` 등을 커밋 제외로 명시한다. 따라서 이번 감사의 개발 규칙 근거는 `README.md`·[ruff.toml](/C:/twbeatles-repos/klotto-generator/ruff.toml)·[pyrightconfig.json](/C:/twbeatles-repos/klotto-generator/pyrightconfig.json)·[requirements.txt](/C:/twbeatles-repos/klotto-generator/requirements.txt)·[requirements-optional.txt](/C:/twbeatles-repos/klotto-generator/requirements-optional.txt)·[klottogenerator.spec](/C:/twbeatles-repos/klotto-generator/klottogenerator.spec)이다.

### 구조·실행 흐름

- 진입점: [run_klotto.py](/C:/twbeatles-repos/klotto-generator/run_klotto.py) → [klotto/main.py](/C:/twbeatles-repos/klotto-generator/klotto/main.py:71) `main()` → `acquire_app_lock()` → `LottoApp` 표시 → `start_sync()`.
- 메인 윈도우·동기화: [klotto/ui/main_window/window.py](/C:/twbeatles-repos/klotto-generator/klotto/ui/main_window/window.py) `LottoApp.start_sync` → [klotto/core/sync_service.py](/C:/twbeatles-repos/klotto-generator/klotto/core/sync_service.py:28) `LottoSyncWorker` (fetch는 워커 스레드, DB 반영도 워커 스레드 배치 커밋) → `finished` 시그널 → GUI `_on_sync_finished` → DB에서 reload → `settle_tickets_if_possible` → `save()` → 전체 뷰 갱신. 100건 초과 시 `_begin_chunked_apply`·`_apply_sync_chunk`로 분할 적용한다.
- 당첨 DB·통계: [klotto/core/stats.py](/C:/twbeatles-repos/klotto-generator/klotto/core/stats.py) (`draws` 테이블 PK `draw_no`, 파라미터 바인딩 전용, `ON CONFLICT` upsert), `winning_stats.json` 캐시(원자 저장).
- 상태 저장소: [klotto/data/store/](/C:/twbeatles-repos/klotto-generator/klotto/data/store) (`base`·`backup`·`normalization`·`tickets`·`campaigns`·`pension720`·`strategy_prefs`·`favorites`·`history`), [klotto/data/store_utils.py](/C:/twbeatles-repos/klotto-generator/klotto/data/store_utils.py) (프로세스 간 파일 락 + `os.replace` 원자 저장), [klotto/data/app_state.py](/C:/twbeatles-repos/klotto-generator/klotto/data/app_state.py).
- 네트워크: [klotto/net/http.py](/C:/twbeatles-repos/klotto-generator/klotto/net/http.py) (`urllib`, `API_TIMEOUT=10`, 프록시 정규화·화이트리스트 방식), [klotto/net/client.py](/C:/twbeatles-repos/klotto-generator/klotto/net/client.py).
- 전략·생성·백테스트: `klotto/core/strategy/` + `strategy_engine.py`, `generator.py`, `generation_service.py`, `backtest.py`, `pension720_engine.py`.
- UI: `klotto/ui/main_window/pages/` (생성·통계·AI·백테스트·연금복권·당첨확인·데이터·설정), `dialogs/`, `scanner.py`, `qr_utils.py`, `data/exporter.py`, `scripts/` (scrape/export/refresh/verify).

### 저장 방식

- 당첨 번호: `~/.lotto_generator/lotto_history.db` (SQLite) 우선, `winning_stats.json` 캐시. 미존재 시 번들·개발 경로로 폴백 복사.
- 사용자 상태: `~/.lotto_generator/app_state.json` (원자 저장 + 파일 락). 손상·타입 불일치 시 원본 바이트 보존 후 기본값으로 시작한다.
- 연금복권 기준: 리포 `data/pension720_stats.json` 번들(2026-05-22 기준, 이번 감사 시점 파일 시각).

### 외부 의존성

동행복권 API 2종(로또 회차 조회·연금복권 목록), 선택 의존성(`opencv`·`pyzbar`·`openpyxl`, 부재 시 기능별 graceful degrade). 필수 의존성은 PySide6·qrcode·requests·Pillow·numpy이며, 현재 [requirements.txt](/C:/twbeatles-repos/klotto-generator/requirements.txt)는 선택 패키지까지 합쳐져 있다.

### 데이터 시차 관찰 (수정 아님)

- `scripts/verify_db.py` 실측: 총 1245행, 최신 1245회(2026-10-10). 감사일(2026-12-20) 추정치 `estimate_latest_draw()`는 1255회로 약 10회차 뒤처져 있다. 네트워크 fetch를 실행하지 않았으므로 미수집분이 실제로 존재하는지는 단정하지 않는다.

## 3. Audit Coverage & Limitations

### 확인한 모듈

`main.py`(락·진입), `config.py`(경로·상수), `sync_service.py`(전체), `stats.py`(스키마·upsert·캐시), `draws.py`, `net/http.py`·`net/client.py`, `store/base.py`·`backup.py`·`normalization.py`·`store_utils.py`·`app_state.py`, `tickets`·`campaigns`·`pension720`·`favorites`·`history`·`strategy_prefs`, `data/exporter.py`(JSON 크기 상한·CSV 수식 보호), `data/pension720.py`(수식 보호), `qr_utils.py`·`dialogs/winning_check.py`(QR 오류 경로), `window.py`(동기화·종료 전체), `pages/data.py`(백업·스냅샷 복원)·`pages/pension720.py`(갱신 배선), `task_thread.py`, `scanner.py`(종료 처리), `lotto_rules.py`(검증), `spec`·`scripts`(scrape/export/refresh/verify)·`tests/` 목록.

### CodeGraph 분석 (MCP 사용)

`mcp__codegraph.codegraph_explore`를 6회 사용했다. `merge_ticket_entries`·`import_backup_payload`·`save_json_atomic`·`acquire_file_lock`, `ALLOWED_MISSING_DRAWS`·`split_missing_draws`·`LottoSyncWorker`·`start_sync`·`_on_sync_finished`·`upsert_winning_data`, `closeEvent`·`_cancel_background_work`·`main`·`acquire_app_lock`·`APP_CONFIG`, `_apply_sync_chunk`·`_finalize_sync`·`merge_state`의 호출 관계와 원문을 코드그래프에서 받고, 모든 이슈 근거는 파일 직접 열람으로 재확인했다. `ALLOWED_MISSING_DRAWS`는 인덱스에 존재하지 않는다는 응답을 받았고, 실제 파일([klotto/config.py](/C:/twbeatles-repos/klotto-generator/klotto/config.py:78))에서 값이 `[]`임을 직접 확인했다.

### 수행한 테스트·프로브

- `.venv\Scripts\python.exe -m pytest -q`: **94 passed** (19.34초, `RuntimeWarning` 6건은 종료 disconnect 미연결 경고, 실패 아님).
- `ruff check .`: **All checks passed** (전역 ruff 0.17.8).
- `pyright`: **0 errors, 0 warnings**.
- `scripts/check_utf8.py`: **107 files 통과**.
- `scripts/verify_db.py`: `Total rows: 1245`, 최신 1245회(2026-10-10). 읽기 전용.
- `estimate_latest_draw()` 계산: 1255 (읽기 전용, 네트워크 없음).
- `pytest --collect-only`: 94 tests collected. `test_import_backup_twice_keeps_ticket_quantity_stable` 등 회귀 테스트 존재를 목록·본문으로 확인했다.

### 미확인 영역

실제 GUI 실행(headless 전체 시나리오는 기존 테스트로만 간접 확인), PyInstaller 번들 실행, macOS/Linux, 실물 카메라 QR 스캔, 네트워크 장애 주입·API 스키마 변경, 다중 프로세스 저장 경합 재현, 종료 타이밍 재현. 이에 따라 동시성·종료 이슈는 Likely로 분류하고 Confirmed와 분리했다.

### 직전 감사 remediation 검증 결과

| 직전 이슈 | 이번 확인 | 판정 |
|---|---|---|
| 합치기 반복 시 수량 증가 (High) | `merge_ticket_entries`가 `max` 유지로 변경([normalization.py](/C:/twbeatles-repos/klotto-generator/klotto/data/store/normalization.py:525)), 회귀 테스트 `test_import_backup_twice_keeps_ticket_quantity_stable` 통과 | 해소 확인 |
| `ALLOWED_MISSING_DRAWS = [146]` 잔재 | [config.py](/C:/twbeatles-repos/klotto-generator/klotto/config.py:78) `[]`, 양쪽 소비 경로(`sync_service.py` 69·84행)도 allowlist 경유라 빈 리스트면 전체 수집 | 해소 확인 |
| 종료 join 미확인 크래시 | `_wait_for_thread` 도입·반환 확인·15초/5초 대기·시그널 disconnect([window.py](/C:/twbeatles-repos/klotto-generator/klotto/ui/main_window/window.py:630)) | 완화, 잔존 엣지만 ISSUE-002로 이관 |
| 다중 인스턴스 저장 실패 | `QLockFile` 단일 가드 + `test_main_guard.py` 2건 통과([main.py](/C:/twbeatles-repos/klotto-generator/klotto/main.py:15)) | 완화, 잔존 엣지를 ISSUE-001·003으로 이관 |
| 완료 핸들러 GUI 프리즈 | 워커 스레드 배치 DB 반영(`_apply_records_to_db`, 100건 커밋) + `dbApplied` 분기 + 100건 청크 GUI 분할([sync_service.py](/C:/twbeatles-repos/klotto-generator/klotto/core/sync_service.py:111)·[window.py](/C:/twbeatles-repos/klotto-generator/klotto/ui/main_window/window.py:393)) | 해소 확인 (구 `_apply_sync_records` 경로는 `dbApplied` falsy 때만 도달하는 예비 경로로 잔존) |
| prefs 롤백·스냅샷 복원 없음 | merge 시 현행 prefs/health 유지([backup.py](/C:/twbeatles-repos/klotto-generator/klotto/data/store/backup.py:67)), 스냅샷 목록·복원 UI(`data.py` 337·341행), 비-dict 상태 원본 보존(`base.py` 114·140행), JSON 32MB 상한(`exporter.py` 13·131·145행) | 해소 확인 |

## 4. Findings

### [ISSUE-001] 저장 실패가 조용히 유실된다 — `save()` 반환 무시 + 사용자 통지 없음

- 위치: [klotto/data/store/base.py](/C:/twbeatles-repos/klotto-generator/klotto/data/store/base.py:273) `StoreAPI.save()` (반환 bool, 실패 시 `last_save_error` 기록), 호출 40여 곳 전체 (`store/*`, `core/settings.py`, `pages/data.py`, [window.py](/C:/twbeatles-repos/klotto-generator/klotto/ui/main_window/window.py:158) 6곳 등 bare `self.store.save()` / `self.save()`).
- 심각도 및 우선순위: Medium / 1순위.
- 신뢰도: Confirmed (호출 40여 곳 전수 패턴 확인 + `last_save_error`를 읽어 사용자에게 보여주는 코드가 없음).
- 문제 및 발생 조건: 디스크 가득 참·권한 상실·락 경합(10초 타임아웃)으로 `save_json_atomic`이 `False`를 반환해도 호출자가 무시한다. `last_save_error`는 메모리에만 남고 상태바·다이얼로그에 노출되지 않는다. 단일 인스턴스 가드로 다중 실행 경합은 줄었지만 단일 프로세스 실패 경로는 그대로다.
- 실제 영향: 번호 저장·설정 변경·동기화 메타·백업 가져오기가 "성공 메시지 후 미반영"이 된다. DB(`draws`)는 별도 커밋이라 당첨 데이터 자체는 남지만, 사용자 상태(JSON)만 조용히 롤백된 것처럼 보인다.
- 코드·테스트 근거: `save()`는 성공 시 `True`, 실패 시 `False` + 로그만 남긴다. `import_backup_payload` ([backup.py](/C:/twbeatles-repos/klotto-generator/klotto/data/store/backup.py:83))도 `self.save()` 결과를 덮어쓰고 항상 카운트 요약을 반환한다. `pytest` 94 passed에는 저장 실패 전파 테스트가 없다.
- 반증 검토 및 보호 장치: 단일 인스턴스 가드·원자 저장(`os.replace`)·임시파일 정리로 파일 파손 자체는 막힌다. 정상 디스크·단일 실행에서는 발생하지 않는다. 그러나 보호 장치는 "깨짐 방지"이지 "유실 통지"가 아니라 반증이 되지 않는다.
- 호출 관계 및 영향 범위: `save_json_atomic` ← 전 store + `WinningStatsManager._save` → `app_state.json`·`winning_stats.json`. 영향은 사용자 상태·캐시 JSON 전체.
- 권장 수정 방향: `save()` 실패를 호출 규약으로 통일한다. 최소안은 `window`·`data` 진입점에서만 반환 확인 + 상태바·다이얼로그 통지, 차선은 중앙 토스트 유틸에 `last_save_error` 노출이다. `import_backup_payload`는 저장 실패 시 요약에 `saved: False`를 포함한다.
- 회귀 테스트: 락 선점(또는 읽기 전용 경로 주입) 상태에서 `save()`가 `False` + `last_save_error` 기록, 진입점이 경고 UI 경로를 타는지 단언하는 테스트.

### [ISSUE-002] 종료 타임아웃 만료 후에도 닫기를 강행한다 — 실행 중 스레드 파괴 잔존

- 위치: [klotto/ui/main_window/window.py](/C:/twbeatles-repos/klotto-generator/klotto/ui/main_window/window.py:646) `_cancel_background_work`, [같은 파일](/C:/twbeatles-repos/klotto-generator/klotto/ui/main_window/window.py:673) `closeEvent`.
- 심각도 및 우선순위: Medium / 2순위.
- 신뢰도: Likely (정적 경로 확정, 종료 재현은 미실시).
- 문제 및 발생 조건: `worker.wait(15초)`·`task.wait(5초)` 실패 시 로그만 남기고 `closeEvent`가 `finally`로 그대로 진행된다. 워커는 부모 없이 생성되고(`start_sync` 329행 `LottoSyncWorker(...)`), 신호 disconnect 후에도 워커 스레드 자체는 DB 배치 쓰기를 계속할 수 있다. API Stall(회차당 최대 10초×2 시도 + 0.5초 대기)이 겹친 종료에서만 도달한다.
- 실제 영향: 종료 중 abort 크래시 가능성. DB는 100건 단위 커밋 + 취소 확인이라 파손 위험은 낮고, 미반영분은 다음 실행에서 재수집된다. 데이터보다 종료 안정성 문제다.
- 코드·테스트 근거: `_wait_for_thread` 반환을 확인하는 것까지는 고쳐졌으나(직전 감사 대비 개선), `False` 분기에 `terminate()`·모달 대기·종료 연기 중 어느 것도 없다. 기존 테스트 `test_close_cancels_running_sync_worker` 등은 정상 종료만 커버한다.
- 반증 검토 및 보호 장치: `cancel()` 플래그가 fetch 루프·DB 배치 루프에서 매 회차 확인되고, 15초 타임아웃은 정상 네트워크에서 충분하다. 평상시 종료는 안전하다.
- 호출 관계 및 영향 범위: `closeEvent` ← 윈도우 종료. 영향은 종료 안정성, 데이터 경로와 분리.
- 권장 수정 방향: 타임아웃 만료 시 `terminate()` 대신 진행 중 저장을 건너뛰는 종료 지연 모달(최대 N초) + 실패 시 강제 종료 안내 순으로 처리한다. 워커에 부모 지정 또는 `finished → deleteLater` 연결을 추가한다.
- 회귀 테스트: (offscreen) 동기화 실행 중 `closeEvent` 호출 시 크래시 없이 종료되는 테스트, `wait` 만료 시나리오에서 워커 핸들이 유실되지 않음을 단언하는 테스트.

### [ISSUE-003] 앱 락이 예외 시 fail-open이고 명시적 해제가 없다

- 위치: [klotto/main.py](/C:/twbeatles-repos/klotto-generator/klotto/main.py:15) `acquire_app_lock` (34~37행 예외 시 `True` 반환), `release_app_lock` 정의만 있고 호출 없음, `aboutToQuit`·`atexit` 연결 없음.
- 심각도 및 우선순위: Low / 3순위.
- 신뢰도: Confirmed (코드로 확정, 실제 다중 실행 재현은 미실시).
- 문제 및 발생 조건: `APP_DATA_DIR` 생성 실패 등 예외가 나면 가드 없이 단일 인스턴스로 시작한 것으로 간주한다. 정상 종료 시에도 `release_app_lock()`을 호출하지 않아 `QLockFile` 소멸자·GC에 해제를 의존한다. 두 번째 실행은 경고 후 종료만 하고 기존 창을 앞으로 가져오지 않는다.
- 실제 영향: 가드 무력화 상태에서만 ISSUE-001의 락 경합 경로가 다시 열린다. 평상시에는 `test_second_lock_acquisition_is_refused`·`test_lock_can_be_reacquired_after_release`가 통과하는 범위에서 동작한다.
- 코드·테스트 근거: `test_main_guard.py`는 `tmp_path` 격리 락만 검증하고 실제 `APP_DATA_DIR`·fail-open 분기는 커버하지 않는다.
- 반증 검토 및 보호 장치: `QLockFile.tryLock(0)` + 크래시 잔재 회수 언급이 있고, 정상 경로에서는 두 번째 실행이 거부된다.
- 호출 관계 및 영향 범위: `main()` 시작 가드. 영향은 중복 실행 방지라는 단일 지점.
- 권장 수정 방향: 예외 시 `True` 대신 `False` + 오류 다이얼로그(또는 읽기 전용 시작 선택), `app.aboutToQuit → release_app_lock` 연결, 두 번째 실행 시 기존 창 활성화(가능 범위에서).
- 회귀 테스트: 락 디렉터리 권한 오류 주입 시 시작 거부 테스트, 정상 종료 후 재획득 테스트(실제 락 경로 기준).

### [ISSUE-004] 시스템 시계가 튀면 동기화 대상이 무제한으로 늘어난다

- 위치: [klotto/core/sync_service.py](/C:/twbeatles-repos/klotto-generator/klotto/core/sync_service.py:81) `new_targets = range(latest_existing + 1, current_draw + 1)` (상한 없음), `current_draw = estimate_latest_draw()` (시스템 시계 의존, [draws.py](/C:/twbeatles-repos/klotto-generator/klotto/core/draws.py:23)).
- 심각도 및 우선순위: Low / 후순위.
- 신뢰도: Likely (코드 경로 확정, 시계 오류 재현 미실시).
- 문제 및 발생 조건: 시스템 시계가 미래로 어긋나면 `current_draw`가 부풀고 `new_targets`가 수백 회차까지 한 번에 잡힌다. `historical_batch`(10건 상한)와 달리 `new_targets`에는 상한이 없다. 회차당 fetch + 200ms sleep + 최대 1회 재시도라 수십 분 단위 동기화로 이어질 수 있다.
- 실제 영향: 장시간 동기화·진행률 정체. `cancel` 플래그·200ms sleep 단위 중단점은 있어 강제 종료 없이 취소는 된다. 데이터 오손은 없다(미래 회차는 fetch 실패로 `failed_draws`에 쌓인다).
- 코드·테스트 근거: `test_sync_service.py`는 정상 계획만 커버하고 시계 점프·상한 테스트는 없다.
- 반증 검토 및 보호 장치: 평상시 시계는 정상이고, `failed_draws`·`warning/failure` 상태 분기가 있어 오판을 성공으로 포장하지 않는다.
- 호출 관계 및 영향 범위: `_get_sync_targets` ← `LottoSyncWorker.run`. 영향은 동기화 소요 시간·진행 표시.
- 권장 수정 방향: `new_targets`에도 1회 실행 상한(예: 60회차, `HISTORICAL_SYNC_BATCH_SIZE`와 별도 상수)을 두고 초과분은 다음 실행으로 이월 + 상태 메시지에 "남은 N개" 표시.
- 회귀 테스트: 시계를 +200회차로 주입해도 1회 `targets`가 상한 이하 + 나머지가 다음 실행에서 잡히는 테스트.

### [ISSUE-005] 번들 DB 복사가 비원자적이다 — 중단 시 부분 DB 가능

- 위치: [klotto/config.py](/C:/twbeatles-repos/klotto-generator/klotto/config.py:29) `_get_db_path` (`shutil.copy2` 직접 복사, tmp+replace·체크섬·복사 후 스키마 검사 없음).
- 심각도 및 우선순위: Low / 후순위.
- 신뢰도: Likely (비원자 복사는 코드로 확정, 복사 중단 재현은 미실시).
- 문제 및 발생 조건: 번들 DB가 있고 사용자 DB가 없을 때 최초 1회 복사한다. 복사 중 프로세스 kill·디스크 부족이면 부분 파일이 `user_db` 경로에 남는다.
- 실제 영향: 다음 실행에서 워커의 `_draws_table_readable` 검사가 실패를 감지해 오류 메시지를 표시한다. 조용한 오염이 아니라 명시적 실패로 끝날 가능성이 크다. 앱 시작 자체(`WinningStatsManager._load`)의 부분 DB 처리는 이번 감사에서 끝까지 추적하지 못해 단정하지 않는다.
- 코드·테스트 근거: 복사 후 검증 코드가 없고, 이 경로의 테스트가 없다.
- 반증 검토 및 보호 장치: 최초 1회·소수 실행 경로이며, 워커 측 읽기 검사가 있다.
- 호출 관계 및 영향 범위: `_get_db_path` ← 앱·워커·스크립트의 DB 경로 결정. 영향은 최초 실행의 DB 가용성.
- 권장 수정 방향: tmp 복사 후 `os.replace` + 복사 후 `SELECT 1 FROM draws LIMIT 1` 검증, 실패 시 부분 파일 삭제.
- 회귀 테스트: 번들→사용자 복사 후 스키마 가독성 단언, 부분 파일 주입 시 오류 경로 단언.

## 5. Potential Functional Gaps

- (확인됨 — 해소) 백업 merge의 prefs/health 롤백: 이번 HEAD에서 merge가 현행 설정을 유지하고 프리셋은 id 기준 합집합으로만 추가한다. 구 스냅샷만으로 복원하던 문제는 `list_preimport_snapshots`·`restore_preimport_snapshot`(덮어쓰기 복원 + 확인 다이얼로그)로 해소되었다.
- (확인됨 — 해소) 비-dict `app_state` 교체: `_load_state`가 타입 불일치 시 `_preserve_corrupt_state`로 원본 바이트를 보존한다. `import_any_json`·`import_from_json`의 32MB 상한도 추가되었다.
- (확인됨 — 잔존 관찰) 로컬 당첨 DB 시차: `verify_db` 1245회(2026-10-10) vs 감사일 추정치 1255회. 운영 데이터 갱신을 하지 않았으므로 공백인지 단순 미동기화인지 단정하지 않는다. 다음 동기화 1회로 해소될 가능성이 크다.
- (가능성 높음) 연금복권 번들鮮度: `data/pension720_stats.json`이 2026-05-22 기준이다. `refresh_official_data` 수동 갱신 배선은 있으나 번들 자체의 자동 검증·경고 문구는 이번 감사에서 확인하지 못했다. 오동작이 아니라鮮度 안내 공백으로 본다.
- (가설 — 검증 필요) `start_sync` 중복 호출 침묵: 실행 중 재호출이 `return`만 하고 별도 안내가 없다. 진행 표시는 설정 페이지에 있으나, 사용자가 버튼을 눌러도 반응이 없어 보인다. 재현·UX 판정이 필요해 이슈로 올리지 않는다.
- (가설 — 검증 필요) 구 `_apply_sync_records` 예비 경로: `dbApplied` falsy 때만 도달한다. 현재 `run()`은 항상 `dbApplied=True`를 세팅하므로 사실상 데드 경로에 가깝다. 삭제 대상인지 유지 대상인지(워커 미사용 호출자 대비) 결정이 필요하다.

## 6. Documentation Mismatches

- `AGENTS.md`·`CLAUDE.md`·`GEMINI.md` 없음: 작업 지시와 달리 리포지터리에 세 파일이 모두 없다. 무시 규칙([.gitignore](/C:/twbeatles-repos/klotto-generator/.gitignore:61-65))으로 의도적 제외로 보이며, 문서-코드 불일치라기보다 지시-현실 불일치다. 개발 규칙은 `README`·`ruff.toml`·`pyrightconfig.json`·`requirements*.txt`·`spec`이 대신한다.
- `README`의 빠른 시작·선택 패키지·QR·엑셀 안내는 구현과 일치한다. `scripts/refresh_lotto_data.py`·`update_lotto.bat`·`scripts/fetch_pension720_stats.py`는 README 본문에 별도 절이 없고, `scripts/export_to_excel.py`의 openpyxl 필요 조건은 데이터 페이지 경고 문구로 보완된다. 기능 차단이 아니라 문서 공백으로 본다.
- `requirements.txt`에 선택 패키지(`opencv`·`pyzbar`·`openpyxl`)가 필수처럼 합쳐져 있다. 코드는 부재 시 graceful degrade를 구현했으나, 문서(`requirements-optional.txt` 분리)와 설치 파일이 어긋나 있다. 저사양·오프라인 설치에서 불필요한 설치를 유발할 수 있다.
  (2026-12-20 정정: 현 HEAD의 `requirements.txt`는 필수 4종과 선택 4종이 이미 분리되어 있고 `qrcode`·`pyzbar`·`openpyxl` 호출부는 graceful degrade하므로, 위 서술은 구판 잔재로 정정한다. `numpy`는 코드에서 직접 import하지 않으며 `requests`는 스크립트에서만 사용한다.)
- 리포 루트의 `lotto_history_20260204_132356.xlsx`(약 85MB)가 `.gitignore` 예외(`!lotto_history_20260204_132356.xlsx`)로 커밋되어 있다. 코드 오류는 아니나 대용량 바이너리 커밋은 클론·백업 비용을 키운다.

## 7. Recommended Fix Plan

### Phase 1 — Immediate (예상 난이도: 소, 의존 없음)

- ISSUE-001: `window`·`data` 진입점부터 `save()` 반환 확인 + 실패 토스트. `import_backup_payload` 요약에 `saved` 포함. ISSUE-003의 fail-open 수정과 함께 하면 락 경합 통지까지 한 번에 닫힌다.
- ISSUE-003: `acquire_app_lock` 예외 시 fail-open 제거 + `aboutToQuit → release_app_lock` 연결. 단독 수정 가능.

### Phase 2 — Stability (예상 난이도: 중, Phase 1 이후)

- ISSUE-002: 종료 지연 모달 + 워커 부모·`deleteLater` 정리. `TaskThread`·`CameraWorker` 종료와 함께 묶어 테스트한다.
- ISSUE-004: `new_targets` 1회 상한 + 이월 표시. 동기화 진행률 UI와 함께 수정한다.
- ISSUE-005: 번들 DB 원자 복사 + 복사 후 스키마 검증. 최초 실행 경로라 Phase 1과 독립적이나, 실패 통지(Phase 1)가 있으면 오류 노출이 깔끔해진다.

### Phase 3 — Structural (예상 난이도: 중~대)

- 전역 `save()` 규약 통일(반환 무시 금지 린트 또는 중앙 `save_or_notify` 헬퍼).
- `requirements.txt` 필수/선택 분리 복원(문서와 설치의 일치).
- 대용량 엑셀 아티팩트의 Git LFS·릴리스 첨부 이전 검토(저장소 다이어트).
- 데드 예비 경로(`_apply_sync_records` 직접 호출) 유지·삭제 결정.

실제 제품 코드는 수정하지 않았다.

## 8. Test Recommendations

- 단위: 락 선점·읽기 전용 경로에서 `save()` 실패 + `last_save_error` + UI 통지 경로, 동일 백업 2회 merge 수량 불변(이미 존재 — 유지), `new_targets` 상한, 시계 점프 주입 시 계획 상한, 번들 복사 후 스키마 가독성.
- 통합: 백업 가져오기→스냅샷→복원 왕복, 손상·비-dict 상태 시작 시 원본 보존 + 고지, 부분 DB 주입 시 시작·동기화 오류 메시지, 저장 실패 시 성공 메시지 미노출.
- E2E: (offscreen) 최초 전체 동기화 후 `missing['all']` 비어 있음, 가져오기 후 당첨 확인·백테스트 오염 없음.
- 동시성: 동기화 실행 중 종료·실행 중 재시작 거부·저장 경합 2-프로세스(가드는 단위 테스트로, 경합 통지는 통합 테스트로).
- 플랫폼별: 번들 실행에서 `scripts.export_to_excel` import·한글 경로 저장, Windows 락 stale(절전·크래시) 복구.
- 기존 강점 유지: `test_main_guard` 2건, merge 멱등성, QR 스킵 보고, CSV 수식 이스케이프는 그대로 둔다.

## 9. Final Assessment

| 항목 | 평가 | 근거 |
|---|---|---|
| 기능 정확성 | 양호 | 핵심 흐름 정상. merge 수량·allowlist·prefs 롤백 등 직전 결함은 코드+회귀 테스트로 해소 확인. |
| 런타임 안정성 | 조건부 양호 | 프리즈 해소 확인. 종료 타임아웃 강행·락 fail-open 잔존. |
| 데이터 무결성 | 양호 | 원자 저장·op별 DB 커밋·손상 보존이 촘촘. 조용한 저장 유실 통지 없음이 유일한 Medium. |
| 오류 복구 | 양호 | 재시도·폴백·손상 보존·실패 상태 분기 갖춤. 미반영분은 다음 동기화에서 재수집. |
| 호환성 | 조건부 양호 | UTF-8·원자 저장·경로 처리 양호. 번들·macOS/Linux·실측은 미실시. |
| 테스트 신뢰도 | 높음 | 94 passed + ruff + pyright + UTF-8 전부 녹색. 동시성·종료 타이밍은 미커버. |

**먼저 수정할 문제 3개:**

1. ISSUE-001 저장 실패 통지 없음 (Medium, Confirmed) — 성공 메시지 후 유실이라는 최악의 UX를 막는다.
2. ISSUE-002 종료 타임아웃 강행 (Medium, Likely) — 크래시성 종료를 모달 대기로 바꾼다.
3. ISSUE-003 앱 락 fail-open·미해제 (Low, Confirmed) — 1·2번과 묶어 중복 실행면을 닫는다.

## 10. Remediation 적용 기록 (2026-12-20)

위 5건과 §6 정정 1건을 작업트리에 적용했다(커밋 없음, uncommitted 상태로 유지).
상세 측정·전환 분석은 [PERF_REPORT.md](/C:/twbeatles-repos/klotto-generator/PERF_REPORT.md)를 참조한다.

- ISSUE-001: `save_store_or_notify` 헬퍼(`window.py`) + 가져오기·되돌리기·동기화 완료·
  동기화 실패·테마·헬스·종료 8개 진입점 통지. 요약 dict 계약 유지를 위해
  `import_backup_payload` 반환 키는 변경하지 않고 `last_save_error`로 분기한다.
- ISSUE-002: `_join_or_terminate` 도입. 15초/5초 대기 만료 시 `terminate()` 후
  재대기로 실행 중 파괴를 방지한다(DB는 짧은 트랜잭션 단위라 재수집 가능).
- ISSUE-003: 예외 시 fail-closed + `aboutToQuit → release_app_lock` 연결 +
  시작 거부 문구 정정(이미 실행 중·락 생성 실패 구분 표기).
- ISSUE-004: `MAX_SYNC_NEW_DRAWS_PER_RUN`(60) 상한 + `remainingDraws`를
  plan·summary·로그에 전파. 오래된 회차부터 가져가고 나머지는 다음 실행으로 이월한다.
- ISSUE-005: `copy_bundled_db` 원자 복사(tmp+검증+`os.replace`) + 부분 파일 정리.
  검증 과정에서 `sqlite3` with 블록이 커넥션을 닫지 않아 Windows 잠금이 남는 것을
  확인하고 명시적 `close()`로 수정했다.
- 병목: `sample_with_constraints` 집합 조회 전환. dominant 테스트 8.88초 →
  8.02~8.16초(약 8~9%). 포팅(rust/go/java)은 이득 상한(약 21%) 대비 비용이
  크다고 판단해 보류했다.
- 검증: `pytest` **102 passed**, `ruff` 통과, `pyright` 0 errors,
  `check_utf8.py` 108 files 통과. 신규 테스트 8건(락·DB복사 2·동기화 상한·
  저장 상태 노출·강제 종료 fallback·표본 제약·저장 실패).
- §6 `requirements.txt` 서술을 정정했다(분리 정상, 요구사항-코드 일치).
- 후속 점검(같은 날): `start_sync` 중복 호출 침묵 → 상태바 안내로 수정.
  `remainingDraws` 요약·로그 전달 → 설정 로그 문구에 "남은 N개" 표기 추가.
  연금복권 번들 메시지에 커버리지(최근 회차·날짜) 표기 추가.
  신규 테스트 2건 → 총 **104 passed**, ruff·pyright·UTF-8 녹색 유지.
- 병렬 작업 병합(같은 날): 푸시 시점에 원격 `ba563d6`(웹 패리티 동기화·프록시·
  검증 + 당첨 데이터 1251회 갱신)이 올라와 있어 `git pull --no-rebase`로 병합했다.
  `start_background_sync`는 원격이 검증 용도로 갱신한 버전이 있어 삭제 대신 유지했고,
  `_finalize_sync`에 잔여·충돌 문구를 모두 살렸다. 원격 테스트의 pyright 오류 3건은
  단언 의미를 그대로 좁혀 수정했다. 병합 후 **129 passed**, 전 게이트 녹색.
  병합 커밋 `8f8990c`를 `origin/main`에 푸시했고, PyInstaller 번들
  (`dist/LottoPensionPro_v30.exe`, 29.4MB)을 같은 날 리빌드했다.
