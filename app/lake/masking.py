"""개인정보 마스킹. 색인 전에 지워서 검색·답변 어디에도 원문이 남지 않게 한다. (Day029)

창업 상담 기록에는 연락처뿐 아니라 환불 계좌·주민등록번호처럼 계약 확인용 메모가 딸려 들어간다.
점포는 'SH-1001' 같은 사내 매물ID로만 부른다.

주의: 경계를 `\\b` 로 잡으면 안 된다. 파이썬 정규식에서 한글은 '단어 문자'라서
'880512-2345678은' 처럼 숫자 바로 뒤에 조사가 붙으면 `\\b` 가 성립하지 않아 마스킹이 통째로 빠진다.
그래서 '앞뒤에 숫자가 없음'(?<!\\d)(?!\\d) 으로 경계를 잡는다.
"""
from __future__ import annotations

import re

PATTERNS = [
    ("주민등록번호", re.compile(r"(?<!\d)\d{6}-[1-4]\d{6}(?!\d)"), "******-*******"),
    ("계좌번호", re.compile(r"(?<!\d)\d{3}-\d{2}-\d{6}(?!\d)"), "***-**-******"),
    ("휴대전화", re.compile(r"(?<!\d)01[016789]-\d{3,4}-\d{4}(?!\d)"), "010-****-****"),
    ("이메일", re.compile(r"[\w.+-]+@[\w-]+\.[A-Za-z][\w.]*"), "***@***"),
    ("차량번호", re.compile(r"(?<![\w-])\d{2,3}[가-힣]\s?\d{4}(?!\d)"), "[차량번호]"),
]


def mask_pii(text: str) -> tuple[str, dict[str, int]]:
    counts: dict[str, int] = {}
    for name, pat, repl in PATTERNS:
        text, n = pat.subn(repl, text)
        if n:
            counts[name] = n
    return text, counts
