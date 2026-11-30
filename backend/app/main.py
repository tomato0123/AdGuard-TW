"""電商違規廣告偵測 API。

啟動：  cd backend && uvicorn app.main:app --port 8000
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import time
from collections import OrderedDict
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from .classify import classify
from .kb import Law, get_kb
from .llm import ClaimAI
from .records import DEMO, check_ad_approval, check_health_food, check_licenses, match_violation_records
from .retrieval import CaseRetriever
from .rules import INFO_REASON, LEVEL_LABEL, Finding, match_rules, split_sentences

app = FastAPI(title="電商違規廣告偵測 API", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=r"^(chrome-extension://.*|http://localhost(:\d+)?|http://127\.0\.0\.1(:\d+)?)$",
    allow_methods=["*"],
    allow_headers=["*"],
)

kb = get_kb()
retriever = CaseRetriever(kb)
ai = ClaimAI(kb, retriever)

FEEDBACK_FILE = Path(__file__).resolve().parent.parent / "data" / "feedback.jsonl"
_cache: OrderedDict[str, dict] = OrderedDict()
CACHE_SIZE = 200

DISCLAIMER = "本提示僅供參考，是否違法以主管機關認定為準。"
REPORT_CHANNELS = [
    {"name": "食品藥物消費者專線", "contact": "1919", "url": "https://www.fda.gov.tw/"},
    {"name": "各縣市衛生局", "contact": "依賣家所在地", "url": "https://www.mohw.gov.tw/"},
]


class AnalyzeRequest(BaseModel):
    url: str = ""
    title: str = ""
    seller: str = ""
    text: str = Field("", max_length=60000)
    # 每張圖：{"url": ...} 或 {"data": base64, "media_type": "image/png", "url": 原始網址}
    images: list[dict] = Field(default_factory=list, max_length=8)
    # 使用者手動指定的商品類別（health_food / food / cosmetic / drug / medical_device / general）
    category: str | None = None
    # False = 這次不要用 AI（使用者在外掛關閉了 AI 判斷）；不影響規則比對
    use_ai: bool = True
    # 外掛從頁面讀到的結構化訊號：page_type（book / product）、signals.ld_types（JSON-LD @type）
    page_type: str | None = None
    page_title: str = ""      # 完整網頁標題（常帶分類名稱）
    # 示範頁（localhost）才顯示虛構的示範處分案例與紀錄；真實網站一律不顯示
    demo: bool = False
    signals: dict = Field(default_factory=dict)


class FeedbackRequest(BaseModel):
    url: str = ""
    phrase: str
    sentence: str = ""
    level: str = ""
    verdict: str  # false_positive / missed / correct
    note: str = ""


@app.get("/health")
def health():
    return {"ok": True, "ai_enabled": ai.enabled,
            "ai_provider": ai.provider.name if ai.provider else None,
            "ai_model": ai.provider.model if ai.provider else None, "rules": len(kb.violations), "cases": len(kb.cases)}


def _law_dict(law: Law) -> dict:
    """法條資料。quote / lead / penalty[].text 是官方條文原文（載入時已逐字核對），plain 是白話整理。"""
    return {
        "id": law.id, "title": law.title, "law_name": law.law_name, "cite": law.cite,
        "lead": law.lead, "quote": law.quote,
        "penalty": law.penalty, "penalty_via": law.penalty_via,
        "plain": law.plain, "url": law.url, "updated": law.updated,
        "source": "全國法規資料庫",
    }


@app.get("/laws/{law_id}")
def get_law(law_id: str):
    law = kb.laws.get(law_id)
    return _law_dict(law) if law else {}


@app.get("/corpus")
def corpus_info():
    """目前使用的法條資料版本，方便確認資料來源與更新時間。"""
    return {**kb.corpus_meta, "laws": len(kb.laws), "allowed_phrases": len(kb.allowed),
            "annex_violation_phrases": len(kb.annex_violations)}


def _serialize(f: Finding, active: list, demo: bool = False) -> dict:
    law = kb.laws.get(f.law) if f.law else None
    cases = [kb.case_index[c] for c in f.case_ids if c in kb.case_index]
    if not cases and f.level in ("red", "yellow"):
        # 只附上同商品類別、同條款或文字高度相似的案例，避免張冠李戴
        cases = [c for c in retriever.search(f.sentence, k=4, law=f.law, categories=active)
                 if c["law"] == f.law or c["score"] >= 0.3][:2]
    cases = [c for c in cases if demo or c.get("source") != DEMO]   # 虛構案例不出現在真實網站
    return {
        "phrase": f.phrase,
        "sentence": f.sentence,
        "level": f.level,
        "category": f.category,
        "reason": f.reason,
        "stage": f.stage,
        "rule_id": f.rule_id,
        "source": f.source,
        "image": f.image,
        "law": _law_dict(law) if law else None,
        "product_category": f.product_category,
        "conditional": f.conditional,
        "cases": cases,
    }


@app.post("/analyze")
async def analyze(req: AnalyzeRequest):
    t0 = time.perf_counter()
    key = hashlib.sha256(json.dumps(req.model_dump(exclude={"url"}), ensure_ascii=False).encode()).hexdigest()
    if key in _cache:
        _cache.move_to_end(key)
        return {**_cache[key], "cached": True}

    ai_on = ai.enabled and req.use_ai   # 後端有設定 AI，且使用者沒有關閉

    # 圖片文字辨識（平行處理）
    image_lines: list[tuple[str, str]] = []
    if req.images and ai_on:
        imgs = req.images[:ai.max_images]
        results = await asyncio.gather(*(ai.read_image(img) for img in imgs))
        for img, lines in zip(imgs, results):
            image_lines += [(line, img.get("url", "")) for line in lines]

    units = [(s, "text", None) for s in split_sentences(f"{req.title}\n{req.text}")]
    units += [(s, "image", url) for s, url in image_lines]

    cat = classify(kb, req.title, req.text, req.category, req.page_type, req.signals, req.page_title)
    active = cat.active
    # 判為藥品／醫療器材，頁面卻沒有任何許可證字號：療效說法同時以一般商品標準檢查
    # （非藥品、非醫材不得宣稱醫療效能），避免無照藥品因被歸類為藥品而不被標示
    unlicensed = cat.primary in ("drug", "medical_device") and not cat.strong and not cat.overridden
    if unlicensed and "general" not in active:
        active = active + ["general"]

    seen, findings, ai_queue = set(), [], []
    for sentence, source, image in units:
        if (sentence, source) in seen:
            continue
        seen.add((sentence, source))
        fs, needs_ai = match_rules(sentence, kb, active, source, image)
        findings += fs
        if needs_ai:
            ai_queue.append((sentence, source, image))

    if ai_on:
        ai_findings = await ai.judge(ai_queue, active, demo=req.demo)
        # 有許可字號的健康食品：AI 判成「超出許可範圍」的說法，系統無法確認核准內容，同樣只列為需核對
        if cat.primary == "health_food" and cat.strong:
            for f in ai_findings:
                if f.law == "HFA-14-1":
                    f.level, f.category = "info", LEVEL_LABEL["info"]
                    f.reason = f"{INFO_REASON} AI 的判斷：{f.reason}"
        findings += ai_findings

    # 同一詞句只保留一次（取最嚴重）
    order = {"red": 0, "yellow": 1, "info": 2, "ok": 3}
    uniq: dict[tuple, Finding] = {}
    for f in sorted(findings, key=lambda f: order[f.level]):
        uniq.setdefault((f.phrase, f.source), f)
    findings = sorted(uniq.values(), key=lambda f: order[f.level])

    # 不適用類別（書籍／影音／課程、寵物用品）：不套用人用商品的廣告規定，也不做處分紀錄與許可證查核
    out_of_scope = cat.primary in kb.scope_notes
    if out_of_scope:
        findings = [f for f in findings if f.level == "ok"]
    records = [] if out_of_scope else match_violation_records(req.title, req.seller, kb, demo=req.demo)
    health_food = None if out_of_scope else check_health_food(req.title, req.text, kb, demo=req.demo)
    raw_checks = [] if out_of_scope else check_licenses(cat.primary, cat.strong) + check_ad_approval(active, req.text)
    checks = [{**c, "law": _law_dict(kb.laws[c["law"]])} for c in raw_checks]

    if unlicensed:
        for f in findings:
            if f.law in ("DRUG-69", "MD-46"):
                f.reason += " （頁面未見藥品／醫療器材許可證字號，所以依一般商品標準判斷；若確為合法藥品或醫療器材，則不在此限。）"

    # 自稱健康食品但頁面未見許可字號：依一般食品標準判斷，並說明「若確有許可則依核准範圍」
    if health_food and health_food["status"] == "no_number":
        for f in findings:
            if f.level in ("red", "yellow") and (f.law or "").startswith(("RULE-", "FSA-")):
                f.reason += " （頁面自稱健康食品但未見許可字號，所以依一般食品標準判斷；若確有健康食品許可，且說法在核准範圍內，則不在此限。）"

    reds = sum(f.level == "red" for f in findings)
    yellows = sum(f.level == "yellow" for f in findings)
    infos = sum(f.level == "info" for f in findings)
    if out_of_scope:
        risk = "na"          # 不適用：介面上不顯示紅黃綠燈，避免被誤解成「檢查過、沒問題」
    elif reds:
        risk = "red"
    elif yellows or records or any(c["level"] == "warn" for c in checks):
        # 「健康食品未見許可字號」只提醒查詢、不影響燈號；藥品／醫材完全沒有許可證字號則列為警示（黃燈）
        risk = "yellow"
    else:
        risk = "green"

    result = {
        "risk": risk,
        "category": cat.to_dict(kb),
        "summary": kb.scope_notes[cat.primary] if out_of_scope else _summary(risk, reds, yellows, infos, records, health_food, checks),
        "counts": {"red": reds, "yellow": yellows, "info": infos, "ok": sum(f.level == "ok" for f in findings),
                   "sentences": len(units), "ai_checked": len(ai_queue) if ai_on else 0},
        "findings": [_serialize(f, active, req.demo) for f in findings],
        "checks": checks,
        "records": records,
        "health_food": health_food,
        "report_channels": REPORT_CHANNELS,
        "ai_enabled": ai.enabled,   # 後端是否設定了 AI 金鑰
        "ai_used": ai_on,           # 這次分析是否真的用了 AI
        "disclaimer": DISCLAIMER,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000),
    }
    _cache[key] = result
    if len(_cache) > CACHE_SIZE:
        _cache.popitem(last=False)
    return result


def _summary(risk: str, reds: int, yellows: int, infos: int, records: list, health_food: dict | None,
             checks: list | None = None) -> str:
    check_note = f"另有 {infos} 處說法需對照許可證核准的功效。" if infos else ""
    if health_food and health_food["status"] == "no_number":
        check_note += "頁面自稱健康食品，但文字中未見許可字號，請查詢確認。"
    if risk == "green":
        return "未發現明顯可疑宣稱。" + check_note
    parts = []
    if reds:
        parts.append(f"{reds} 處疑似醫療效能")
    if yellows:
        parts.append(f"{yellows} 處疑似誇大")
    if records:
        parts.append("賣家／產品疑似有處分紀錄")
    for c in checks or []:
        if c["level"] == "warn":
            parts.append(f"頁面未見{c['title']}")
    return ("、".join(parts) + "。" if parts else "") + check_note


@app.post("/feedback")
def feedback(req: FeedbackRequest):
    """使用者回報誤判／漏判，累積成測試集以持續降低誤報。"""
    entry = {**req.model_dump(), "time": datetime.now().isoformat(timespec="seconds")}
    with open(FEEDBACK_FILE, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return {"ok": True}
