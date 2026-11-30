"""在真實購物網站測試時發現的誤判，固定成回歸測試。

文字取自實際頁面（博客來、PChome 24h），只保留與判斷有關的片段。
"""
import os

os.environ["DISABLE_AI"] = "1"

from fastapi.testclient import TestClient  # noqa: E402

from app.classify import classify  # noqa: E402
from app.kb import get_kb  # noqa: E402
from app.main import app  # noqa: E402
from app.rules import match_rules  # noqa: E402

client = TestClient(app)
kb = get_kb()

BOOK_BLURB = ("肉菜冷飯定時定量飲食，讓你穩血糖、降三高、減體重！緩解糖尿病、遠離憂鬱、抗老防失智。"
              "治療糖尿病不必吃藥，預防糖尿病的飲食法。")
BOOK_META = "出版社：晨星\n出版日期：2022/05/12\n語言：繁體中文\nISBN：9786263201156"


def analyze(**kw):
    return client.post("/analyze", json=kw).json()


def test_book_with_disease_blurb_is_media_and_not_flagged():
    r = analyze(title="369排毒飲食聖經", text=BOOK_BLURB + "\n" + BOOK_META)
    assert r["category"]["primary"] == "media"
    assert not [f for f in r["findings"] if f["level"] != "ok"]
    assert r["risk"] == "na" and "資訊類商品" in r["summary"]   # 不適用，不顯示綠燈
    assert r["checks"] == [] and r["records"] == [] and r["health_food"] is None


def test_page_type_book_from_structured_data_is_enough():
    r = analyze(title="藥師少女的獨語 16", text=BOOK_BLURB, page_type="book", signals={"ld_types": ["Book"]})
    assert r["category"]["primary"] == "media"
    assert not [f for f in r["findings"] if f["level"] != "ok"]


def test_title_with_medical_words_but_a_book():
    for title in ["藥師少女的獨語", "中藥材圖鑑：嚴選500種中藥材", "健康蔬菜湯：低卡．瘦身．排毒．防癌", "血壓計電路板製作方法"]:
        r = classify(kb, title, "ISBN：9786263201156\n出版社：某出版社")
        assert r.primary == "media", title


def test_manual_override_can_still_force_a_category():
    r = analyze(title="369排毒飲食聖經", text=BOOK_BLURB + BOOK_META, category="food")
    assert r["category"]["primary"] == "food" and r["category"]["overridden"]


def test_secondary_category_needs_strong_evidence():
    # 血壓計壓脈帶頁面：有醫療器材許可字號，只是文字裡有「皮膚」「醫師」，不該再加上藥品、化粧品
    text = "衛部醫器輸字第012345號 壓脈帶 適用於手臂式血壓計 請洽詢醫師 避免直接接觸皮膚 肌膚敏感者請注意"
    r = classify(kb, "OMRON 歐姆龍 原廠血壓計壓脈帶", text)
    assert r.primary == "medical_device" and r.secondary == []


def test_irrelevant_ad_approval_reminders_do_not_appear():
    text = "衛部醫器輸字第012345號 壓脈帶 請洽詢醫師 皮膚 肌膚"
    r = analyze(title="OMRON 歐姆龍 原廠血壓計壓脈帶", text=text)
    assert [c["id"] for c in r["checks"]] == ["device-ad-approval"]


def test_food_additive_antioxidant_in_ingredient_list_is_not_a_claim():
    fs, _ = match_rules("精製魚油[抗氧化劑(d-α生育醇)]、明膠(豬由來)、甘油、抗氧化劑（含大豆）", kb, ["food"])
    assert not [f for f in fs if f.level != "ok"]
    fs, _ = match_rules("強效抗氧化，守護細胞", kb, ["food"])
    assert [f.phrase for f in fs if f.level != "ok"] == ["抗氧化"]


def test_real_supplement_page_without_claims_stays_green():
    text = "每日建議攝取2顆 保存期限：3年 內容物：精製魚油、明膠、甘油 過敏原資訊：本產品含魚類"
    r = analyze(title="大研生醫 EPA 1200 頂級魚油軟膠囊", text=text)
    assert r["category"]["primary"] == "food" and r["risk"] == "green"


# ---- Yahoo購物：標題有「酵素」的洗衣球 vs 真正的酵素保健品 ----

def test_laundry_ball_with_enzyme_in_title_is_not_food():
    title = "白蘭 4X極淨酵素抗病毒洗衣球補充包(30顆/袋)_4入組"
    # 即使沒有麵包屑，標題的「洗衣」也會排除食品分類
    assert classify(kb, title, "").primary == "general"
    r = classify(kb, title, "", page_title=title + " | 洗衣精 | Yahoo購物中心",
                 signals={"breadcrumb": ["居家生活", "清潔/洗衣", "洗衣用品"]})
    assert r.primary == "general"


