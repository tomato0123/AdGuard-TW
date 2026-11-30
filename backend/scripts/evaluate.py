"""以測試集計算規則層的召回率與精確率（不呼叫 AI，免費、可在每次改規則後跑）。

用法：  python scripts/evaluate.py
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.kb import get_kb  # noqa: E402
from app.rules import match_rules  # noqa: E402


def main():
    kb = get_kb()
    items = json.loads((ROOT / "tests" / "testset.json").read_text(encoding="utf-8"))["items"]
    tp = fp = fn = tn = level_ok = 0
    errors = []
    for it in items:
        findings, needs_ai = match_rules(it["text"], kb, [it.get("category", "food")])
        flagged = [f for f in findings if f.level in ("red", "yellow", "info")]
        pred = min((f.level for f in flagged), key=lambda l: {"red": 0, "yellow": 1, "info": 2}[l]) if flagged else "ok"
        gold = it["label"]
        if gold != "ok" and pred != "ok":
            tp += 1
            level_ok += pred == gold
            if pred != gold:
                errors.append(f"  等級不同  {it['text']}  標準={gold} 預測={pred}")
        elif gold == "ok" and pred != "ok":
            fp += 1
            errors.append(f"  誤報      [{it.get('category','food')}] {it['text']}  → {[f.phrase for f in flagged]}")
        elif gold != "ok":
            fn += 1
            errors.append(f"  漏判      [{it.get('category','food')}] {it['text']}  {'(會送 AI)' if needs_ai else ''}")
        else:
            tn += 1
    precision = tp / (tp + fp) if tp + fp else 1.0
    recall = tp / (tp + fn) if tp + fn else 1.0
    print(f"測試筆數 {len(items)}｜TP {tp} FP {fp} FN {fn} TN {tn}")
    print(f"精確率 {precision:.1%}｜召回率 {recall:.1%}｜等級一致 {level_ok}/{tp}")
    if errors:
        print("需檢查：")
        print("\n".join(errors))


if __name__ == "__main__":
    main()
