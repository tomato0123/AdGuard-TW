"""用官方裁處案件（tests/official_cases.json）評估召回率：衛生局認定違規的文案，系統抓到幾成。

只用規則比對（不呼叫 AI），結果可重現、不花錢。
用法：python scripts/evaluate_official.py [輸出報告路徑] [案例檔，預設 tests/official_cases.json]
"""
import collections
import json
import os
import sys
from pathlib import Path

os.environ["DISABLE_AI"] = "1"
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402


def kind(case: dict) -> str:
    v = case.get("違規情節", "")
    if "醫療效能" in v:
        return "醫療效能"
    if "化粧品" in v or "化妝品" in v:
        return "化粧品"
    if "藥" in v or "醫療器材" in v:
        return "藥物／醫材"
    if "健康食品" in v:
        return "健康食品"
    return "不實誇張"


def main():
    src = Path(sys.argv[2]) if len(sys.argv) > 2 else ROOT / "tests" / "official_cases.json"
    cases = json.loads(src.read_text(encoding="utf-8"))["cases"]
    client = TestClient(app)
    by = collections.defaultdict(lambda: [0, 0])
    lines, misses = [], []
    for c in cases:
        r = client.post("/analyze", json={"title": c["違規產品"], "text": "", "use_ai": False}).json()
        flagged = [f for f in r["findings"] if f["level"] in ("red", "yellow")]
        checks = [f for f in r["findings"] if f["level"] == "info"]
        hit = bool(flagged) or r["risk"] in ("red", "yellow")
        k = kind(c)
        by[k][0] += hit
        by[k][1] += 1
        row = (f"{'✓' if hit else '✗'} [{r['category']['label']}] {c['違規產品'][:46]}"
               f"  ← {c.get('違規情節', '')[:24]}"
               f"  → {[f['phrase'] for f in flagged][:4]}{' 需核對:' + str([f['phrase'] for f in checks]) if checks else ''}")
        lines.append(row)
        if not hit:
            misses.append(row)
    total_hit = sum(v[0] for v in by.values())
    out = [f"官方裁處案件 {len(cases)} 筆，規則比對抓到 {total_hit} 筆（{total_hit / len(cases):.0%}）", "依違規情節："]
    out += [f"  {k}：{h}/{n}（{h / n:.0%}）" for k, (h, n) in sorted(by.items())]
    out += ["", "漏判：", *misses, "", "全部：", *lines]
    text = "\n".join(out)
    path = sys.argv[1] if len(sys.argv) > 1 else None
    if path:
        Path(path).write_text(text, encoding="utf-8")
    else:
        print(text)


if __name__ == "__main__":
    main()