def test_enzyme_supplement_is_food_with_breadcrumb_even_without_other_signals():
    title = "【我的健康日記】燃切酵素30入 2盒組"
    r = classify(kb, title, "", page_title=title + " | 機能保健 | Yahoo購物中心",
                 signals={"breadcrumb": ["養生/保健/美體/醫療", "保健/維他命", "機能保健"]})
    assert r.primary == "food"


def test_breadcrumb_alone_can_identify_category():
    r = classify(kb, "超強效配方 30入", "", signals={"breadcrumb": ["美妝保養", "臉部保養", "精華液"]})
    assert r.primary == "cosmetic"
    r = classify(kb, "好讀小書", "", signals={"breadcrumb": ["圖書", "中文書", "醫療保健"]})
    assert r.primary == "media"


def test_evidence_claim_variants_are_caught():
    fs, _ = match_rules("實驗證實，7大菌種通過酸鹼考驗", kb, ["food"])
    assert [f.phrase for f in fs if f.level != "ok"] == ["實驗證實"]


# ---- 第二輪真實網站測試（PChome 健康食品、醫療口罩、寵物、痠痛貼布）----

PCHOME_DEVICE_BOILERPLATE = ("消費者使用前應詳閱醫療器材說明書 西藥、醫療器材、含藥化粧品許可證查詢：衛生福利部食品藥物管理署 "
                             "中藥藥品許可證查詢：衛生福利部中醫藥司")


def test_legal_notice_boilerplate_is_not_evidence_of_drug_or_cosmetic():
    r = classify(kb, "CSD 中衛醫療口罩-成人平面", "衛署醫器製字第003210號 " + PCHOME_DEVICE_BOILERPLATE)
    assert r.primary == "medical_device" and r.secondary == []


def test_permit_number_on_page_makes_it_health_food_even_with_supplement_breadcrumb():
    text = "衛部健食字第A00324號 調節血脂 調節血糖 降低膽固醇 衛福部核准 實驗證實"
    r = classify(kb, "funcare 船井 FIP100纖維粉15包X4盒(健康食品-調節血脂/血糖/膽固醇、膳食纖維)", text,
                 signals={"breadcrumb": ["保健食品", "膳食纖維"]})
    assert r.primary == "health_food" and r.strong


def test_legit_health_food_page_is_not_red():
    text = "衛部健食字第A00324號\n一天一包 三效調節：降血脂、穩血糖、顧腸胃\n衛福部核准\n實驗證實"
    r = analyze(title="funcare 船井 FIP100纖維粉(健康食品-調節血脂/血糖)", text=text)
    assert r["category"]["primary"] == "health_food"
    assert r["health_food"]["status"] == "has_number" and "A00324" in r["health_food"]["permit_no"]
    assert r["risk"] == "green"                        # 核准功效只提示核對，不算違規
    assert {f["level"] for f in r["findings"]} <= {"info", "ok"}
    assert r["counts"]["info"] >= 1


def test_health_food_still_red_for_disease_treatment():
    r = analyze(title="某某健康食品 衛部健食字第A00999號", text="衛部健食字第A00999號 可以治療糖尿病")
    assert r["risk"] == "red"


def test_self_declared_health_food_without_number_is_judged_as_food_with_caveat():
    r = analyze(title="杏輝醫藥 蓉憶記膠囊 國家健康食品 (30粒x3盒)", text="延緩衰老 專利成分")
    assert r["category"]["primary"] != "health_food"          # 沒有許可字號，不給健康食品的寬鬆待遇
    assert r["health_food"]["status"] == "no_number"
    f = next(f for f in r["findings"] if f["phrase"] == "延緩衰老")
    assert f["level"] == "yellow" and "若確有健康食品許可" in f["reason"]


def test_pet_products_are_out_of_scope():
    for title in ["毛孩時代 95%頂級深海迷你魚油x3盒 (寵物保健)", "Hills 希爾思 寵物食品 泌尿道毛球控制 成貓"]:
        r = analyze(title=title, text="預防關節炎 降低尿酸 增強免疫力")
        assert r["category"]["primary"] == "pet", title
        assert r["risk"] == "na" and not [f for f in r["findings"] if f["level"] != "ok"]


