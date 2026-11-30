"""輕量檢索：以中文字元 bigram 的 TF-IDF 餘弦相似度找相似處分案例。

不依賴向量資料庫，方便比賽展示；正式版可換成「向量資料庫 + 關鍵字」混合檢索。
"""
from __future__ import annotations

import math
from collections import Counter
from difflib import SequenceMatcher

from .kb import KnowledgeBase


def _bigrams(text: str) -> Counter:
    t = "".join(ch for ch in text if not ch.isspace())
    return Counter(t[i:i + 2] for i in range(len(t) - 1)) if len(t) > 1 else Counter([t])


class CaseRetriever:
    def __init__(self, kb: KnowledgeBase):
        self.cases = kb.cases
        self.docs = [_bigrams(c["claim"]) for c in self.cases]
        df = Counter()
        for d in self.docs:
            df.update(d.keys())
        n = len(self.docs)
        self.idf = {k: math.log((n + 1) / (v + 1)) + 1 for k, v in df.items()}
        self.vecs = [self._vec(d) for d in self.docs]

    def _vec(self, bg: Counter) -> dict:
        v = {k: c * self.idf.get(k, 1.0) for k, c in bg.items()}
        norm = math.sqrt(sum(x * x for x in v.values())) or 1.0
        return {k: x / norm for k, x in v.items()}

    def search(self, text: str, k: int = 3, law: str | None = None, min_score: float = 0.08,
               categories: list | None = None) -> list[dict]:
        q = self._vec(_bigrams(text))
        scored = []
        for case, vec in zip(self.cases, self.vecs):
            # 案例有標註商品類別時，只檢索同類別（避免拿食品案例對照化粧品）
            if categories and case.get("categories") and not set(case["categories"]) & set(categories):
                continue
            score = sum(q[t] * vec.get(t, 0.0) for t in q)
            if law and case["law"] == law:
                score += 0.15  # 同條款的案例加權
            if score >= min_score:
                scored.append((score, case))
        scored.sort(key=lambda x: -x[0])
        return [dict(c, score=round(s, 3)) for s, c in scored[:k]]


def name_similarity(a: str, b: str) -> float:
    a, b = _normalize(a), _normalize(b)
    if not a or not b:
        return 0.0
    if a in b or b in a:
        return max(0.85, SequenceMatcher(None, a, b).ratio())
    return SequenceMatcher(None, a, b).ratio()


def _normalize(s: str) -> str:
    drop = "【】[]()（）「」『』|｜/\\-_ ．.,，!！~～+＋"
    s = "".join(ch for ch in s if ch not in drop)
    for word in ("股份有限公司", "有限公司", "公司", "官方", "旗艦店", "正品", "現貨", "免運", "買一送一"):
        s = s.replace(word, "")
    return s.lower()
