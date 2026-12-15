# 커리큘럼 Day 매핑 — cafepick (최종 프로젝트 Day092~116)

「MCP 기반 Agentic AI」 커리큘럼의 어느 Day 에서 배운 것을 어디에 썼는지 정리합니다.

## 백엔드 · 인증 (Day002~022)

| Day | 배운 것 | cafepick 에서 | 파일 |
|---|---|---|---|
| Day002~008 | FastAPI·의존성 주입·문제 상세(RFC 7807) | 리소스 API 30+ 경로, 403+WWW-Authenticate | `app/main.py` |
| Day009~013 | OAuth 2.1·인가 코드·PKCE(S256)·OIDC·제한 | 인가 서버(:8071)·화면 서버 코드 교환·id_token 검증 · 입구 분리(고객 앱·임직원 콘솔 클라이언트 2개, 다른 입구 계정·토큰 거부) · 연속 5회 실패 5분 잠금 · 계정별 솔트(가입 계정 포함) · step-up 비밀번호 재입력 + 10분 토큰 · 로그인 감사 | `app/security/aserver.py` `ui/cf_client.py` |
| Day014 | PostgreSQL | 주문 실행·발행 리포트·결제/환불 원장의 Postgres 저장소, 버전형 스키마 마이그레이션·JSONL/SQLite 이관(벡터 색인은 메모리 유지) | `app/db.py` `app/agents/store.py` `app/mcp/ledger_store.py` `app/migrate_postgres.py` |
| Day015 | Redis | 고객별 멀티턴 대화 세션·시맨틱 답변 캐시를 TTL 키로 저장. `REDIS_URL`이 없거나 연결 실패면 같은 인터페이스의 메모리 모드 | `app/chat/state.py` `app/chat/service.py` |
| Day014~018 | JWT RS256·scope·최소 권한 | 고객/컨설턴트/감사/상담/운영 로그인 scope, audit:read·ops:admin step-up | `app/security/tokens.py` |
| Day019~022 | RFC 8693 토큰 교환·위임 | 고객→에이전트 OBO(서명·결제 scope 절대 상승 불가), 동의 클레임 | `app/security/aserver.py` |

## 지식·RAG (Day023~043)

| Day | 배운 것 | cafepick 에서 | 파일 |
|---|---|---|---|
| Day023~027 | 문서 파이프라인 | 3층(raw→clean→index), 7형식 파서(XLSX·스캔 OCR·HTML·MD·JSONL·HWPX·CSV) | `app/lake/` |
| Day028~032 | OCR·신뢰도 | 페이지별 신뢰도, 1차 미달 시 2차 폴백, 그래도 낮으면 색인 제외+검토 대장(SH-1001 3쪽) | `app/lake/parsers.py` |
| Day033~038 | 청킹·마스킹·분류 | 문단 분류, 전화·이메일·계좌·주민등록번호 마스킹, 3색 분류(고객 공개/직원 내부/원가 제한) | `app/lake/chunking.py` |
| Day039~043 | 하이브리드 검색·인용 검증 | BM25+벡터 RRF, 등급 사전 필터, 근거 번호-원문 대조 | `app/lake/index.py` |
| GraphRAG | 지식 그래프·Text2Cypher·Neo4j | 상권↔브랜드↔가맹본부·점포↔컨셉 그래프, 관계 속성(상권별 입점 수), 검증 층(스키마 밖 폐기), 템플릿 Text2Cypher. `CF_NEO4J_URI`가 있으면 Neo4j 스냅샷 동기화·질의, 없으면 인메모리 | `app/graph/` |

## 에이전트 (Day056~063)

| Day | 배운 것 | cafepick 에서 | 파일 |
|---|---|---|---|
| Day056~058 | LangGraph 상태·노드·체크포인트 | report 워크플로우, SqliteSaver, 재시작 후 재개 | `app/agents/report.py` |
| Day059~060 | 병렬 fan-out·집계 | surveyor·analyst·financier·partner 병렬 진단 → judge 집계 | 상동 |
| Day061 | Plan-and-Execute·재작성 루프 | plan → 실행 → writer⇄critic(최대 2회) | 상동 |
| Day062 | HITL interrupt/Command | 컨설턴트 서명·품질감사 2차 — 2개 interrupt | 상동 |
| Day063 | 에이전트 평가 패턴 | 에이전트 유형별 채점(step/plan/e2e/rubric) | `eval/run_eval.py` |

