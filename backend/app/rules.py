"""規則引擎：依商品類別套用規則，不需要 AI。

流程：切句 → 找出該類別的「官方可使用詞句」位置 → 找出違規詞句 →
違規詞句若完全落在可使用詞句之內就放行（例如附件列有的完整說法）→ 其餘標示。
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .kb import KnowledgeBase

_SPLIT = re.compile(r"(?<=[。！？!?；;\n])|(?<=[～~])\s")

LEVEL_LABEL = {"red": "疑似醫療效能", "yellow": "疑似不實誇張／虛偽誇大", "info": "需核對許可功效"}

INFO_REASON = ("健康食品可以宣稱許可證核准的保健功效。這個說法是否在核准範圍內，請對照許可證所載的保健功效；"
               "超出許可範圍才屬健康食品管理法第14條第1項的問題。")


@dataclass
class Finding:
    sentence: str
    phrase: str
    level: str            # red / yellow / ok
    category: str         # 顯示用標籤，例如「疑似醫療效能」
    law: str | None
    reason: str
    stage: str            # allowed / rule / annex / ai
    rule_id: str | None = None
    source: str = "text"  # text / image
    image: str | None = None
    case_ids: tuple = ()
    product_category: str | None = None   # 判斷時採用的商品類別
    conditional: bool = False
    note: str = ""


def split_sentences(text: str) -> list[str]:
    parts = []
    for chunk in _SPLIT.split(text):
        s = chunk.strip(" \t\r\n　")
        if 2 <= len(s) <= 300:
            parts.append(s)
        elif len(s) > 300:  # 過長段落以逗號再切
            parts.extend(p.strip() for p in re.split(r"(?<=[，,])", s) if len(p.strip()) >= 2)
    return parts


def _allowed_spans(sentence: str, kb: KnowledgeBase, active: list) -> list:
    spans = []
    for ap in kb.allowed:
        if not any(c in active for c in ap.categories):
            continue
        start = sentence.find(ap.phrase)
        while start != -1:
            spans.append((start, start + len(ap.phrase), ap))
            start = sentence.find(ap.phrase, start + len(ap.phrase))
    return spans


def _inside(span, spans) -> bool:
    return any(a <= span[0] and span[1] <= b for a, b, _ in spans)


def match_rules(sentence: str, kb: KnowledgeBase, active: list, source: str = "text", image: str | None = None):
    """回傳 (findings, needs_ai)。needs_ai 表示規則沒命中、但含可疑線索詞，應交給 AI 判斷。"""
    allowed = _allowed_spans(sentence, kb, active)
    cands = []   # (start, end, level, law, reason, stage, rule_id, cat)

    for rule in kb.violations:
        cat = next((c for c in active if c in rule.applies), None)
        if cat is None:
            continue
        ap = rule.applies[cat]
        for m in rule.pattern.finditer(sentence):
            reason = INFO_REASON if ap["level"] == "info" else rule.plain
            cands.append((m.start(), m.end(), ap["level"], ap["law"], reason, "rule", rule.id, cat))

    if "cosmetic" in active and kb.annex_re is not None:
        for m in kb.annex_re.finditer(sentence):
            av = kb.annex_violations[m.group(0)]
            reason = f"《化粧品標示宣傳廣告涉及虛偽誇大或醫療效能認定準則》{av.source}列有此類詞句：「{av.item_text}」。"
            cands.append((m.start(), m.end(), av.level, av.law, reason, "annex", "ANNEX", "cosmetic"))

    cands.sort(key=lambda c: (c[0], -(c[1] - c[0])))
    findings: list[Finding] = []
    covered: list[tuple[int, int]] = []
    for start, end, level, law, reason, stage, rule_id, cat in cands:
        if any(s < end and start < e for s, e in covered):
            continue
        if _inside((start, end), allowed):
            continue   # 官方允許的完整說法涵蓋了它
        covered.append((start, end))
        phrase = sentence[start:end]
        findings.append(Finding(
            sentence=sentence, phrase=phrase, level=level, category=LEVEL_LABEL[level], law=law,
            reason=reason, stage=stage, rule_id=rule_id, source=source, image=image, product_category=cat,
        ))

    seen = set()
    for a, b, ap in allowed:
        if ap.phrase in seen or any(s < b and a < e for s, e in covered):
            continue
        seen.add(ap.phrase)
        reason = f"「{ap.phrase}」列在{ap.source}，主管機關允許使用，單獨使用一般不構成違規。"
        if ap.conditional:
            reason += f" 但須符合附註條件：{ap.note}"
        findings.append(Finding(
            sentence=sentence, phrase=ap.phrase, level="ok",
            category="通常可使用詞句（需符合條件）" if ap.conditional else "通常可使用詞句",
            law=ap.law, reason=reason, stage="allowed", source=source, image=image,
            product_category=next((c for c in active if c in ap.categories), None),
            conditional=ap.conditional, note=ap.note,
        ))

    has_violation = any(f.level in ("red", "yellow", "info") for f in findings)
    needs_ai = False
    if not has_violation and not all(c in ("drug", "medical_device", "media", "pet") for c in active):
        masked = list(sentence)
        for a, b, _ in allowed:
            masked[a:b] = "□" * (b - a)
        remaining = "".join(masked)
        needs_ai = any(w in remaining for w in kb.cue_words)
    return findings, needs_ai
