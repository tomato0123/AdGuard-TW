"""知識庫載入與驗證。

法條原文來自 data/legal_corpus.json（由 scripts/sync_laws.py 自官方開放資料同步）。
data/laws.json 的每段引用（quote / lead / penalty）在這裡逐字比對官方條文，
對不上就丟出例外、後端拒絕啟動 —— 這就是「引用的法條確實來自官方」的保證。
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from .annex import collapse_stutter, split_item

DATA_DIR = Path(__file__).resolve().parent.parent / "data"

FOOD_LAW = "L0040140"      # 食品廣告認定準則
COS_LAW = "L0030099"       # 化粧品廣告認定準則


class KBError(ValueError):
    pass


@dataclass
class Law:
    id: str
    pcode: str
    law_name: str
    cite: str
    title: str
    quote: str
    lead: str
    penalty: list
    penalty_via: str
    plain: str
    url: str
    updated: str
    parent: str | None = None


@dataclass
class AllowedPhrase:
    phrase: str
    categories: tuple
    law: str
    conditional: bool
    note: str
    source: str


@dataclass
class ViolationRule:
    id: str
    pattern: re.Pattern
    plain: str
    applies: dict


@dataclass
class AnnexViolation:
    phrase: str
    level: str
    law: str
    source: str
    item_text: str


@dataclass
class Category:
    id: str
    label: str
    laws: list
    strong: list
    title_kw: list
    text_kw: list
    strong_weight: int = 10
    breadcrumb_kw: list = field(default_factory=list)
    exclude_kw: list = field(default_factory=list)
    deny: list = field(default_factory=list)


@dataclass
class KnowledgeBase:
    laws: dict
    corpus_meta: dict
    allowed: list
    violations: list
    annex_violations: dict
    annex_re: re.Pattern | None
    categories: dict
    order: list
    cue_words: list
    cases: list
    violation_records: list
    health_food_permits: list
    case_index: dict = field(default_factory=dict)
    scope_notes: dict = field(default_factory=dict)   # 不適用類別（書籍、寵物）的說明


def _load(name: str) -> dict:
    with open(DATA_DIR / name, encoding="utf-8") as f:
        return json.load(f)


def _norm(s: str) -> str:
    return re.sub(r"\s+", "", s)


def _require_in(article_text: str, quote: str, where: str):
    if not quote or _norm(quote) not in _norm(article_text):
        raise KBError(f"{where} 的引用文字不在官方條文中：「{quote[:40]}…」。請重新對照 legal_corpus.json。")


def _annex(corpus: dict, pcode: str, label: str) -> dict:
    for a in corpus["laws"][pcode]["annexes"]:
        if a["label"] == label:
            return a
    raise KBError(f"legal_corpus.json 缺少 {pcode} {label}，請執行 scripts/sync_laws.py")


def _build_laws(raw: dict, corpus: dict) -> dict:
    date = corpus["meta"].get("law_dataset_update", "").split(" ")[0]
    out: dict[str, Law] = {}
    for lid, e in raw.items():
        pcode = e["law"]
        entry = corpus["laws"].get(pcode)
        if entry is None:
            raise KBError(f"{lid}：legal_corpus.json 沒有法規 {pcode}")
        art = entry["articles"].get(e["article"])
        if art is None:
            raise KBError(f"{lid}：{entry['name']} 沒有同步第 {e['article']} 條")
        _require_in(art["text"], e["quote"], f"{lid}.quote")
        if e.get("lead"):
            _require_in(art["text"], e["lead"], f"{lid}.lead")
        penalties = []
        for p in e.get("penalty", []):
            pe = corpus["laws"][p.get("law", pcode)]
            pa = pe["articles"].get(p["article"])
            if pa is None:
                raise KBError(f"{lid}：罰則的 {pe['name']} 第 {p['article']} 條未同步")
            _require_in(pa["text"], p["quote"], f"{lid}.penalty")
            penalties.append({"cite": f"{pe['name']} 第{p['article']}條", "text": p["quote"], "url": pa["url"]})
        out[lid] = Law(
            id=lid, pcode=pcode, law_name=entry["name"], cite=e["cite"],
            title=f"{entry['name']} {e['cite']}", quote=e["quote"], lead=e.get("lead", ""),
            penalty=penalties, penalty_via="", plain=e.get("plain", ""),
            url=art["url"], updated=date, parent=e.get("parent"),
        )
    for law in out.values():  # 罰則依母法
        if law.parent:
            if law.parent not in out:
                raise KBError(f"{law.id} 的 parent {law.parent} 不存在")
            if not law.penalty:
                law.penalty = out[law.parent].penalty
                law.penalty_via = f"依母法 {out[law.parent].title}"
    return out


def _build_allowed(corpus: dict) -> list:
    out: list[AllowedPhrase] = []
    seen = set()

    def add(phrase, cats, law, conditional, note, source, min_len):
        phrase = phrase.strip()
        key = (phrase, cats)
        if len(phrase) < min_len or key in seen or "○" in phrase:
            return
        seen.add(key)
        out.append(AllowedPhrase(phrase, cats, law, conditional, note, source))

    food_cats = ("food", "health_food")
    a1 = _annex(corpus, FOOD_LAW, "附件一")
    for it in a1["items"]:
        add(it["text"].rstrip("。"), food_cats, "RULE-4-3", False, "", f"準則附件一 第{it['no']}項", 2)

    a2 = _annex(corpus, FOOD_LAW, "附件二")
    note2 = "；".join(a2["notes"])
    for it in a2["items"]:
        text = it["text"].rstrip("。")
        src = f"準則附件二（{it.get('group', '')}）"
        add(text, food_cats, "RULE-4-3", True, note2, src, 4)
        for part in re.split(r"[，、]", text):
            add(part, food_cats, "RULE-4-3", True, note2, src, 4)

    c2 = _annex(corpus, COS_LAW, "附件二")
    for it in c2["items"]:
        t = it["text"]
        if "○" in t or "其他類似" in t or "*" in t:   # 有附註條件的不自動放行
            continue
        for ph in split_item(t):
            add(ph, ("cosmetic",), "CRULE-4", False, "", f"化粧品準則附件二 第{it['no']}項", 3)

    c3 = _annex(corpus, COS_LAW, "附件三")
    note3 = "；".join(c3["notes"])
    for it in c3["items"]:
        t = it["text"]
        if "○" in t or "其他類似" in t:
            continue
        for ph in split_item(t):
            add(ph, ("cosmetic",), "CRULE-4", True, note3, f"化粧品準則附件三 第{it['no']}項", 3)

    out.sort(key=lambda a: -len(a.phrase))
    return out


def _build_annex_violations(corpus: dict) -> tuple[dict, re.Pattern | None]:
    table: dict[str, AnnexViolation] = {}
    for label, level, law in (("附件一", "yellow", "CRULE-3-4"), ("附件四", "red", "CRULE-5-1")):
        a = _annex(corpus, COS_LAW, label)
        for it in a["items"]:
            for ph in split_item(it["text"]):
                if len(ph) >= 2 and ph not in table:
                    table[ph] = AnnexViolation(ph, level, law, f"化粧品準則{label} 第{it['no']}項",
                                               collapse_stutter(it["text"]))
    if not table:
        return {}, None
    pat = re.compile("|".join(re.escape(p) for p in sorted(table, key=len, reverse=True)))
    return table, pat


@lru_cache(maxsize=1)
def get_kb() -> KnowledgeBase:
    corpus = _load("legal_corpus.json")
    laws = _build_laws(_load("laws.json")["laws"], corpus)
    allowed = _build_allowed(corpus)
    annex_violations, annex_re = _build_annex_violations(corpus)

    cat_cfg = _load("categories.json")
    categories: dict[str, Category] = {}
    for cid, c in cat_cfg["categories"].items():
        for lid in c["laws"]:
            if lid not in laws:
                raise KBError(f"類別 {cid} 引用了不存在的法條 {lid}")
        categories[cid] = Category(cid, c["label"], c["laws"], c.get("strong", []), c.get("title_kw", []),
                                   c.get("text_kw", []), c.get("strong_weight", 10),
                                   c.get("breadcrumb_kw", []), c.get("exclude_kw", []), c.get("deny", []))

    rules_cfg = _load("rules.json")
    violations: list[ViolationRule] = []
    for v in rules_cfg["violations"]:
        for cid, ap in v["applies"].items():
            if cid not in categories:
                raise KBError(f"規則 {v['id']} 的類別 {cid} 不存在")
            if ap["law"] not in laws:
                raise KBError(f"規則 {v['id']} 引用了不存在的法條 {ap['law']}")
        violations.append(ViolationRule(v["id"], re.compile(v["pattern"]), v["plain"], v["applies"]))

    cases = _load("cases.json")
    records = list(cases["violation_records"])
    permits = list(cases["health_food_permits"])
    extra = DATA_DIR / "imported.json"
    if extra.exists():
        imported = json.loads(extra.read_text(encoding="utf-8"))
        records += imported.get("violation_records", [])
        permits += imported.get("health_food_permits", [])
    for c in cases["cases"]:
        if c["law"] not in laws:
            raise KBError(f"案例 {c['id']} 引用了不存在的法條 {c['law']}")
    for r in records:
        if r.get("law") and r["law"] not in laws and not str(r["law"]).startswith(("http", "第")):
            raise KBError(f"違規紀錄 {r.get('product')} 引用了不存在的法條 {r['law']}")

    kb = KnowledgeBase(
        laws=laws, corpus_meta=corpus["meta"], allowed=allowed, violations=violations,
        annex_violations=annex_violations, annex_re=annex_re,
        categories=categories, order=cat_cfg["order"], cue_words=rules_cfg["ai_cue_words"],
        cases=cases["cases"], violation_records=records, health_food_permits=permits,
    )
    kb.case_index = {c["id"]: c for c in kb.cases}
    kb.scope_notes = cat_cfg.get("scope_note", {})
    return kb
