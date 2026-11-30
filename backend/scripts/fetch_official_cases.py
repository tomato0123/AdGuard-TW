"""從食藥署「違規食品、藥物、化粧品廣告民眾查詢系統」抓取官方裁處案件，做成測試集。

這些是主管機關（各縣市衛生局）認定違規、已處分的真實廣告，用來檢驗系統的召回率，
比自己編的測試句更有說服力。只讀取公開的案件詳細頁，每秒最多一筆，避免造成網站負擔。

用法：
  python scripts/fetch_official_cases.py --start 115W7449 --count 120
輸出：tests/official_cases.json
"""
from __future__ import annotations

import argparse
import html
import json
import re
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "tests" / "official_cases.json"
URL = "https://pmds.fda.gov.tw/illegalad/CaseDetail.aspx?ID={}"
FIELDS = ["違規產品", "處分機關", "處分日期", "處分法條", "違規情節", "刊播日期", "刊播媒體", "查處情形"]


def fetch(case_id: str) -> dict | None:
    req = urllib.request.Request(URL.format(case_id), headers={"User-Agent": "Mozilla/5.0 (official-case-testset)"})
    try:
        raw = urllib.request.urlopen(req, timeout=20).read().decode("utf-8", "replace")
    except Exception as e:  # noqa: BLE001
        print(f"  {case_id} 讀取失敗：{e}", file=sys.stderr)
        return None
    body = re.sub(r"<script.*?</script>|<style.*?</style>", "", raw, flags=re.S)
    lines = [l.strip() for l in html.unescape(re.sub(r"<[^>]+>", "\n", body)).split("\n") if l.strip()]
    rec, key = {"id": case_id, "url": URL.format(case_id)}, None
    for line in lines:
        label = line.rstrip("：:").replace("\n", "")
        if label in FIELDS:
            key = label
            rec[key] = ""
        elif line.startswith("違規廠商") or line == "/個人(姓名)：":
            key = "違規廠商"            # 廠商欄（不保存個人姓名，只記是否為個人）
            rec[key] = ""
        elif key:
            rec[key] = (rec[key] + " " + line).strip() if rec[key] else line
            if key in ("違規產品", "查處情形"):   # 產品名稱只取第一行，避免接到廠商名稱
                key = None
    if rec.get("違規廠商", "").startswith("個人"):
        rec["違規廠商"] = "個人"             # 個人賣家不保留姓名、帳號
    return rec if rec.get("違規產品") else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="115W7568", help="最新的案件編號，例如 115W7568，往回抓")
    ap.add_argument("--count", type=int, default=120)
    ap.add_argument("--out", default=str(OUT), help="輸出檔（另抓一批當驗證集時可指定不同檔名）")
    args = ap.parse_args()
    prefix, num = re.match(r"(\D*\d+\D+)(\d+)", args.start).groups()
    cases = []
    for n in range(int(num), int(num) - args.count, -1):
        cid = f"{prefix}{n}"
        rec = fetch(cid)
        if rec:
            cases.append(rec)
        time.sleep(1.0)
    data = {
        "_note": "官方違規廣告案例，取自食藥署違規食品、藥物、化粧品廣告民眾查詢系統（pmds.fda.gov.tw/illegalad）。"
                 "違規產品欄是廣告中的商品標題文字；違規情節是衛生局的認定。",
        "fetched_at": time.strftime("%Y-%m-%d"),
        "cases": cases,
    }
    Path(args.out).write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"已寫入 {len(cases)} 筆到 {args.out}")


if __name__ == "__main__":
    main()
