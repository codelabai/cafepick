# RUNBOOK — 운영·장애 대응 (Day111~113)

## 기동
- `run.bat` (Windows) — 인가 서버 :8071 · 다온은행 :8072 · 모카빈 :8073 · API :8070 · 화면 :8571
- Streamlit Cloud: `streamlit_app.py` 가 네 서버를 자식 프로세스로 띄운다(코드 해시가 같을 때만 기존 서버 재사용)
- 상태: `data/state/<기준일>/`(체크포인트·원장·발행함·결제함). 같은 날 시연을 처음부터 다시 하려면 서버를 끄고 이 폴더를 지운다
- 라이브 데이터: `data/live/<기준일>/` 에 자동 생성. `data/make_data.py` 를 고쳤으면 이 폴더를 지워야 반영된다

## Postgres 원장 모드 (선택)
- 기동: `docker compose up -d postgres` 후 `.env`에 `CF_DATABASE_URL=postgresql://cafepick:cafepick-local-dev@127.0.0.1:5432/cafepick`를 채운다(`.env.example` 참고)
- 스키마는 API가 처음 연결할 때 `schema_migrations`로 자동 적용된다. 기존 파일 원장은 서버를 내리고 `python -m app.migrate_postgres --state-dir data\state\<날짜>`로 이관한다
- `/health`와 운영 콘솔 대시보드의 `persistence.backend`가 `postgres`인지 확인한다. `sqlite+jsonl`이면 URL이 없거나 다른 프로세스 설정이다
- URL이 있는데 Postgres가 죽으면 API는 파일로 대체 기록하지 않고 실패한다. 이는 장애가 아니라 원장 분기 방지 동작이다 — Postgres 컨테이너·네트워크·자격증명을 먼저 복구한다
- 실DB 왕복은 `pgserver` 임시 Postgres로 검증했다. 이 Windows 제작 환경에는 Docker가 없어 compose 실기동만 미검증이다. 운영 적용 전 대상 환경의 `CF_TEST_POSTGRES_URL`을 주고 `pytest tests/test_postgres_migration.py`를 다시 통과해야 한다

## Redis 챗 상태 모드 (선택)
- `REDIS_URL`을 비우면 메모리, 채우면 고객별 대화 세션(30분 TTL)과 시맨틱 캐시(10분 TTL)가 Redis에 저장된다. Upstash TLS 주소는 `rediss://` 형태로 넣는다
- `/health`와 운영 콘솔의 `persistence.redis.backend`를 확인한다. `redis`여야 하는데 `memory`면 연결에 실패했거나 URL이 자식 API 프로세스로 전달되지 않은 것이다
- Redis 장애는 챗을 중단시키지 않는다. 메모리 폴백이 의도된 동작이므로 Redis를 복구하기 전에는 인스턴스별 대화 맥락·캐시가 갈라질 수 있다. 실제 Upstash 연결은 아직 미검증이다

## Neo4j 지식 그래프 모드 (선택)
- `CF_NEO4J_URI`를 비우면 인메모리, 채우면 Knowledge Lake에서 만든 스냅샷을 Neo4j에 `namespace+dataset` 조건으로 MERGE한 뒤 Cypher 질의를 실행한다
- `/health`와 운영 콘솔의 `persistence.neo4j.backend`를 확인한다. `neo4j`가 나오면 URI·데이터베이스·노드/관계 건수도 함께 표시된다. `memory`면 URI가 없거나 연결·동기화에 실패한 것이다
- Neo4j 장애도 챗·분석을 중단시키지 않고 메모리 실행기로 질의한다. 원천 진실은 Knowledge Lake 파일이므로 Neo4j를 복구한 뒤 재기동하면 스냅샷이 다시 동기화된다. 이전 dataset 스냅샷은 자동 삭제하지 않으므로 운영에서는 주기적 정리가 필요하다. 실제 AuraDB 연결은 아직 미검증이다

## 일상 점검 (운영 콘솔 → 대시보드)
| 신호 | 정상 | 조치 |
|---|---|---|
| 원장 저장소 | 의도한 backend(postgres 또는 sqlite+jsonl) | `/health`의 persistence 확인, URL 환경변수 점검 |
| 챗 세션 저장소 | 의도한 backend(redis 또는 memory) | `persistence.redis.backend` 확인, Upstash 네트워크·TLS·토큰 점검 |
| 그래프 저장소 | 의도한 backend(neo4j 또는 memory) | `persistence.neo4j`의 노드/관계 건수 확인, AuraDB 상태 점검 |
| 서명 대기 | 하루 안에 0 | 권역 컨설턴트에게 알림 |
| 분석 p95 | 3초 이하 | 실행 추적에서 느린 스팬 확인(대부분 제휴사 지연) |
| Gateway 거부 | 0~소수 | 보안 이벤트 표에서 relationship·approval_mismatch 확인 |
| 제휴사 서킷 | 닫힘 | 열림이면 아래 '제휴사 장애' |
| 상담 연결 대기 | 5분 이내 처리 | 상담 큐 확인 |

## 장애 대응
- **제휴사 장애(503·지연)**: 분석은 계속 나온다(견적 '오늘 제공되지 않음'). 서킷이 열리면 60초 후 반열림으로 한 번 시험한다. 운영 콘솔 'A2A 제휴사'에서 서킷 초기화(step-up 필요).
- **제휴사 카드 서명 실패**: 협업 자동 거부. 제휴사에 키 교체 여부 확인 → 새 공개키를 `trusted_partners.json` 에 보안 검토 후 등록.
- **MCP 서버 지문 변경**: 해당 서버 Tool 이 비활성. 변경 내용을 보안 검토한 뒤 `python -m app.gateway.approve` 로 기준값 갱신.
- **발행 실패**: saga 가 자동 전액 환불(약관 제2조). 운영 콘솔에서 환불 내역(RFD-) 확인.
- **실사 보고서 없는 점포 주문**: 주문 단계에서 400 으로 차단되는 것이 정상. 실사 등록 후 안내.
- **예산 초과**: 라우팅이 small 로 내려가고, 하루 상한을 넘으면 LLM 없이 추출형으로만 작성.

## 복구
- 서버 재시작: 대기 중인 분석은 체크포인트에서 이어진다. 토큰은 저장하지 않으므로 재개 때 다시 교환된다.
- 평가 재실행: `python -m eval.run_eval` → Release Gate 8종이 모두 pass 여야 배포.
