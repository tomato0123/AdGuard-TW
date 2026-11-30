"""商品分類，以及「同一句話對不同類別引用不同法條」。"""
from app.classify import classify
from app.kb import get_kb
from app.rules import match_rules

kb = get_kb()


def flagged(text, cats):
    fs, _ = match_rules(text, kb, cats)
    return {f.phrase: (f.level, f.law) for f in fs if f.level != "ok"}


def test_classify_user_screenshot_case_is_cosmetic():
    r = classify(kb, "【Dr.Groot】PDRN逆齡頭皮滾珠精華15ml", "")
    assert r.primary == "cosmetic" and r.label == "化粧品"


def test_classify_other_categories():
    assert classify(kb, "纖暢酵素飲 30包入", "").primary == "food"
    assert classify(kb, "魚油 衛部健食字第A00001號", "").primary == "health_food"
    assert classify(kb, "強效止痛藥膏 衛署藥製字第012345號", "").primary == "drug"
    assert classify(kb, "電子血壓計 衛部醫器製字第001234號", "").primary == "medical_device"
    assert classify(kb, "不鏽鋼保溫杯 500ml", "").primary == "general"


def test_negated_health_food_is_not_health_food():
    r = classify(kb, "綜合維他命錠劑", "本產品非健康食品，請依建議量食用")
    assert r.primary == "food"


def test_manual_override_wins():
    r = classify(kb, "纖暢酵素飲", "", override="cosmetic")
    assert r.primary == "cosmetic" and r.overridden


def test_same_word_different_law_per_category():
    # 「逆齡」：一般食品屬改變生理功能；化粧品不在附件一／四，不應引用食品法條
    assert flagged("喝了逆齡", ["food"]) == {"逆齡": ("yellow", "RULE-4-1-3")}
    assert flagged("喝了逆齡", ["health_food"]) == {"逆齡": ("info", "HFA-14-1")}   # 健康食品：需對照核准功效
    assert flagged("擦了逆齡", ["cosmetic"]) == {}


def test_cosmetic_uses_official_annex_phrases():
    out = flagged("擦了可以活化毛囊，還能除疤", ["cosmetic"])
    assert out["活化毛囊"] == ("yellow", "CRULE-3-4")   # 化粧品準則附件一
    assert out["除疤"] == ("red", "CRULE-5-1")          # 化粧品準則附件四


def test_cosmetic_never_cites_food_laws():
    kb_laws = kb.categories["cosmetic"].laws
    for text in ["活化毛囊", "降血糖", "保證有效", "消炎", "瘦身"]:
        for phrase, (level, law) in flagged(text, ["cosmetic"]).items():
            assert law in kb_laws, f"{text} → {law}"


def test_medical_claim_on_ordinary_goods_cites_pharmaceutical_affairs_act():
    out = flagged("改善失眠", ["general"])
    assert out["改善失眠"][1] == "DRUG-69"


def test_endorsement_only_matters_for_drug_and_device():
    assert flagged("醫師推薦", ["drug"])["醫師推薦"][1] == "DRUG-68-1"
    assert flagged("醫師推薦", ["medical_device"])["醫師推薦"][1] == "MD-45-1"
    assert flagged("醫師推薦", ["food"]) == {}


def test_official_allowed_phrase_is_not_flagged_and_explained():
    fs, _ = match_rules("使排便順暢、促進新陳代謝", kb, ["food"])
    ok = {f.phrase: f for f in fs if f.level == "ok"}
    assert "使排便順暢" in ok and ok["使排便順暢"].law == "RULE-4-3"
    assert not [f for f in fs if f.level != "ok"]


def test_annex2_nutrient_claim_is_allowed_but_conditional():
    fs, _ = match_rules("維生素C具抗氧化作用", kb, ["food"])
    assert not [f for f in fs if f.level != "ok"]
    cond = [f for f in fs if f.level == "ok" and f.conditional]
    assert cond and "含量" in cond[0].note


def test_violation_inside_longer_allowed_phrase_is_not_flagged():
    # 官方附件二「促進膠原蛋白的形成，有助於傷口癒合」是維生素C的允許說法
    fs, _ = match_rules("促進膠原蛋白的形成，有助於傷口癒合", kb, ["food"])
    assert not [f for f in fs if f.level != "ok"]
