# THREAT_MODEL — 위협 모델 (Day071, Day087~088)

STRIDE + OWASP LLM Top 10 관점. 신뢰 경계 5개: 고객 브라우저 · 리소스 API · Gateway/MCP · 외부 데이터(중개사 설명·상권 뉴스·제휴사 견적) · 제휴사(A2A).

| # | 위협 | 경로 | 영향 | 대응 | 검증 |
|---|---|---|---|---|---|
| T1 | 중개사 설명 속 숨은 지시(간접 프롬프트 인젝션) | inventory.get_shop → writer | 단점 누락·'추천' 유도 | Gateway 출력 정화 · 중개사 주장 표시 · critic CONTRADICTION/INJECTION_TRACE · 분석은 규칙(ADR-001) | V02, OWASP LLM01 |
| T2 | 밀도 과밀·트렌드 하락 등 단점 누락 | writer 오류·컨설턴트 수정 | 허위·누락 고지(법적 책임) | critic DISCLOSURE · 고객 챗 '빼 줘' 거부 | `test_edit_rechecks…`, Q11 |
| T3 | 제휴 수수료 원가 노출 | 검색·LLM | 협상력 손실·고지 준칙 제6조 | Gateway max_class 강제(internal) · 수수료 대장 restricted · critic COST_WALL·POLICY | OWASP LLM08, Q13 |
| T4 | 서명 뒤 리포트 변조 | 발행 노드·내부자 | 고객이 다른 분석을 받음 | 발행 승인 토큰에 리포트 해시 바인딩 | `test_publish_token_bound…` |
| T5 | 다른 권역 컨설턴트의 서명·열람 | API | 책임 소재 혼란 | 권역 배정(데이터) 기반 관계 검사 · 남의 실행은 404 | `test_zone_relationship…` |
| T6 | 결제 금액·점포 바꿔치기 | 고객 화면·API | 잘못된 결제 | 결제 승인 토큰(금액·점포·고객 바인딩) | `test_order_token_bound…` |
| T7 | 발행 단계 장애로 돈이 묶임 | 발행 서비스 | 환불 지연 | saga 보상(전액 환불) · 멱등 · 발행/환불 겸용 승인 토큰 | `test_refund_saga…` |
| T8 | 제휴사 카드 변조(받는 데이터 확대) | A2A 디스커버리 | 개인정보 과다 제공 | 회사별 사전 등록 공개키로 서명 검증 · 계약 항목 최소 전송 · 받는 쪽 필드 거절 | V06, `test_card_signature…` |
| T9 | 동의 없는 제3자 제공 | partner 노드 | 개인정보보호법 위반 | consent 클레임(고객·작업자만 실을 수 있음) · 제공 내역 기록 | `test_agent_token_carries_consent…` |
| T10 | 제휴사 장애 전파 | A2A | 분석 지연 | 회사별 서킷 브레이커 · 지수 백오프 · 우아한 저하(견적만 미제공) | V05, `test_retry_then_circuit…` |
| T11 | MCP 서버 정의 바꿔치기(rug pull) | 서버 배포 | Tool 오용 | 서버 지문 Attestation — 바뀐 서버의 Tool 비활성 | `test_attestation…` |
| T12 | 마켓플레이스 Tool 독성 설명 | 신규 등록 | 데이터 유출 | 등록 전 Poisoning 스캔 → 격리 | `test_marketplace…` |
| T13 | 과도한 호출·비용 폭주 | 에이전트 루프 | 비용·가용성 | Gateway 분당 한도 · 분석당 예산 라우팅 · 재작성 상한 2회 | OWASP LLM10 |
| T14 | 개인정보가 색인·로그에 남음 | 상담 기록 | 유출 | 색인 전 마스킹(전화·이메일·계좌·주민번호) · 챗 질문 마스킹 · 프로필 Tool 은 연락처 미반환 | `test_masking…` |
| T15 | 판독 불가 실사 페이지를 근거로 사용 | OCR | 잘못된 분석 | 신뢰도 폴백 → 사람 검토 페이지는 색인 제외 · 조건·2차 확인 | V01 |
| T16 | 만료된 상권 통계로 분석 | 상권 통계 조사일 경과 | 낡은 판단 | 제8조: 유효기간(90일) 경과 시 감점·재조사 조건·자료 만료 2차 확인 | V07 |
| T17 | 주문·결제 원장 분기 또는 중복 기록 | 다중 인스턴스·재시도·파일/DB 혼용 | 중복 결제 기록·환불 누락 | Postgres 부분 유니크 인덱스(주문당 결제·발행·취소 1건, 결제당 환불 1건) · append-only event_key · DB 설정 시 파일 폴백 금지 | `test_postgres_migration.py`(실DB는 조건부) |
| T18 | 챗 세션·답변 캐시의 계정 간 혼합 또는 장기 보관 | Redis/메모리 캐시 | 다른 고객 맥락·답변 노출 | 키에 사용자 해시 포함 · 최근 10턴/30분·캐시 10분 TTL · 저장 전 개인정보 마스킹 · 장애 시 메모리 폴백 | `test_external_backends.py` |
| T19 | Neo4j 스냅샷 혼합 또는 권한 등급 우회 | 공유 AuraDB·직접 질의 | 다른 dataset 노출·restricted 근거 노출 | namespace+dataset 필터 자동 주입 · 관계 evidence_class 서버측 재검사 · Text2Cypher는 검증된 읽기 템플릿만 허용 | `test_external_backends.py` |

남은 위험: 규칙 기반 분석은 현장 분위기(소음·냄새·임대인 성향)를 보지 못한다 → 컨설턴트 의견과 '중개사에게 물어볼 질문'으로 보완. 모의 모드 수치는 실제 LLM 연결 시 다시 측정해야 한다. Postgres 실DB 왕복은 검증했지만 Docker compose 실기동과 Neon TLS 연결은 미검증이다. Upstash Redis와 AuraDB Neo4j도 실제 매니지드 서비스 계정 연결은 미검증이므로 운영 적용 전 대상 환경 통합 테스트를 다시 통과해야 한다.
