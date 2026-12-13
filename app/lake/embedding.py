"""임베딩. (Day030 임베딩 모델 비교)

기본값은 API 키 없이 동작하는 '해시 임베딩'이다. 토큰을 해시로 768차원에 흩뿌려 정규화한다.
의미를 이해하지는 못하지만 결과가 항상 같아 실습·테스트·평가가 흔들리지 않는다.
실제 서비스에서는 embed() 를 가진 클래스만 바꿔 끼우면 된다(인터페이스 동일).

비교용 변형(eval/compare.py):
- word   : 어절만
- bigram : 어절 + 한글 2-gram — 조사 문제를 보완한다
- synonym: bigram + 증권 동의어 — '자사주'와 '자기주식', '증자'와 '신주 발행'을 가깝게 만든다(운영 기본값)
"""
from __future__ import annotations

import hashlib
import math

from .textutil import tokens, words

SYNONYMS = {
    "hbm": "memory", "메모리": "memory", "d램": "memory", "반도체": "memory",
    "실적": "earnings", "영업이익": "earnings", "매출": "earnings", "이익률": "earnings",
    "목표주가": "target", "투자의견": "target", "목표가": "target",
    "증자": "dilution", "유상증자": "dilution", "신주": "dilution", "희석": "dilution",
    "리튬": "battery", "2차전지": "battery", "전기차": "battery", "배터리": "battery", "lfp": "battery",
    "임상": "clinical", "학회": "clinical", "치료제": "clinical", "바이오": "clinical",
    "자사주": "buyback", "자기주식": "buyback", "주주환원": "buyback", "배당": "buyback",
    "수주": "order", "공급계약": "order", "계약": "order", "수주잔고": "order",
    "환율": "fx", "원/달러": "fx", "달러": "fx",
    "위험": "risk", "리스크": "risk", "변동성": "risk", "우려": "risk",
    "자율주행": "mobility", "셔틀": "mobility",
    "곡물": "cost", "원가": "cost", "원재료": "cost",
}


class HashEmbedder:
    def __init__(self, mode: str = "synonym", dim: int = 768):
        self.mode, self.dim = mode, dim
        self.name = f"hash-{mode}-{dim} (mock)"

    def _idx(self, tok: str) -> tuple[int, float]:
        h = hashlib.md5(tok.encode("utf-8")).digest()
        return int.from_bytes(h[:4], "little") % self.dim, (1.0 if h[4] % 2 else -1.0)

    def embed(self, text: str) -> list[float]:
        toks = words(text) if self.mode == "word" else tokens(text)
        if self.mode == "synonym":
            low = text.lower()
            toks += [f"@{v}" for k, v in SYNONYMS.items() if k in low]
        vec = [0.0] * self.dim
        for t in toks:
            i, sign = self._idx(t)
            vec[i] += sign * (0.5 if t.startswith("#") else 1.0)
        norm = math.sqrt(sum(x * x for x in vec)) or 1.0
        return [x / norm for x in vec]


def cosine(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b))