## MCP (Day064~071)

| Day | 배운 것 | cafepick 에서 | 파일 |
|---|---|---|---|
| Day064~067 | MCP 서버·클라이언트·프리미티브 | 서버 7종 22 Tools(읽기 전용 주석·structured output) | `app/mcp/servers.py` |
| Day068 | Gateway | 단일 관문: 인증·scope·권역 관계·승인 토큰·한도·감사 | `app/gateway/gateway.py` |
| Day069 | Tool 위험도·Attestation | 레지스트리(high-risk 발행·결제), 서버 지문 승인 | `app/gateway/registry.py` `approved_servers.json` |
| Day070 | Tool Poisoning | 마켓플레이스 Tool 독성 스캔(숨은 지시·데이터 수집) | `app/gateway/security.py` |
| Day071 | 위협 모델 | STRIDE+LINDDUN 16종 | `docs/governance/THREAT_MODEL.md` |

## A2A (Day072~080)

| Day | 배운 것 | cafepick 에서 | 파일 |
|---|---|---|---|
| Day072 | Agent Card | 다온은행·모카빈 카드(입출력 스키마·제공 항목 계약 DB-CAFEPICK-2027-02 / MC-CAFEPICK-2027-05) | `app/a2a/partners.py` |
| Day073 | 카드 서명·버전 협상 | ES256 JWS, 사전 등록 공개키, 프로토콜 협상 | `app/a2a/card.py` |
| Day074 | 전달 방식 | SSE 스트리밍·폴링·웹훅 3종 시연 | `app/a2a/delivery.py` |
| Day075 | 실패 처리 | 일시 오류만 재시도(지수 백오프), 회사별 서킷, 반려·발행 실패 환불 saga 보상 | `app/a2a/client.py` `app/agents/report.py` |
| Day076 | 평가 루브릭 | 협업 품질 루브릭(서명·최소 전송·격리) | `eval/run_eval.py` |
| Day077~078 | 통합·아키텍처 보고 | LangGraph+MCP+A2A+Gateway 통합, ADR | `docs/governance/ADR.md` |

## 운영·평가·보안 (Day081~091)

| Day | 배운 것 | cafepick 에서 | 파일 |
|---|---|---|---|
| Day081 | 에이전트 4종 평가 | step/plan/e2e/rubric 채점 | `eval/run_eval.py` |
| Day082 | 주석·Fleiss κ | 평가자 3명 9문항 κ 0.648 | `eval/calibration.json` |
| Day083 | judge 편향 보정 | pairwise 보정 정확도 0.333→1.0 | 상동 |
| Day084 | 시뮬레이션 | 챗 168건(거부 정책 포함) | 상동 |
| Day085~086 | 실행 추적·OTel | 노드·Tool·LLM·A2A 스팬 트리, GenAI 의미 규칙 | `app/ops/tracing.py` |
| Day087 | OWASP LLM Top 10 | 10개 시나리오 방어 시험 | `eval/run_eval.py` |
| Day088 | 샌드박스 | 외부 입력 정화(중개사 설명·상권 뉴스), 출력 스크립트 제거 | `app/gateway/security.py` |
| Day089~090 | FinOps·캐시 | 건당 비용 원장·모델 라우팅·챗 시맨틱 캐시(Redis/메모리)·Batch 절감 추정 | `app/ops/ledger.py` `app/chat/state.py` |
| Day091 | Release Gate | 8개 관문 자동 측정·체크리스트 생성 | `eval/run_eval.py` |

## 단순화 (정직하게)

- MCP 서버는 프로세스 내 호출(전송 계층 생략). Gateway·레지스트리·정화는 실제와 같음
- Postgres는 주문·리포트 원장에만 적용했다. pgvector 통합은 하지 않고 검색 벡터는 프로세스 메모리 색인을 유지한다
- Redis는 대화 세션·시맨틱 캐시에만 적용했다(요청 제한·체크포인트는 아직 인메모리/SQLite). Neo4j는 파생 지식 그래프의 읽기 스냅샷이며 원천 문서는 여전히 Knowledge Lake 파일이다
- LLM 은 모의 추출형. 사실·숫자는 어차피 Tool 결과라 품질 측정은 유효하나 문장력 평가는 아님
- 결제·발행·알림은 모의 외부 시스템(saga·보상 로직은 실제와 같음)
