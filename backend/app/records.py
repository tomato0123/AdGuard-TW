"""處分紀錄比對與健康食品許可查核。結果一律標示為「疑似」，並附原始資料。"""
from __future__ import annotations

import re

from .kb import KnowledgeBase
from .retrieval import name_similarity

MATCH_THRESHOLD = 0.6
_HEALTH_FOOD_CLAIM = re.compile(r"(?<!非)(?<!不是)健康食品|小綠人|健字號")
_PERMIT_NO = re.compile(r"衛[部署]健食[字規]?\s*第?\s*[A-Za-z]?\d{3,}\s*號?")
DEMO = "示範資料"
FDA_LOOKUP = "https://consumer.fda.gov.tw/"


def match_violation_records(product: str, seller: str, kb: KnowledgeBase, demo: bool = False) -> list[dict]:
    """比對處分紀錄。示範資料只在示範頁使用，避免在真實商品頁顯示虛構的處分紀錄。"""
    results = []
    for rec in kb.violation_records:
        if rec.get("source") == DEMO and not demo:
            continue
        p_score = name_similarity(product, rec["product"]) if product else 0.0
        c_score = name_similarity(seller, rec["company"]) if seller else 0.0
        # 以產品名稱為主、廠商名稱為輔
        score = max(p_score, 0.5 * p_score + 0.5 * c_score, 0.7 * c_score)
        if score >= MATCH_THRESHOLD:
            results.append({
                **rec,
                "similarity": round(score, 2),
                "label": "疑似同一產品" if p_score >= MATCH_THRESHOLD else "疑似同一廠商",
                "law_title": kb.laws[rec["law"]].title if rec["law"] in kb.laws else rec["law"],
            })
    results.sort(key=lambda r: -r["similarity"])
    return results[:5]


def check_licenses(primary: str, strong: bool) -> list[dict]:
    """主類別是藥品／醫療器材，卻沒有任何許可證字號：可能根本不是合法的藥品或醫材。
    不直接判違規（字號可能在圖片裡），只提醒查詢。"""
    if strong:
        return []
    if primary == "drug":
        return [{
            "id": "drug-license", "level": "warn", "law": "DRUG-69", "title": "藥品許可證字號",
            "message": "頁面上沒有找到藥品許可證字號（例如「衛署藥製字第○○○○號」）。若這不是合法藥品，就不能宣稱醫療效能。"
                       "建議到食藥署「西藥、醫療器材、含藥化粧品許可證查詢」核對。",
        }]
    if primary == "medical_device":
        return [{
            "id": "device-license", "level": "warn", "law": "MD-46", "title": "醫療器材許可證字號",
            "message": "頁面上沒有找到醫療器材許可證字號（例如「衛部醫器製字第○○○○號」）。若這不是醫療器材，就不能宣稱醫療效能。"
                       "建議到食藥署許可證查詢核對。",
        }]
    return []


_DRUG_AD_NO = re.compile(r"藥廣[^，。\s]{0,6}\d+")
_DEVICE_AD_NO = re.compile(r"醫器廣[^，。\s]{0,6}\d+|醫廣[^，。\s]{0,6}\d+")


def check_ad_approval(active: list, full_text: str) -> list[dict]:
    """藥品、醫療器材的廣告必須事先核准（藥事法第66條、醫療器材管理法第41條）。
    頁面上找不到核准字號時只給「提醒」（info），不影響風險燈號：購物頁不一定是廣告，也可能字號放在別處。"""
    checks = []
    if "drug" in active and not _DRUG_AD_NO.search(full_text or ""):
        checks.append({
            "id": "drug-ad-approval", "level": "info", "law": "DRUG-66",
            "title": "藥物廣告核准字號",
            "message": "頁面上沒有找到藥物廣告核准字號（常見格式如「○○藥廣字第○○○號」）。藥商刊播藥物廣告前須先經衛生主管機關核准，建議向賣家確認。",
        })
    if "medical_device" in active and not _DEVICE_AD_NO.search(full_text or ""):
        checks.append({
            "id": "device-ad-approval", "level": "info", "law": "MD-41",
            "title": "醫療器材廣告核准字號",
            "message": "頁面上沒有找到醫療器材廣告核准字號。醫療器材商刊播廣告前須先申請核准，建議向賣家確認。",
        })
    return checks


def check_health_food(product: str, full_text: str, kb: KnowledgeBase, demo: bool = False) -> dict | None:
    """產品若自稱健康食品，檢查是否有許可。沒自稱就不顯示。

    本機的許可資料庫不完整（目前只有示範資料），所以「資料庫查不到」不能當作「沒有許可」：
    - 頁面有許可字號 → 提供字號與查詢方式（不判違規）
    - 自稱健康食品卻完全沒有許可字號 → 提醒（黃燈），並說明可能在圖片中
    """
    claims = bool(_HEALTH_FOOD_CLAIM.search(product or "")) or bool(_HEALTH_FOOD_CLAIM.search(full_text or ""))
    best, best_score = None, 0.0
    for permit in kb.health_food_permits:
        if permit.get("source") == DEMO and not demo:
            continue
        s = name_similarity(product, permit["name"]) if product else 0.0
        if s > best_score:
            best, best_score = permit, s

    if best and best_score >= MATCH_THRESHOLD:
        return {
            "status": "permitted",
            "permit": best,
            "similarity": round(best_score, 2),
            "message": f"疑似為核可健康食品（{best['permit']}），核可的保健功效為「{best['claim']}」。超出核可範圍的宣稱仍可能違規。",
        }
    m = _PERMIT_NO.search(f"{product} {full_text}")
    if m:
        return {
            "status": "has_number", "permit_no": m.group(0).strip(),
            "message": f"頁面標示健康食品許可字號「{m.group(0).strip()}」。可到食藥署查詢這個字號，核對許可內容與核准的保健功效；"
                       "廣告宣稱的功效不能超出核准範圍。",
            "lookup_url": FDA_LOOKUP,
        }
    if claims:
        return {
            "status": "no_number", "law": "HFA-6",
            "message": "頁面自稱「健康食品」，但文字中沒有看到「衛部健食字第○○○號」這類許可字號（也可能只出現在圖片裡）。"
                       "未經許可不得標示為健康食品，建議到食藥署查詢確認。",
            "lookup_url": FDA_LOOKUP,
        }
    return None
