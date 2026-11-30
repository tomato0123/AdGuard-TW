"""用假的 AI 提供者測試 AI 層的流程與引用驗證（不需金鑰、不花錢）。"""
import asyncio

from app.kb import get_kb
from app.llm import AIFinding, AIResult, ClaimAI, ImageText
from app.providers import Provider
from app.retrieval import CaseRetriever


class FakeProvider(Provider):
    name = "fake"

    def __init__(self, result):
        self.result = result
        self.calls = []

    async def structured(self, schema, system, text, image=None, max_tokens=4000):
        self.calls.append((schema, text, image))
        return self.result


def make_ai(result):
    kb = get_kb()
    ai = ClaimAI(kb, CaseRetriever(kb))
    ai.provider = FakeProvider(result)
    return ai


def test_citation_verification_drops_bad_findings():
    sentences = [("醫師推薦，修復受損肝細胞", "text", None), ("口感酸甜", "text", None)]
    result = AIResult(findings=[
        AIFinding(sentence_index=0, phrase="修復受損肝細胞", level="red", law_id="RULE-5-1", reason="涉及治療", case_ids=["C-005", "C-999"]),
        AIFinding(sentence_index=0, phrase="不存在的字", level="red", law_id="RULE-5-1", reason="x", case_ids=[]),
        AIFinding(sentence_index=0, phrase="醫師推薦", level="yellow", law_id="FAKE-LAW", reason="x", case_ids=[]),
        AIFinding(sentence_index=5, phrase="口感", level="yellow", law_id="RULE-4-1-1", reason="x", case_ids=[]),
        AIFinding(sentence_index=1, phrase="口感酸甜", level="none", law_id="RULE-4-1-1", reason="x", case_ids=[]),
    ])
    out = asyncio.run(make_ai(result).judge(sentences, ["food"]))
    assert [f.phrase for f in out] == ["修復受損肝細胞"]
    assert out[0].stage == "ai" and out[0].law == "RULE-5-1"
    # 只保留檢索時真的給過模型的案例
    assert "C-999" not in out[0].case_ids


def test_allowed_phrase_never_flagged_by_ai():
    result = AIResult(findings=[
        AIFinding(sentence_index=0, phrase="促進新陳代謝", level="yellow", law_id="RULE-4-1-3", reason="x", case_ids=[])])
    assert asyncio.run(make_ai(result).judge([("促進新陳代謝好輕盈", "text", None)], ["food"])) == []


def test_read_image():
    ai = make_ai(ImageText(lines=["7天排毒", " ", "穩定血糖"]))
    lines = asyncio.run(ai.read_image({"data": "AAAA", "media_type": "image/png", "url": "http://localhost/x.png"}))
    assert lines == ["7天排毒", "穩定血糖"]
    # 非 https 又沒有 base64 的圖不送出
    assert asyncio.run(ai.read_image({"url": "http://localhost/x.png"})) == []


def test_ai_cannot_cite_law_outside_product_category():
    """AI 對食品引用了化粧品法條 → 丟棄；同一句對化粧品引用化粧品法條 → 保留。"""
    result = AIResult(findings=[
        AIFinding(sentence_index=0, phrase="細胞再生", level="yellow", law_id="COS-10-1", reason="x", case_ids=[])])
    sentences = [("擦了細胞再生", "text", None)]
    assert asyncio.run(make_ai(result).judge(sentences, ["food"])) == []
    out = asyncio.run(make_ai(result).judge(sentences, ["cosmetic"]))
    assert [f.law for f in out] == ["COS-10-1"] and out[0].product_category == "cosmetic"


def test_ai_findings_on_permitted_health_food_become_checks(monkeypatch):
    """有許可字號的健康食品：AI 判為超出許可範圍（HFA-14-1）的說法，改列為「需核對」。"""
    import os
    os.environ["DISABLE_AI"] = "1"
    from fastapi.testclient import TestClient
    from app.main import ai, app

    result = AIResult(findings=[
        AIFinding(sentence_index=0, phrase="促進血液循環", level="yellow", law_id="HFA-14-1", reason="可能超出範圍", case_ids=[])])
    monkeypatch.setattr(ai, "provider", FakeProvider(result))
    r = TestClient(app).post("/analyze", json={
        "title": "某某魚油 衛部健食字第A00123號", "text": "每天兩顆促進血液循環好有感", "use_ai": True}).json()
    f = next(f for f in r["findings"] if f["phrase"] == "促進血液循環")
    assert f["level"] == "info" and r["risk"] == "green"
