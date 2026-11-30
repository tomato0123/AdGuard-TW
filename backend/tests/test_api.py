import os

os.environ["DISABLE_AI"] = "1"

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402

client = TestClient(app)


def test_health():
    r = client.get("/health").json()
    assert r["ok"] and r["ai_enabled"] is False


def test_red_and_allowed():
    r = client.post("/analyze", json={
        "title": "纖暢酵素飲 30包入",
        "text": "每天一包幫助降血糖。調整體質，使排便順暢。天然排毒配方。",
        "demo": True,   # 處分紀錄是示範資料，只在示範模式顯示
    }).json()
    assert r["risk"] == "red"
    phrases = {f["phrase"]: f["level"] for f in r["findings"]}
    assert phrases["降血糖"] == "red"
    assert phrases["排毒"] == "yellow"
    assert phrases["調整體質"] == "ok"
    assert r["records"] and r["records"][0]["label"] == "疑似同一產品"
    red = next(f for f in r["findings"] if f["level"] == "red")
    assert red["law"]["id"] == "RULE-5-2"


def test_green_page():
    r = client.post("/analyze", json={"title": "有機燕麥片", "text": "嚴選澳洲燕麥，口感香濃。每包500公克。"}).json()
    assert r["risk"] == "green"
    assert not r["records"]


def test_health_food_claim_without_permit():
    r = client.post("/analyze", json={"title": "超讚健康食品魚油", "text": "國家認證健康食品"}).json()
    assert r["health_food"]["status"] == "no_number"   # 沒有許可字號：提醒查詢，不直接判紅燈
    assert r["risk"] == "green" and "未見許可字號" in r["summary"]   # 只提醒查詢，不影響燈號


def test_permitted_health_food():
    r = client.post("/analyze", json={"title": "示範紅麴膠囊 60粒", "text": "健康食品認證", "demo": True}).json()
    assert r["health_food"]["status"] == "permitted"


# ---- 使用者可關閉 AI：use_ai=False 時不得呼叫 AI，也不讀圖片 ----

def _with_fake_ai(monkeypatch):
    from app.llm import AIResult, ImageText
    from app.main import ai
    from app.providers import Provider

    class Fake(Provider):
        name, model = "fake", "fake-1"

        def __init__(self):
            self.calls = []

        async def structured(self, schema, system, text, image=None, max_tokens=4000):
            self.calls.append(schema.__name__)
            return AIResult(findings=[]) if schema is AIResult else ImageText(lines=["圖上的字"])

    fake = Fake()
    monkeypatch.setattr(ai, "provider", fake)
    return fake


PAYLOAD = {"title": "有機燕麥片", "text": "每天喝很有感覺，睡得好。", "images": [{"data": "AAAA", "media_type": "image/png"}]}


def test_use_ai_false_never_calls_ai(monkeypatch):
    fake = _with_fake_ai(monkeypatch)
    r = client.post("/analyze", json={**PAYLOAD, "use_ai": False}).json()
    assert fake.calls == []
    assert r["ai_enabled"] is True and r["ai_used"] is False
    assert r["counts"]["ai_checked"] == 0


def test_use_ai_true_calls_ai_and_reports_it(monkeypatch):
    fake = _with_fake_ai(monkeypatch)
    r = client.post("/analyze", json={**PAYLOAD, "text": "每天喝很有感覺，睡得好。另一句。", "use_ai": True}).json()
    assert fake.calls, "預期會呼叫 AI"
    assert r["ai_used"] is True


def test_no_provider_reports_ai_not_enabled():
    r = client.post("/analyze", json={"title": "有機燕麥片", "text": "口感香濃。"}).json()
    assert r["ai_enabled"] is False and r["ai_used"] is False


def test_results_with_and_without_ai_are_cached_separately(monkeypatch):
    fake = _with_fake_ai(monkeypatch)
    body = {**PAYLOAD, "text": "快取測試用的文案，睡得好嗎？"}
    client.post("/analyze", json={**body, "use_ai": True})
    n = len(fake.calls)
    r = client.post("/analyze", json={**body, "use_ai": False}).json()
    assert len(fake.calls) == n and r["ai_used"] is False   # 不會拿到先前「有用 AI」的快取結果
