"""Text2Cypher + 읽기 전용 Cypher 부분집합 실행기. (Day037 GraphRAG 2, Day005 과도한 권한 방지)

흐름: 질문 → 의도 분류 → Cypher 템플릿 선택(+매개변수) → 안전 검사 → 실행 → 행마다 근거 청크 id

- 템플릿 방식은 가장 안전한 Text2Cypher 다. LLM 이 Cypher 를 자유 생성하게 하더라도
  validate() 를 반드시 통과해야 실행된다(쓰기 절 금지, 스키마 밖 라벨·관계 금지, LIMIT 필수).
- 실행기는 MATCH 경로 · WHERE(비교, AND, NOT 경로) · RETURN · ORDER BY · LIMIT 만 지원하는
  교육용 부분집합이다. 문법은 표준 Cypher 라서 같은 질의를 Neo4j 에 그대로 보낼 수 있다.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from ..domain import CLASS_RANK, find_brands, find_districts, find_shops
from .schema import LABELS, REL_TYPES
from .store import KnowledgeGraph

# ---------------------------------------------------------------- 템플릿
TEMPLATES = {
    "shop_concept": ("MATCH (s:Shop {id: $sid})-[:FITS]->(c:Concept) "
                     "RETURN s.id, c.name LIMIT 10"),
    "concept_shops": ("MATCH (c:Concept {name: $concept})<-[:FITS]-(s:Shop)-[:IN_DISTRICT]->(d:District) "
                      "RETURN c.name, s.id, d.name, s.rent ORDER BY s.rent LIMIT 20"),
    "district_brands": ("MATCH (d:District {id: $did})-[r:HAS_BRAND]->(b:Brand) "
                        "RETURN d.name, b.name, r.stores_in ORDER BY b.name LIMIT 20"),
    "brand_franchisor": ("MATCH (b:Brand {name: $brand})-[:OWNED_BY]->(f:Franchisor) "
                         "RETURN b.name, f.name, f.close_rate, f.stores LIMIT 10"),
    "low_close_brands": ("MATCH (b:Brand)-[:OWNED_BY]->(f:Franchisor) WHERE f.close_rate < 8 "
                         "RETURN b.name, f.name, f.close_rate ORDER BY f.close_rate LIMIT 20"),
    "district_franchise_risk": ("MATCH (d:District {id: $did})-[:HAS_BRAND]->(b:Brand)-[:OWNED_BY]->(f:Franchisor) "
                                "RETURN d.name, b.name, f.name, f.close_rate ORDER BY f.close_rate LIMIT 20"),
    "district_shops": ("MATCH (d:District {id: $did})<-[:IN_DISTRICT]-(s:Shop) "
                       "RETURN d.name, s.id, s.rent, s.pyeong ORDER BY s.rent LIMIT 20"),
}


def text2cypher(question: str) -> list[tuple[str, str, dict]]:
    """질문 → [(의도, Cypher, 매개변수), ...]. 해당하는 의도가 없으면 빈 목록(→ 일반 검색으로 진행)."""
    q = question.replace(" ", "")
    sids, dids, brands = find_shops(question), find_districts(question), find_brands(question)
    concepts = [c for c in ("테이크아웃", "브런치", "디저트", "스페셜티") if c in question]
    concept_name = {"브런치": "브런치 카페", "디저트": "디저트 카페", "스페셜티": "스페셜티 바"}.get(concepts[0], concepts[0]) if concepts else ""

    if brands and re.search(r"폐점|가맹본부|본부|정보공개서|로열티|가맹비", q):
        return [("brand_franchisor", TEMPLATES["brand_franchisor"], {"brand": brands[0]})]
    if re.search(r"폐점률|폐점", q) and re.search(r"낮은|적은|안전한|낮은", q) and re.search(r"프랜차이즈|브랜드|가맹", q):
        return [("low_close_brands", TEMPLATES["low_close_brands"], {})]
    if dids and re.search(r"프랜차이즈|브랜드|가맹", q) and re.search(r"폐점|위험|리스크", q):
        return [("district_franchise_risk", TEMPLATES["district_franchise_risk"], {"did": dids[0]})]
    if dids and re.search(r"프랜차이즈|브랜드|가맹점", q):
        return [("district_brands", TEMPLATES["district_brands"], {"did": dids[0]})]
    if sids and re.search(r"컨셉|어울리는|맞는", q):
        return [("shop_concept", TEMPLATES["shop_concept"], {"sid": sids[0]})]
    if concepts and re.search(r"점포|매물|어디|있어|있나", q):
        return [("concept_shops", TEMPLATES["concept_shops"], {"concept": concept_name})]
    if dids and re.search(r"점포|매물|월세", q):
        return [("district_shops", TEMPLATES["district_shops"], {"did": dids[0]})]
    return []


# ---------------------------------------------------------------- 안전 검사
WRITE = re.compile(r"\b(CREATE|MERGE|DELETE|DETACH|SET|REMOVE|DROP|LOAD\s+CSV|CALL|FOREACH)\b", re.I)


def validate(q: str, max_limit: int = 50) -> list[str]:
    problems = []
    if WRITE.search(q):
        problems.append("쓰기·관리 명령은 실행할 수 없습니다")
    problems += [f"스키마에 없는 라벨: {l}" for l in re.findall(r"\(\w*:(\w+)", q) if l not in LABELS]
    problems += [f"스키마에 없는 관계: {r}" for r in re.findall(r"\[[\w\s]*:(\w+)\]", q) if r not in REL_TYPES]
    m = re.search(r"\bLIMIT\s+(\d+)\s*;?\s*$", q, re.I)
    if not m:
        problems.append("LIMIT 이 필요합니다")
    elif int(m.group(1)) > max_limit:
        problems.append(f"LIMIT 은 {max_limit} 이하여야 합니다")
    return problems


# ---------------------------------------------------------------- 파서
QUERY_RE = re.compile(r"^\s*MATCH\s+(?P<pattern>.+?)(?:\s+WHERE\s+(?P<where>.+?))?\s+RETURN\s+(?P<ret>.+?)"
                      r"(?:\s+ORDER\s+BY\s+(?P<order>[\w.]+)(?:\s+(?P<dir>ASC|DESC))?)?\s+LIMIT\s+(?P<limit>\d+)\s*;?\s*$",
                      re.I | re.S)
NODE_RE = re.compile(r"\((\w*)(?::(\w+))?\s*(?:\{([^}]*)\})?\)")
REL_RE = re.compile(r"(<-|-)\[(?:(\w+)\s*)?:(\w+)\](->|-)")
NOT_PATH_RE = re.compile(r"^NOT\s+\((\w+)\)(<-|-)\[:(\w+)\](->|-)\((\w+)\)$", re.I)
COND_RE = re.compile(r"^(\w+)\.(\w+)\s*(>=|<=|<>|=|<|>)\s*(.+)$")


@dataclass
class Step:
    var: str
    label: str | None
    props: dict
    rel: str | None = None       # 앞 노드에서 이 노드로 오는 관계
    forward: bool = True         # True: (앞)-[]->(이 노드), False: (앞)<-[]-(이 노드)
    rel_var: str | None = None   # 관계 변수 — [r:HAS_BRAND] 의 r. RETURN r.prop 처럼 관계 속성 조회에 쓴다


@dataclass
class QueryResult:
    cypher: str
    columns: list[str]
    rows: list[dict] = field(default_factory=list)
    evidence: list[list[str]] = field(default_factory=list)  # 행마다 근거 청크 id
    paths: list[list[str]] = field(default_factory=list)     # 행마다 지나간 노드 id (화면 강조용)
    error: str | None = None


def _value(raw: str, params: dict):
    raw = raw.strip()
    if raw.startswith("$"):
        return params[raw[1:]]
    if raw[:1] in "'\"":
        return raw[1:-1]
    return int(raw) if re.fullmatch(r"-?\d+", raw) else raw


def _parse_pattern(text: str, params: dict) -> list[Step]:
    steps, pos = [], 0
    text = text.strip()
    while pos < len(text):
        if steps:
            r = REL_RE.match(text, pos)
            if not r:
                raise ValueError(f"관계 구문 오류: {text[pos:pos + 20]}")
            rel, forward, rel_var = r.group(3), r.group(4) == "->", r.group(2)
            pos = r.end()
        else:
            rel, forward, rel_var = None, True, None
        n = NODE_RE.match(text, pos)
        if not n:
            raise ValueError(f"노드 구문 오류: {text[pos:pos + 20]}")
        props = {}
        if n.group(3):
            for kv in n.group(3).split(","):
                k, v = kv.split(":", 1)
                props[k.strip()] = _value(v, params)
        steps.append(Step(n.group(1), n.group(2), props, rel, forward, rel_var))
        pos = n.end()
    return steps


def _prop(graph: KnowledgeGraph, nid: str, name: str):
    n = graph.nodes[nid]
    return n["key"] if name == "key" else n["props"].get(name)


def _bind_relationship_vars(pattern: str) -> str:
    """Neo4j에서 근거·권한을 검사할 수 있게 이름 없는 관계에 cf_rN 변수를 붙인다."""
    out, pos, n = [], 0, 0
    for m in REL_RE.finditer(pattern):
        out.append(pattern[pos:m.start()])
        var = m.group(2)
        if not var:
            n += 1
            var = f"cf_r{n}"
        out.append(f"{m.group(1)}[{var}:{m.group(3)}]{m.group(4)}")
        pos = m.end()
    out.append(pattern[pos:])
    return "".join(out)


def neo4j_rewrite(graph: KnowledgeGraph, cypher: str, params: dict, role: str | None) -> tuple[str, dict, dict]:
    """검증된 읽기 전용 질의를 Neo4j 실행형으로 바꾼다.

    원래 질의 결과 컬럼은 그대로 두고, namespace/dataset 필터와 관계별 evidence_class 권한 필터,
    근거·경로를 복원하기 위한 숨은 반환값(__rel_*, __node_*)만 추가한다.
    """
    m = QUERY_RE.match(cypher)
    if not m:
        raise ValueError("지원하지 않는 Cypher 형태입니다 (MATCH … RETURN … LIMIT n)")
    pattern = _bind_relationship_vars(m.group("pattern"))
    steps = _parse_pattern(pattern, params)
    node_vars = list(dict.fromkeys(st.var for st in steps))
    rel_vars = list(dict.fromkeys(st.rel_var for st in steps if st.rel_var))
    filters = [f"{v}.{name} = $__{param}" for v in node_vars for name, param in (("namespace", "ns"), ("dataset", "ds"))]
    qparams = dict(params) | {"__ns": graph.namespace, "__ds": graph.dataset}
    if role is not None:
        allowed = [c for c in CLASS_RANK if CLASS_RANK[c] <= CLASS_RANK[role]]
        qparams["__classes"] = allowed
        filters += [f"{rv}.evidence_class IN $__classes" for rv in rel_vars]
    where = " AND ".join(([f"({m.group('where')})"] if m.group("where") else []) + filters)
    hidden = [f"{rv} AS __rel_{rv}" for rv in rel_vars] + [f"{v} AS __node_{v}" for v in node_vars]
    q = f"MATCH {pattern} WHERE {where} RETURN {m.group('ret').strip()}, {', '.join(hidden)}"
    if m.group("order"):
        q += f" ORDER BY {m.group('order')}" + (f" {m.group('dir')}" if m.group("dir") else "")
    q += f" LIMIT {m.group('limit')}"
    return q, qparams, {"node_vars": node_vars, "rel_vars": rel_vars}


def _rec_get(rec, key: str):
    try:
        return rec.get(key)
    except AttributeError:
        return rec[key]


def _neo4j_run(graph: KnowledgeGraph, cypher: str, params: dict, role: str | None,
               m, res: QueryResult) -> QueryResult:
    try:
        q, qparams, meta = neo4j_rewrite(graph, cypher, params, role)
        records = graph.neo4j.query(q, qparams)
    except Exception as e:
        res.error = type(e).__name__
        return res
    seen: dict[tuple, int] = {}
    for rec in records:
        row = {name: _rec_get(rec, name) for name in res.columns}
        key = tuple(row.values())
        evidence = set()
        for rv in meta["rel_vars"]:
            rel = _rec_get(rec, f"__rel_{rv}")
            if rel is not None and rel.get("evidence"):
                evidence.add(rel.get("evidence"))
        path = []
        for var in meta["node_vars"]:
            node = _rec_get(rec, f"__node_{var}")
            if node is None or node.get("key") is None:
                continue
            label = next(iter(node.labels), "")
            nid = f"{label}:{node.get('key')}" if label else str(node.get("key"))
            if nid not in path:
                path.append(nid)
        if key not in seen:
            seen[key] = len(res.rows)
            res.rows.append(row)
            res.evidence.append(sorted(evidence))
            res.paths.append(path)
        else:
            j = seen[key]
            res.evidence[j] = sorted(set(res.evidence[j]) | evidence)
    limit = int(m.group("limit"))
    res.rows, res.evidence, res.paths = res.rows[:limit], res.evidence[:limit], res.paths[:limit]
    return res


def run(graph: KnowledgeGraph, cypher: str, params: dict | None = None, role: str | None = None) -> QueryResult:
    params = params or {}
    m = QUERY_RE.match(cypher)
    cols = [c.strip() for c in m.group("ret").split(",")] if m else []
    res = QueryResult(cypher, [c.split(" AS ")[-1].strip() for c in cols])
    if problems := validate(cypher):
        res.error = "; ".join(problems)
        return res
    if not m:
        res.error = "지원하지 않는 Cypher 형태입니다 (MATCH … RETURN … LIMIT n)"
        return res
    if graph.neo4j is not None:
        neo = _neo4j_run(graph, cypher, params, role, m, res)
        if neo.error is None:
            return neo
        graph.backend_error = neo.error       # 파생 읽기 모델이므로 서비스는 메모리 스냅샷으로 계속 동작한다
        graph.neo4j = None
        graph.backend = "memory"
        res = QueryResult(cypher, res.columns)
    try:
        steps = _parse_pattern(m.group("pattern"), params)
    except (ValueError, KeyError) as e:
        res.error = str(e)
        return res
    edges = graph.edges_for(role)
    out_idx: dict[tuple, list] = {}
    for e in edges:
        out_idx.setdefault((e.src, e.type), []).append(e)
        out_idx.setdefault((e.dst, f"<{e.type}"), []).append(e)

    def node_ok(nid: str, st: Step) -> bool:
        node = graph.nodes.get(nid)
        if not node or (st.label and node["label"] != st.label):
            return False
        return all(_prop(graph, nid, k) == v for k, v in st.props.items())

    matches: list[tuple[dict, dict, list]] = []

    def walk(i: int, bound: dict, ebound: dict, used: list):
        if i == len(steps):
            matches.append((dict(bound), dict(ebound), list(used)))
            return
        st = steps[i]
        prev = bound[steps[i - 1].var]
        key = (prev, st.rel) if st.forward else (prev, f"<{st.rel}")
        for e in out_idx.get(key, []):
            nxt = e.dst if st.forward else e.src
            if st.var in bound and bound[st.var] != nxt:
                continue
            if st.rel_var and st.rel_var in ebound and ebound[st.rel_var] is not e:
                continue
            if not node_ok(nxt, st):
                continue
            had, had_rel = st.var in bound, bool(st.rel_var) and st.rel_var in ebound
            bound[st.var] = nxt
            if st.rel_var:
                ebound[st.rel_var] = e
            walk(i + 1, bound, ebound, used + [e])
            if not had:
                bound.pop(st.var)
            if st.rel_var and not had_rel:
                ebound.pop(st.rel_var)

    first = steps[0]
    for nid in graph.nodes:
        if node_ok(nid, first):
            walk(1, {first.var: nid}, {}, [])

    conds = [c.strip() for c in re.split(r"\s+AND\s+", m.group("where") or "", flags=re.I) if c.strip()]

    def holds(bound: dict, cond: str) -> bool:
        if nm := NOT_PATH_RE.match(cond):
            a, left, rel, right, b = nm.groups()
            src, dst = (bound[a], bound[b]) if right == "->" else (bound[b], bound[a])
            return not any(e.src == src and e.dst == dst and e.type == rel for e in edges)
        cm = COND_RE.match(cond)
        if not cm:
            raise ValueError(f"지원하지 않는 조건: {cond}")
        left = _prop(graph, bound[cm.group(1)], cm.group(2))
        rhs = cm.group(4).strip()
        right = _prop(graph, bound[rhs.split(".")[0]], rhs.split(".")[1]) if re.fullmatch(r"\w+\.\w+", rhs) else _value(rhs, params)
        if left is None or right is None:
            return False
        op = cm.group(3)
        return {"=": left == right, "<>": left != right, ">=": left >= right, "<=": left <= right,
                ">": left > right, "<": left < right}[op]

    try:
        kept = [(b, eb, u) for b, eb, u in matches if all(holds(b, c) for c in conds)]
    except (ValueError, KeyError, TypeError) as e:
        res.error = str(e)
        return res
    for bound, ebound, used in kept:
        row = {}
        for c, name in zip(cols, res.columns):
            var, prop = c.split(" AS ")[0].strip().split(".")
            row[name] = ebound[var].props.get(prop) if var in ebound else _prop(graph, bound[var], prop)
        k = tuple(row.values())
        if k not in {tuple(r.values()) for r in res.rows}:
            res.rows.append(row)
            res.evidence.append(sorted({e.evidence for e in used}))
            res.paths.append(list(dict.fromkeys(bound.values())))
        else:  # 같은 행이 다른 근거로 또 나오면 근거만 합친다
            j = [tuple(r.values()) for r in res.rows].index(k)
            res.evidence[j] = sorted(set(res.evidence[j]) | {e.evidence for e in used})
    if m.group("order"):
        var_prop = m.group("order")
        name = next((n for c, n in zip(cols, res.columns) if c.split(" AS ")[0].strip() == var_prop), None)
        if name:
            order = sorted(range(len(res.rows)), key=lambda i: (res.rows[i][name] is None, res.rows[i][name]),
                           reverse=(m.group("dir") or "").upper() == "DESC")
            res.rows, res.evidence, res.paths = ([res.rows[i] for i in order], [res.evidence[i] for i in order],
                                                 [res.paths[i] for i in order])
    limit = int(m.group("limit"))
    res.rows, res.evidence, res.paths = res.rows[:limit], res.evidence[:limit], res.paths[:limit]
    return res