def test_drug_without_license_number_gets_reminder():
    r = analyze(title="金門一條根 紅外線貼布 痠痛貼布", text="用法用量：貼於患部",
                signals={"breadcrumb": ["醫療保健", "藥品"]})
    assert r["category"]["primary"] == "drug"
    assert "drug-license" in [c["id"] for c in r["checks"]]


def test_demo_records_and_cases_never_shown_on_real_sites():
    r = analyze(title="纖暢酵素飲 30包入", text="每天一包幫助降血糖")
    assert r["records"] == []
    assert all(c.get("source") != "示範資料" for f in r["findings"] for c in f["cases"])
    r = analyze(title="纖暢酵素飲 30包入", text="每天一包幫助降血糖", demo=True)
    assert r["records"]


def test_health_food_with_permit_does_not_get_food_rules_as_secondary():
    text = "衛部健食字第A00324號\n去你的膽固醇，衛福部核准，降低膽固醇最有感"
    r = analyze(title="FIP100纖維粉(健康食品-調節血脂/血糖)", text=text,
                signals={"breadcrumb": ["線上購物", "保健", "船井生醫", "保健食品成份", "膳食纖維"]})
    assert r["category"]["primary"] == "health_food" and r["category"]["secondary"] == []
    assert not [f for f in r["findings"] if f["level"] in ("red", "yellow")]


def test_mandatory_disclaimer_is_not_a_treatment_claim():
    for text in ["本產品不能治療糖尿病，有病者仍需就醫", "本品無法治療失眠", "並非降血糖藥物"]:
        fs, _ = match_rules(text, kb, ["food"])
        assert not [f for f in fs if f.level in ("red", "yellow")], text
    fs, _ = match_rules("可以治療糖尿病", kb, ["food"])
    assert [f.phrase for f in fs if f.level == "red"] == ["治療糖尿病"]


def test_seller_statement_not_a_drug_overrides_breadcrumb():
    text = "用法用量：每日1~2片，貼於需要部位 ※注意事項：7.本產品不以藥品列管"
    r = classify(kb, "金門一條根 紅外線貼布 痠痛貼布10片/包-3入組", text,
                 signals={"breadcrumb": ["線上購物", "保健", "藥品護理", "舒緩用品", "運動酸痛貼布"]})
    assert r.primary != "drug"


def test_fake_health_food_claim_does_not_soften_the_check():
    """冒稱健康食品（沒有字號）的商品，宣稱降血糖仍是紅燈。"""
    r = analyze(title="纖暢酵素飲 30包入｜國家認證健康食品", text="每天一包，幫助降血糖。")
    assert r["risk"] == "red"
    assert r["health_food"]["status"] == "no_number" and "未見許可字號" in r["summary"]


def test_book_title_without_structured_data_is_media():
    r = analyze(title="《糖尿病飲食全書》 營養師教你控血糖", text="本書教你如何吃出好血糖。")
    assert r["category"]["primary"] == "media" and r["risk"] == "na"


def test_pet_probiotic_is_pet_not_food():
    r = analyze(title="貓咪 益生菌 30包", text="調整腸胃，改善軟便。")
    assert r["category"]["primary"] == "pet" and r["risk"] == "na"


def test_prescription_drug_name_is_flagged_under_article_67():
    r = analyze(title="犀利士 正品 速效 一盒4粒")
    assert r["risk"] == "red"
    assert any(f["law"] and f["law"]["id"] == "DRUG-67" for f in r["findings"])
    # 否定說法不算
    r = analyze(title="本產品非威而鋼 瑪卡錠")
    assert not any(f["law"] and f["law"]["id"] == "DRUG-67" for f in r["findings"])


def test_compliant_products_stay_green():
    for title, text in [
        ("DHC 精製魚油(EPA) 30日份 120粒", "營養補給，調整體質。"),
        ("寶拉珍選 2%水楊酸精華液 118ml", "幫助去除老廢角質，使毛孔看起來較細緻，保濕滋潤。"),
        ("船井 健康食品 衛部健食字第A00324號 紅麴膠囊", "經動物實驗結果證實，有助於降低血中總膽固醇。本產品不能取代藥物治療。"),
        ("Panadol 普拿疼 止痛錠 衛署藥製字第012345號", "緩解頭痛、牙痛、生理痛、退燒。"),
        ("歐姆龍 手腕式血壓計 衛部醫器輸字第023456號", "量測血壓、脈搏，適合居家使用。"),
        ("Cetaphil 舒特膚 溫和潔膚乳 473ml", "溫和清潔，不含皂鹼，適合敏感肌膚。"),
        ("膳食纖維粉 30包", "促進腸道蠕動，使排便順暢，幫助消化。"),
    ]:
        assert analyze(title=title, text=text)["risk"] == "green", title
