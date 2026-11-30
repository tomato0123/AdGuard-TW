"""匯入食藥署／衛生局開放資料（違規廣告、健康食品許可）到 data/imported.json。

開放資料的欄位名稱會改版，所以這支腳本不寫死網址，而是讀你從開放資料平台下載的 CSV 或 JSON，
再用參數指定欄位對應。下載後先打開檔案看欄位名稱，再填入 --map。

範例：
  # 違規食品廣告（欄位名稱依實際下載檔案調整）
  python scripts/import_open_data.py violations 下載的檔案.csv \
      --map product=產品名稱 company=廠商名稱 law=違規法條 date=刊播日期 agency=處分機關 claim=違規情節

  # 健康食品許可
  python scripts/import_open_data.py permits 下載的檔案.csv \
      --map name=中文品名 permit=許可證字號 claim=保健功效

匯入後重新啟動後端即會載入。law 欄位若是文字（例如「食品安全衛生管理法第28條第1項」），
會自動轉成系統內的法條代碼；轉不出來的保留原文。
"""
import argparse
import csv
import json
import re
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "data" / "imported.json"


def read_rows(path: Path) -> list[dict]:
    if path.suffix.lower() == ".json":
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, list) else next(v for v in data.values() if isinstance(v, list))
    for enc in ("utf-8-sig", "cp950", "big5"):
        try:
            with open(path, encoding=enc, newline="") as f:
                return list(csv.DictReader(f))
        except UnicodeDecodeError:
            continue
    raise ValueError("無法判斷檔案編碼")


def law_code(text: str) -> str:
    t = text or ""
    if "化粧品" in t:
        return "COS-10-2" if ("醫療" in t or re.search(r"10\s*條\s*第?\s*2\s*項", t)) else "COS-10-1"
    if re.search(r"28\s*條\s*第?\s*2\s*項", t) or "醫療效能" in t:
        return "FSA-28-2"
    if "28" in t:
        return "FSA-28-1"
    return t


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("kind", choices=["violations", "permits"])
    ap.add_argument("file", type=Path)
    ap.add_argument("--map", nargs="+", required=True, help="系統欄位=檔案欄位")
    ap.add_argument("--source", default="食藥署開放資料")
    ap.add_argument("--url", default="https://data.fda.gov.tw/", help="原始資料連結")
    args = ap.parse_args()

    mapping = dict(m.split("=", 1) for m in args.map)
    rows = read_rows(args.file)
    out = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else {}

    items = []
    for r in rows:
        item = {k: str(r.get(col, "")).strip() for k, col in mapping.items()}
        item["source"] = args.source
        if args.kind == "violations":
            if not item.get("product"):
                continue
            item["law"] = law_code(item.get("law", ""))
            item.setdefault("url", args.url)
            item.setdefault("company", "")
            item.setdefault("claim", "")
        elif not item.get("name"):
            continue
        items.append(item)

    key = "violation_records" if args.kind == "violations" else "health_food_permits"
    out[key] = items
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"已匯入 {len(items)} 筆到 {OUT}（{key}）")


if __name__ == "__main__":
    main()
