"""第三層：AI 語意判斷（RAG）與圖片文字辨識。

- 只有「規則沒命中、但含可疑線索詞」的句子才會送進來，控制成本也降低誤判。
- 先判斷商品類別，AI 只能引用「該類別適用的法條」，並以官方條文原文作為判斷依據。
- 模型以固定 JSON 結構輸出；後端逐筆驗證：詞句確實出現在原句、引用的法條屬於該類別、
  不在官方可使用詞句之內、案例確實是檢索給它的那幾筆；對不上就丟棄（引用驗證）。
- 模型可用 Claude 或 Gemini（見 providers.py）；都沒設定金鑰時自動停用，系統仍可只靠規則運作。
"""
from __future__ import annotations

import logging
from typing import Literal

from pydantic import BaseModel

from .kb import KnowledgeBase
from .providers import make_provider
from .retrieval import CaseRetriever
from .rules import LEVEL_LABEL, Finding

log = logging.getLogger(__name__)


class AIFinding(BaseModel):
    sentence_index: int
    phrase: str
    level: Literal["red", "yellow", "none"]
    law_id: str
    reason: str
    case_ids: list[str]


class AIResult(BaseModel):
    findings: list[AIFinding]


class ImageText(BaseModel):
    lines: list[str]


SYSTEM_PROMPT = """你是協助台灣消費者辨識商品廣告是否「疑似」違反廣告相關法規的助理。

商品會先被分類（一般食品、健康食品、化粧品、藥品、醫療器材、一般商品），不同類別適用不同法規。
你只能引用使用者訊息中「可引用法條」列出的 law_id，並依照其中的官方條文原文判斷，不要引用其他法條，也不要憑記憶補充條文。

判斷原則：
- 以整體表現綜合判斷，不要只看單一字眼。
- 涉及預防、改善、減輕、診斷或治療疾病或症狀，或降低與疾病有關的體內成分 → 疑似醫療效能（red）。
- 與事實不符、沒有證據佐證、涉及改變人體生理功能或外觀、虛偽或誇大 → 疑似不實誇張（yellow）。
- 官方「通常可使用詞句」不算違規；描述口感、成分、產地、價格、規格的句子也不算。
- 拿不準時寧可判 none。誤把守法賣家標成違規，比漏判更傷害信任。

phrase 必須是原句中逐字出現的片段（越短越好，只框住有問題的說法）。
case_ids 只能填該句「相似案例」列出的編號，沒有合適案例就回傳空陣列。
reason 用一般人看得懂的白話中文，一到兩句，說明為什麼可疑；不要說「違法」，要說「疑似」。"""

IMAGE_PROMPT = "你是文字辨識助手，只抄錄圖片上看得到的文字，不判斷、不改寫、不補充。"


class ClaimAI:
    def __init__(self, kb: KnowledgeBase, retriever: CaseRetriever):
        self.kb = kb
        self.retriever = retriever
        self.provider = make_provider()
        if self.provider:
            log.warning("AI 判斷已啟用：%s（%s）", self.provider.name, self.provider.model)

    @property
    def enabled(self) -> bool:
        return self.provider is not None

    @property
    def max_images(self) -> int:
        return self.provider.max_images if self.provider else 0

    def _allowed_law_ids(self, active: list) -> list:
        ids: list[str] = []
        for c in active:
            for lid in self.kb.categories[c].laws:
                if lid not in ids:
                    ids.append(lid)
        return ids

    def _laws_block(self, law_ids: list) -> str:
        lines = []
        for lid in law_ids:
            law = self.kb.laws[lid]
            lines.append(f"- {lid}：{law.title}｜{law.lead}{law.quote}")
        return "\n".join(lines)

    async def judge(self, sentences: list[tuple[str, str, str | None]], active: list, demo: bool = False) -> list[Finding]:
        """sentences: [(句子, 來源 text/image, 圖片網址)]；active: 商品類別（主類別在前）"""
        if not self.enabled or not sentences or not active:
            return []
        sentences = sentences[:40]  # 單頁上限，控制成本
        law_ids = self._allowed_law_ids(active)
        labels = "、".join(self.kb.categories[c].label for c in active)
        allowed_phrases = [a.phrase for a in self.kb.allowed
                           if not a.conditional and any(c in active for c in a.categories)][:60]

        blocks, retrieved = [], {}
        for i, (s, _, _) in enumerate(sentences):
            cases = [c for c in self.retriever.search(s, k=3, categories=active)
                     if demo or c.get("source") != "示範資料"]   # 虛構案例不給真實網站用
            retrieved[i] = {c["id"] for c in cases}
            case_txt = "；".join(f"{c['id']}「{c['claim']}」→{c['law']}" for c in cases) or "（無）"
            blocks.append(f"[{i}] {s}\n    相似案例：{case_txt}")

        user = (
            f"商品類別：{labels}\n\n"
            f"可引用法條（官方條文原文）：\n{self._laws_block(law_ids)}\n\n"
            f"官方通常可使用詞句（部分）：{'、'.join(allowed_phrases) or '（無）'}\n\n"
            "請逐句判斷下列商品頁文案，只回傳 level 為 red 或 yellow 的句子：\n\n" + "\n".join(blocks)
        )
        try:
            parsed = await self.provider.structured(AIResult, SYSTEM_PROMPT, user)
        except Exception as e:
            log.warning("AI 判斷失敗，僅回傳規則結果：%s", e)
            return []
        if parsed is None:
            return []

        all_allowed = [a.phrase for a in self.kb.allowed if any(c in active for c in a.categories)]
        out = []
        for f in parsed.findings:
            # —— 引用驗證：任何一項對不上就不提示 ——
            if f.level == "none" or not (0 <= f.sentence_index < len(sentences)):
                continue
            sentence, source, image = sentences[f.sentence_index]
            if not f.phrase or f.phrase not in sentence:
                continue
            if f.law_id not in law_ids:          # 必須是該商品類別適用的法條
                continue
            if any(f.phrase in a or a in f.phrase for a in all_allowed if len(a) >= 3):
                continue
            cases = tuple(c for c in f.case_ids if c in retrieved[f.sentence_index])
            out.append(Finding(
                sentence=sentence, phrase=f.phrase, level=f.level, category=LEVEL_LABEL[f.level],
                law=f.law_id, reason=f.reason, stage="ai", source=source, image=image,
                case_ids=cases, product_category=active[0],
            ))
        return out

    async def read_image(self, img: dict) -> list[str]:
        """用多模態模型讀出商品圖片中的宣稱文字。img 可帶 base64（data）或公開網址（url）。"""
        if not self.enabled:
            return []
        if not img.get("data") and not str(img.get("url", "")).startswith("https://"):
            return []
        try:
            parsed = await self.provider.structured(
                ImageText, IMAGE_PROMPT,
                "這是電商商品圖。請逐行抄錄圖中所有與功效、健康、身材、肌膚有關的宣傳文字（照原文，不要改寫）。沒有就回傳空陣列。",
                image=img, max_tokens=2000)
        except Exception as e:
            log.info("圖片辨識失敗 %s：%s", img.get("url", ""), e)
            return []
        if parsed is None:
            return []
        return [l.strip() for l in parsed.lines if l.strip()][:20]
