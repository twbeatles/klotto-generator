# Performance Report — klotto-generator (병목 조사·전환 분석·최적화)

- 측정 일시: 2026-12-20 (UTC), 기준 커밋 `40cd89d` + 본 보고서용 작업트리 수정
- 원칙: 언어 전환 없이 Python 내에서만 개선한다. 운영 데이터 변경 없음.
- 방법: fast-anything 스킬 절차(inspect → doctor → scan → context → plan) +
  CodeGraph 호출관계 교차 분석 + `pytest --durations` A/B 측정.
- 실행 백엔드 특이사항: MCP 내장 워커가 win32-arm64를 지원하지 않아
  (`Missing native worker for win32-arm64`), 전역 npm 설치본의 동봉 워커
  (`@el4cteo/fast-anything-win32-arm64`)로 CLI 스캔을 수행했다.
  스킬의 분석 절차 자체는 동일하게 따랐다.

## 1. 프로파일링 결과

### 세션 `mxvmiqgo-ff61831391` (replay, `pytest tests/test_strategy_engine.py`, 13.1초)

| 순위 | 함수 | 자가 시간 | 비중 | 종류 |
|---|---|---|---|---|
| 1 | `StrategyEngine.sample_with_constraints` ([engine.py](/C:/twbeatles-repos/klotto-generator/klotto/core/strategy/engine.py:723)) | 7.13s | 26.5% | loop 내 선형 탐색 (750행) |
| 2 | `xorshift32.<locals>.next_value` ([utils.py](/C:/twbeatles-repos/klotto-generator/klotto/core/strategy/utils.py:30)) | 0.83s | 3.1% | hot compute |
| 3 | `create_filter_evaluator.<locals>.evaluate` ([strategy_filters.py](/C:/twbeatles-repos/klotto-generator/klotto/core/strategy_filters.py:123)) | 0.48s | 1.8% | hot compute |
| 4 | `StrategyEngine.score_set_candidate` ([engine.py](/C:/twbeatles-repos/klotto-generator/klotto/core/strategy/engine.py:942)) | 0.37s | 1.4% | hot compute |

- 가장 느린 테스트: `test_auto_strategy_reports_adaptive_diagnostics` 13.3초
  (스위트 전체의 99%). 적응형 전략 평가가 시뮬레이션 볼륨을 주도한다.
- 호출자(CodeGraph 교차 확인): `sample_with_constraints` ← `simulate_weights`
  (6.92s) ← `recommend_from_simulation` (1.03s) ← 적응형 평가 루프.
  즉 호출량이 비용을 결정하고, 함수 자체보다 호출 횟수가 지배적이다.

## 2. 전환(포트) 이득 분석

`fast_plan` 비교 결과 1순위는 **algorithm/python**(현재 언어 내 알고리즘 수정),
포트는 rust·go·java가 가능, cpp는 `clang++` 부재로 불가였다.

- 핫스팟 비중 26.5%를 포트로 5배 빠르게 해도 해당 워크로드 전체 이득은
  약 21%가 상한이다. 실측 A/B(§3)는 Python 내 수정만으로 약 8~9%를 달성해,
  포트 예상 이득의 절반 가까운 효과를 경계 복사·배포 복잡도 없이 얻었다.
- 포트의 숨은 비용: QThread/PySide 경계 복사, PyInstaller 번들 규칙 추가,
  RNG 스트림 동등성 재검증, Windows arm64 툴체인 유지. 8초짜리 배치성
  워크로드(버튼 클릭 후 백그라운드 실행)에겐 과도하다.
- 결론: 포트는 보류한다. 사용자가 지시한 "언어 전환 없이 개선"과 일치한다.

## 3. 적용한 최적화

`sample_with_constraints`의 750행 `number not in fixed_unique`에서
`fixed_unique`(정렬 리스트, 최대 6원소)에 대한 선형 탐색을 집합 조회로 교체했다.

```python
fixed_set = {int(number) for number in (fixed or []) if 1 <= int(number) <= 45}
fixed_unique = sorted(fixed_set)
...
if number not in exclude_set and number not in fixed_set
```

- RNG 호출 순서·가중치·선택 확률 분포가 완전히 동일하다
  (난수 소비 지점을 건드리지 않음). 동작 동등성은 기존 재현 테스트 +
  신규 `test_sample_with_constraints_respects_fixed_and_exclude`로 보장한다.
- A/B 측정 (`test_auto_strategy_reports_adaptive_diagnostics`, 동일 머신):
  수정 전 8.88초 → 수정 후 8.02 / 8.10 / 8.16초. 약 0.7~0.9초 단축(약 8~9%).
  단일 워크로드·소수 반복 비교이므로 엄밀한 구간 추정이 아니라 참고치로 본다.

## 4. 적용하지 않은 후보와 이유

- 적응형 평가 루프의 엔진 재구축 제거: 회차별 `StrategyEngine(history)`는
  미래 데이터 차단이라는 의미론이라 들어내면 결과가 달라진다. 기각.
- 누적 가중치 + 이분 탐색: 호출당 풀이 45개 이하라 이득이 미미하고,
  가독성을 해친다. 기각.
- `xorshift32.next_value` 마이크로 최적화(3.1%): 호출 규약 변경 없이
  얻을 폭이 작다. 보류.
- 남은 지배 비용은 시뮬레이션 볼륨 자체(평가용 1200~2400회 × 최대 30회차)다.
  다음 단계는 볼륨 축소(진단용 simulationCount 하향·엔진 재사용하되
  의미론 유지)이며, 정확도·재현성 검토가 필요해 이번에는 손대지 않았다.

## 5. 검증

- `pytest -q`: **104 passed** (신규 10건 포함: 락 fail-closed, DB 원자 복사 2건,
  동기화 상한, 저장 실패 상태 노출, 강제 종료 fallback, 표본 제약,
  중복 실행 안내, 잔여 회차 표시, 저장 실패 단위).
  이후 원격 병렬 작업(`ba563d6`) 병합 뒤에는 **129 passed**로 전 게이트 녹색을 유지한다.
- `ruff check`: 통과. `pyright`: 0 errors. `scripts/check_utf8.py`: 108 files 통과.
- 제품 코드 수정 외에 운영 데이터·네트워크·패키지 설치는 수행하지 않았다.
