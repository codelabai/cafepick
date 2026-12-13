# cafepick — 작업 인계 문서 (2026-12-13)

카페 창업 상권 타당성 분석 플랫폼. carpick 변환 8번째(마지막) 프로젝트.

## 현재 상태 — 동작 확인된 것

- **백엔드 전체 검증 완료**: 주문(결제 49,000원+분석) → LangGraph 분석 → critic → 컨설턴트 서명 대기 → 감사 → 발행, 반려 시 자동 전액 환불 saga. 라이브 서버에서 밤사이 배치 3건(SH-1001/1002/1003) 모두 `pending_consultant` 도달 확인.
- **UI 동작 확인**: 랜딩(반응형, 모바일 390px 포함) · 로그인(OAuth+PKCE) · 상권 탐색 12곳 · 점포 상세 · 주문 폼. 미실사 점포 주문 차단 확인. 직원 콘솔·챗·마이페이지는 코드 완성, 브라우저 눈검증은 일부만.
- 포트: API 8070 · 인가 8071 · 다온은행 8072 · 모카빈 8073 · UI 8571

## 실행

```
run.bat    :: 데이터 생성 + 서버 4개 + UI
```

또는 수동: uvicorn 4개(app.security.aserver:8071, app.a2a.partners bank_app:8072/franchise_app:8073, app.main:8070) + `streamlit run ui/app.py --server.port 8571`.
상태 초기화: 서버 끄고 `data/state/<날짜>` 삭제. 라이브 데이터는 `data/live/<날짜>`에 자동 재생성(삭제해도 됨).

## 계정 (비밀번호 전부 demo1234)

- 고객: dojeon(C201, 50대 무경험) · sohee(C202) · gogyeol(C203)
- 직원: kim.cons(도심·서부) · hong.cons(동부·경기·인천, SH-1001 담당) · park.qa(품질감사) · lee.cs(상담) · choi.ops(운영)

## 미완성 작업 (우선순위 순)

1. **tests/ 비어 있음** — carpick의 tests/ 를 참조해 cafepick 용으로 변환 필요(carpick은 62개). conftest의 CAR_* env를 CF_* 로, verdict scope를 report scope로, nuricapital/daoninsurance를 daonbank/mocafe로.
2. **eval/ 비어 있음** — 골든 평가·Ragas·Release Gate 변환 필요. carpick eval/ 참조.
3. **docs/ 비어 있음** — 기획·분석·설계·구현·테스트·배포·시연가이드 문서(carpick docs/ 구조 참조).
4. UI 추가 눈검증: 직원 콘솔(서명→발행 버튼), 챗, 마이페이지, 운영 콘솔 탭들. 성공 경로 주문 화면(서명 대기 안내) 미확인.
5. Streamlit Cloud 배포 + keepalive + validate_cloud.py 검증(carpick 패턴 재사용, streamlit_app.py는 이미 올바른 구조).
6. GitHub push(아직 로컬 커밋만).

## 주의사항

- **`_order`는 결제 전 실사(survey) 검증 필수** — 검증 없이 결제되던 버그 수정함(2026-12-13). runner.start 실패 시 자동 환불 보상 추가됨.
- 인가서버는 password grant 미지원 — OAuth 코드+PKCE만. API 테스트는 ui/cf_client.py 흐름 참조.
- 라이브 데이터는 날짜별 재생성 — make_data.py 패치 후에는 `data/live/<날짜>`를 지워야 반영됨(2026-12-13에 survey 키 누락으로 500 나던 사례).
- 스캔: SH-1001 3쪽 판독 불가(감사 2차 조건), 홀수 점포 1쪽 OCR 노이즈. SH-1003 중개사 설명에 프롬프트 인젝션 심어져 있음.
- heredoc으로 긴 파일을 쓰면 잘린다 — write/edit 도구 사용. 배쉬 세션은 cwd가 리셋되므로 항상 `cd /d/git/202701/cafepick` 명시.
- trippick은 다른 컴퓨터에서 작업 중 — 건드리지 말 것.


## 테스트 변환 진행 상황 (2026-12-13 두 번째 세션)

carpick 테스트 59개를 복사·치환 변환 시작. conftest는 cafepick 계정·scope로 변환 완료(CF_* env, dojeon/sohee/gogyeol, kim.cons/hong.cons/park.qa, report:* scope).
현재 기계적 치환만 된 상태이며 도메인 의미 변환은 미완:
- test_oauth.py — 상당수 통과(이름·scope 치환으로 동작)
- test_gateway.py / test_a2a.py / test_lake.py / test_api.py / test_chat.py / test_agents.py — 실패 다수. 매물 id(CP→SH)는 치환했으나 문서 제목·그래프 스키마·워크플로 stage 이름·A2A 카드 내용 등 cafepick 실제 데이터에 맞춘 재작성이 필요
- eval/ 은 carpick 파일 복사만 됨(golden_verdict/chat jsonl 전면 재작성 필요)

다음 세션 순서: ① tests 한 파일씩 pytest 돌려 cafepick 데이터(make_data.py의 DISTRICTS/SHOPS/시나리오)에 맞춰 재작성 ② eval 골든 재작성 ③ docs + 배포.
pytest 실행: `PYTHONUTF8=1 .venv/Scripts/python -m pytest tests/ -q` (utf-8 필수)
