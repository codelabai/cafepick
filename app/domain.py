"""도메인 규칙 — 사용자·권역 관계·문서 분류·상권/점포 마스터. (Day033 권한, Day093 요구사항, Day102 역할 분리)

권한은 세 겹이다.
1) 문서 분류(Knowledge Lake): public(고객 공개) < internal(사내) < restricted(제한: 수수료 원가·상담 기록·감사)
   - 고객·문의 챗은 public 만. 분석 에이전트는 internal 까지(트렌드·감가 기준을 써야 하므로) — 원가는 절대 못 본다
   - 컨설턴트·상담원·운영은 internal, 품질감사는 restricted 까지
2) 관계: 컨설턴트는 자기 권역 상권의 분석만 서명한다(권역 배정은 데이터가 정한다). 고객은 자기 리포트·자기 정보만.
3) Tool scope(Gateway): 에이전트 토큰은 위임받은 scope 만. 발행(commerce:publish)·결제(commerce:deal)는 사람 승인 토큰에만 실린다.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from .config import settings

CLASS_RANK = {"public": 0, "internal": 1, "restricted": 2}
CLASS_LABEL = {"public": "고객 공개", "internal": "사내", "restricted": "제한"}
ROLE_LABEL = {"customer": "고객", "consultant": "창업 컨설턴트", "auditor": "품질감사", "counselor": "고객상담", "ops": "플랫폼 운영",
              "service": "분석 작업자"}


@dataclass(frozen=True)
class Principal:
    username: str
    name: str
    role: str                     # customer / consultant / auditor / counselor / ops / service
    customer_id: str = ""         # 고객 계정만
    scope: frozenset = field(default_factory=frozenset)

    @property
    def max_class(self) -> str:
        return {"customer": "public", "service": "public", "consultant": "internal", "counselor": "internal",
                "ops": "internal"}.get(self.role, "restricted")

    def can_read_class(self, cls: str) -> bool:
        return CLASS_RANK[cls] <= CLASS_RANK[self.max_class]

    @property
    def is_staff(self) -> bool:
        return self.role not in ("customer", "service")


def _load(data_dir: str) -> dict:
    from pathlib import Path
    root = Path(data_dir)
    return {"manifest": json.loads((root / "manifest.json").read_text(encoding="utf-8")),
            "profiles": json.loads((root / "raw" / "customers" / "profiles.json").read_text(encoding="utf-8")),
            "requests": json.loads((root / "raw" / "customers" / "requests.json").read_text(encoding="utf-8")),
            "shops": {r["id"]: r for r in json.loads((root / "raw" / "listings" / "shops.json").read_text(encoding="utf-8"))}}


_DATA_CACHE: dict = {}


def data() -> dict:
    """마스터 데이터를 읽는다. 파일이 바뀌면 다시 읽는다 — 회원가입·마이페이지의 프로필 저장이
    인가 서버 등 다른 프로세스에서 profiles.json 을 고치므로, 프로세스당 한 번만 읽는 캐시는
    가입 고객을 '없는 고객'으로 만든다(2026-12-15)."""
    root = settings.data_dir
    files = (root / "manifest.json", root / "raw" / "customers" / "profiles.json",
             root / "raw" / "customers" / "requests.json", root / "raw" / "listings" / "shops.json")
    sig = tuple(f.stat().st_mtime_ns for f in files)
    key = str(root)
    if _DATA_CACHE.get("key") != key or _DATA_CACHE.get("sig") != sig:
        _DATA_CACHE.update(key=key, sig=sig, data=_load(key))
    d = _DATA_CACHE["data"]
    from . import db                                   # Postgres 의 가입 고객 프로필을 파일 시드 위에 겹친다
    if db.enabled():
        extra = db.profiles()
        if extra:
            d = dict(d, profiles=d["profiles"] | extra)
    return d


def districts() -> dict[str, dict]:
    return data()["manifest"]["districts"]


def concepts() -> dict[str, list]:
    return data()["manifest"]["concepts"]


def shops() -> dict[str, dict]:
    return data()["shops"]


def customers() -> dict[str, dict]:
    return data()["profiles"]


def zone_consultant(zone: str) -> str:
    return data()["manifest"]["zones"].get(zone, "")


def consultant_of(shop_id: str) -> str:
    """점포의 담당 창업 컨설턴트 — 상권 권역 배정(데이터)이 관계의 원천이다."""
    s = shops().get(shop_id)
    if not s:
        return ""
    d = districts().get(s["district"], {})
    return zone_consultant(d.get("zone", ""))


def can_sign(p: Principal, shop_id: str) -> bool:
    return p.role == "consultant" and consultant_of(shop_id) == p.username


def can_view_run(p: Principal, run: dict) -> bool:
    if p.role == "customer":
        return run["customer_id"] == p.customer_id
    if p.role == "consultant":
        return consultant_of(run["shop_id"]) == p.username
    return p.role in ("auditor", "counselor", "ops")


# ---------------------------------------------------------------- 상권·식별자 (문서 그래프용 마스터)
BRANDS = ["모카빈", "카페온길", "브루잉스톤"]
SHOP_RE = re.compile(r"SH-\d{4}")
DISTRICT_RE = re.compile(r"DG-\d{3}")


def district_names() -> dict[str, str]:
    return {did: d["name"] for did, d in districts().items()}


def find_districts(text: str) -> list[str]:
    """글에 나온 상권을 코드로(이름으로 맞춘다)."""
    found = []
    for did, name in district_names().items():
        core = name.split()[0]          # '성수 카페거리' → '성수'
        if name in text or core in text:
            if did not in found:
                found.append(did)
    return found


def find_shops(text: str) -> list[str]:
    return list(dict.fromkeys(SHOP_RE.findall(text.upper())))


def find_brands(text: str) -> list[str]:
    return [b for b in BRANDS if b in text]


def josa(word: str, pair: tuple[str, str] = ("은", "는")) -> str:
    """받침이 있으면 앞 조사(은·이·을), 없으면 뒤 조사(는·가·를)."""
    ch = word[-1]
    if "가" <= ch <= "힣":
        return pair[0] if (ord(ch) - 0xAC00) % 28 else pair[1]
    return pair[0] if ch in "013678" else pair[1]          # 숫자는 읽는 소리(영·일·삼·육·칠·팔)로


def won(manwon: float) -> str:
    return f"{manwon:,.0f}만 원"
