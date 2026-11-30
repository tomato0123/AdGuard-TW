"""商品類別判斷：依許可證字號、標題與內文的關鍵字計分，不需要 AI。

不同類別適用不同的法規（例如「逆齡」對一般食品是不實誇張，對化粧品則依附件詞句判斷），
所以必須先分類，才能引用對的法條。使用者也可以在介面上手動指定類別。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .kb import KnowledgeBase

# 「非健康食品」「不是健康食品」不算自稱健康食品
_NEG_HEALTH = re.compile(r"(?:非|不是|並非|不屬於|不是屬於)\s*健康食品")


@dataclass
class CategoryResult:
    primary: str
    label: str
    secondary: list = field(default_factory=list)
    evidence: list = field(default_factory=list)
    scores: dict = field(default_factory=dict)
    overridden: bool = False
    strong: bool = False          # 主類別是否有許可證字號等強證據

    @property
    def active(self) -> list:
        """要套用規則的類別，主類別在前。"""
        return [self.primary] + [c for c in self.secondary if c != self.primary]

    def to_dict(self, kb: KnowledgeBase) -> dict:
        return {
            "primary": self.primary, "label": self.label,
            "secondary": [{"id": c, "label": kb.categories[c].label} for c in self.secondary],
            "evidence": self.evidence[:6], "overridden": self.overridden, "strong": self.strong,
            "options": [{"id": c, "label": kb.categories[c].label} for c in kb.order],
        }


def _strip_negated(text: str) -> str:
    return _NEG_HEALTH.sub(" ", text)


def classify(kb: KnowledgeBase, title: str, text: str, override: str | None = None,
             page_type: str | None = None, signals: dict | None = None, page_title: str = "") -> CategoryResult:
    if override and override in kb.categories:
        return CategoryResult(override, kb.categories[override].label, overridden=True, evidence=["使用者手動指定"])
    # 頁面結構化資料（JSON-LD）標示為書籍：直接歸為書籍／影音，不再看內文（書的簡介常談到疾病與藥物）
    ld = (signals or {}).get("ld_types", [])
    if "media" in kb.categories and (page_type == "book" or "Book" in ld):
        return CategoryResult("media", kb.categories["media"].label, evidence=["頁面結構化資料標示為書籍"])

    # 標題：商品名稱＋網頁標題（網頁標題常帶有分類名稱，例如「｜機能保健｜」）
    title_c = _strip_negated(f"{title or ''} {page_title or ''}")
    crumb = " ".join((signals or {}).get("breadcrumb", [])[-3:])   # 分類路徑只看最末三層
    text_c = _strip_negated(text or "")
    scores: dict[str, int] = {}
    evidence: dict[str, list] = {}
    strong_hit: dict[str, bool] = {}

    for cid, cat in kb.categories.items():
        score, ev = 0, []
        for pat in cat.strong:
            m = re.search(pat, title_c + "\n" + text_c)
            if m:
                score += cat.strong_weight
                strong_hit[cid] = True
                ev.append(f"「{m.group(0)[:16]}」")
        hits = [k for k in cat.title_kw if k in title_c]
        # 寵物、書籍等「對象／型態」字眼比成分字眼更有決定性（「貓咪益生菌」是寵物用品，不是人吃的食品）
        score += (6 if cid in ("pet", "media") else 3) * min(len(hits), 2)
        ev += [f"標題含「{k}」" for k in hits[:2]]
        thits = [k for k in cat.text_kw if k in text_c]
        score += min(len(thits), 5)
        ev += [f"內文含「{k}」" for k in thits[:2]]
        bhits = [k for k in cat.breadcrumb_kw if k in crumb]
        score += 6 * min(len(bhits), 2)
        ev += [f"商品分類含「{k}」" for k in bhits[:2]]
        # 標題有排除詞（例如「洗衣球」）：不是這一類
        bad = [k for k in cat.exclude_kw if k in title_c]
        if bad and not strong_hit.get(cid):
            score, ev = 0, [f"標題含「{bad[0]}」，不屬於此類"]
        # 賣家聲明不是這一類（例如「本產品不以藥品列管」）：以頁面聲明為準
        deny = next((m.group(0) for p in cat.deny if (m := re.search(p, title_c + " " + text_c))), None)
        if deny and not strong_hit.get(cid):
            score, ev = 0, [f"頁面註明「{deny}」"]
        scores[cid], evidence[cid] = score, ev

    # 注意：只是「自稱健康食品」不算強證據。沒有許可字號就依一般食品標準檢查，
    # 否則冒稱健康食品的商品反而會被寬鬆對待（見 main.py 對「未見許可字號」的說明）。
    if "health_food" in scores and not strong_hit.get("health_food"):
        scores["health_food"] = 0

    # 有許可證字號等強證據的類別優先；其次比分數。避免「保健食品」麵包屑蓋過頁面上的健康食品許可字號
    ranked = sorted((c for c in kb.order if c != "general"),
                    key=lambda c: (not strong_hit.get(c), -scores[c], kb.order.index(c)))
    top = ranked[0]
    # 商品分類路徑明確指向一般商品（家電、清潔、服飾…）且沒有更強的訊號時，歸為一般商品
    if scores.get("general", 0) > scores[top] and not strong_hit.get(top):
        return CategoryResult("general", kb.categories["general"].label, scores=scores,
                              evidence=evidence["general"] or ["商品分類屬一般商品"])
    if scores[top] < 3:
        return CategoryResult("general", kb.categories["general"].label, scores=scores, evidence=["沒有明顯的商品類別訊號"])
    # 次要類別要求更嚴格：有自己的強訊號（許可證字號等），或分數幾乎和主類別一樣高。
    # 否則一頁文字裡偶然出現「肌膚」「醫師」就會被加上不相干的類別與法條。
    out_of_scope = ("media", "pet")
    # 健康食品本身已適用食安法；再加「一般食品」次類別，會把許可範圍內的說法（例如「衛福部核准」）當成一般食品違規
    if top == "health_food":
        out_of_scope = out_of_scope + ("food",)
    secondary = [] if top in ("media", "pet") else [
        c for c in ranked[1:]
        if c not in out_of_scope and (strong_hit.get(c) or (scores[c] >= 6 and scores[c] >= 0.8 * scores[top]))
    ]
    return CategoryResult(top, kb.categories[top].label, secondary, evidence[top], scores, strong=bool(strong_hit.get(top)))
