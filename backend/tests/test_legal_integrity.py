"""法條引用的完整性：每段引用都必須是官方條文的逐字片段。

這些測試保證「畫面上顯示的法條原文」確實來自全國法規資料庫，而不是手打或被改寫。
（kb.py 載入時已強制檢查；這裡再獨立驗證一次，並檢查資料來源紀錄。）
"""
import json
import re
from pathlib import Path

from app.kb import DATA_DIR, get_kb

CORPUS = json.loads((DATA_DIR / "legal_corpus.json").read_text(encoding="utf-8"))
LAWS = json.loads((DATA_DIR / "laws.json").read_text(encoding="utf-8"))["laws"]
norm = lambda s: re.sub(r"\s+", "", s)  # noqa: E731


def test_every_quote_is_verbatim_from_official_text():
    for lid, e in LAWS.items():
        art = CORPUS["laws"][e["law"]]["articles"][e["article"]]["text"]
        assert norm(e["quote"]) in norm(art), f"{lid} quote 不在官方條文中"
        if e.get("lead"):
            assert norm(e["lead"]) in norm(art), f"{lid} lead 不在官方條文中"
        for p in e.get("penalty", []):
            pa = CORPUS["laws"][p.get("law", e["law"])]["articles"][p["article"]]["text"]
            assert norm(p["quote"]) in norm(pa), f"{lid} 罰則引用不在官方條文中"


def test_corpus_names_match_registry():
    registry = json.loads((DATA_DIR / "legal_sources.json").read_text(encoding="utf-8"))["laws"]
    for item in registry:
        entry = CORPUS["laws"][item["pcode"]]
        assert entry["name"] == item["name"]
        assert set(item["articles"]) == set(entry["articles"]), f"{item['name']} 的條號與設定不一致"
        assert entry["url"].startswith("https://law.moj.gov.tw/")


def test_annex_files_are_recorded_with_hash():
    for entry in CORPUS["laws"].values():
        for ann in entry["annexes"]:
            assert re.fullmatch(r"[0-9a-f]{64}", ann["sha256"])
            assert ann["url"].startswith("https://law.moj.gov.tw/LawClass/LawGetFile.ashx")
            assert ann["items"], f"{entry['name']} {ann['label']} 沒有解析出任何項目"


def test_metadata_records_source_and_dataset_date():
    meta = CORPUS["meta"]
    assert "全國法規資料庫" in meta["source"]
    assert meta["law_dataset_update"] and meta["synced_at"]


def test_a_tampered_quote_is_rejected(monkeypatch):
    """把引用改一個字，載入就必須失敗（代表檢查真的有在運作）。"""
    import pytest
    from app import kb as kbmod

    raw = json.loads((DATA_DIR / "laws.json").read_text(encoding="utf-8"))["laws"]
    raw["FSA-28-2"] = {**raw["FSA-28-2"], "quote": "食品得為醫療效能之標示、宣傳或廣告。"}  # 「不得」被改成「得」
    with pytest.raises(kbmod.KBError):
        kbmod._build_laws(raw, CORPUS)


def test_category_laws_and_rules_reference_existing_laws():
    kb = get_kb()
    for c in kb.categories.values():
        for lid in c.laws:
            assert lid in kb.laws
    for rule in kb.violations:
        for cat, ap in rule.applies.items():
            assert ap["law"] in kb.laws and cat in kb.categories
            # 規則引用的法條必須屬於該商品類別，否則會出現「對化粧品引用食品法條」
            assert ap["law"] in kb.categories[cat].laws, f"{rule.id} 對 {cat} 引用了不屬於該類別的法條 {ap['law']}"


def test_every_law_has_source_url_and_plain_explanation():
    kb = get_kb()
    for law in kb.laws.values():
        assert law.url.startswith("https://law.moj.gov.tw/LawClass/LawSingle.aspx?pcode=")
        assert law.plain
        assert law.penalty or law.parent or law.id in {"RULE-3", "RULE-4-3", "CRULE-4", "DRUG-24", "MD-6", "CPA-22"}, law.id
