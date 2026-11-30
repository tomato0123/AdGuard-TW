"""從「全國法規資料庫」官方開放資料同步法條原文與附件，寫入 data/legal_corpus.json。

為什麼不手打或請 AI 整理：法條原文必須逐字來自官方。這支程式只做下載、擷取、存檔，
不改寫任何文字；每個附件另存 SHA-256，之後可重新下載比對。

資料來源（官方開放資料，GET 下載 zip）：
  法律  https://law.moj.gov.tw/api/Ch/Law/JSON
  命令  https://law.moj.gov.tw/api/Ch/Order/JSON   （認定準則屬「命令」）

用法：
  python scripts/sync_laws.py                      # 下載並更新
  python scripts/sync_laws.py --law-zip a.zip --order-zip b.zip   # 使用已下載的檔案
  python scripts/sync_laws.py --check              # 只檢查現有 corpus 是否仍與官方一致，不寫檔

需要 PyMuPDF（pip install pymupdf）來讀附件 PDF。
"""
from __future__ import annotations

import argparse
import ast
import datetime as dt
import hashlib
import io
import json
import re
import sys
import time
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.annex import parse_annex  # noqa: E402

DATA = ROOT / "data"
SOURCES = DATA / "legal_sources.json"
CORPUS = DATA / "legal_corpus.json"
ATTACH_URL = "https://law.moj.gov.tw/LawClass/LawGetFile.ashx?FileId={}"
LAW_PAGE = "https://law.moj.gov.tw/LawClass/LawAll.aspx?pcode={}"
UA = {"User-Agent": "legal-corpus-sync/1.0"}


def http_get(url: str, tries: int = 8, wait: float = 8.0) -> bytes:
    """官方伺服器在重新產生資料時會暫時回 500，等一下重試即可。"""
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=180) as r:
                return r.read()
        except Exception as e:  # noqa: BLE001
            last = e
            print(f"  下載失敗（{i + 1}/{tries}）：{e}", file=sys.stderr)
            time.sleep(wait)
    raise RuntimeError(f"無法下載 {url}：{last}")


def load_dataset(zip_bytes: bytes) -> tuple[dict, str]:
    z = zipfile.ZipFile(io.BytesIO(zip_bytes))
    name = next(n for n in z.namelist() if n.lower().endswith(".json"))
    data = json.loads(z.read(name).decode("utf-8-sig"))
    key = next(k for k in data if k != "UpdateDate")
    by = {l["LawURL"].split("pcode=")[-1]: l for l in data[key]}
    return by, str(data.get("UpdateDate", ""))


def literal(v):
    return v if isinstance(v, list) else ast.literal_eval(v or "[]")


def article_key(no: str) -> str:
    """'第 28 條' → '28'；'第 66-1 條' → '66-1'"""
    m = re.search(r"第\s*([\d\-]+)\s*條", no)
    return m.group(1) if m else ""


def pdf_text(pdf: bytes) -> str:
    try:
        import pymupdf  # type: ignore
    except ImportError:
        import fitz as pymupdf  # type: ignore
    doc = pymupdf.open(stream=pdf, filetype="pdf")
    return "".join(page.get_text() for page in doc).replace("\r", "")


def build(law_zip: bytes, order_zip: bytes, old_annexes: dict | None = None) -> dict:
    cfg = json.loads(SOURCES.read_text(encoding="utf-8"))
    laws_by, laws_upd = load_dataset(law_zip)
    orders_by, orders_upd = load_dataset(order_zip)
    corpus = {
        "meta": {
            "source": "全國法規資料庫開放資料（法務部）",
            "api": cfg["datasets"],
            "law_dataset_update": laws_upd,
            "order_dataset_update": orders_upd,
            "synced_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
            "zip_sha256": {
                "law": hashlib.sha256(law_zip).hexdigest(),
                "order": hashlib.sha256(order_zip).hexdigest(),
            },
            "note": "text 欄位為官方原文，未經改寫。附件文字由官方 PDF 以 PyMuPDF 抽出，sha256 為 PDF 檔案雜湊。",
        },
        "laws": {},
    }
    for item in cfg["laws"]:
        pcode = item["pcode"]
        src = (laws_by if item["kind"] == "law" else orders_by).get(pcode)
        if src is None:
            raise SystemExit(f"官方資料中找不到 {pcode}（{item['name']}）")
        if src["LawName"] != item["name"]:
            raise SystemExit(f"法規名稱不符：{pcode} 官方為「{src['LawName']}」，設定為「{item['name']}」")
        arts = {article_key(a["ArticleNo"]): a for a in literal(src["LawArticles"]) if a["ArticleNo"]}
        entry = {
            "name": src["LawName"], "kind": item["kind"], "pcode": pcode,
            "modified": src.get("LawModifiedDate", ""),
            "url": LAW_PAGE.format(pcode), "articles": {}, "annexes": [],
        }
        for key in item["articles"]:
            a = arts.get(key)
            if a is None:
                raise SystemExit(f"{src['LawName']} 找不到第 {key} 條")
            text = "\n".join(l.rstrip() for l in a["ArticleContent"].replace("\r", "").strip().split("\n"))
            entry["articles"][key] = {
                "no": re.sub(r"\s+", "", a["ArticleNo"]), "text": text,
                "url": f"https://law.moj.gov.tw/LawClass/LawSingle.aspx?pcode={pcode}&flno={key}",
            }
        official_files = {x["FileURL"].split("FileId=")[-1].split("&")[0]: x
                          for x in literal(src.get("LawAttachements"))}
        for ann in item.get("annexes", []):
            fid = ann["file_id"]
            if fid not in official_files:
                raise SystemExit(f"{src['LawName']} 的官方附件清單沒有 FileId={fid}")
            print(f"  下載附件 {src['LawName'][:12]}… {ann['label']}")
            pdf = http_get(ATTACH_URL.format(fid))
            parsed = parse_annex(pdf_text(pdf), ann["mode"])
            entry["annexes"].append({
                "label": ann["label"], "file_id": fid,
                "file_name": official_files[fid]["FileName"],
                "url": ATTACH_URL.format(fid),
                "sha256": hashlib.sha256(pdf).hexdigest(),
                "mode": ann["mode"], **parsed,
            })
        corpus["laws"][pcode] = entry
    return corpus


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--law-zip", type=Path)
    ap.add_argument("--order-zip", type=Path)
    ap.add_argument("--check", action="store_true", help="只比對、不寫檔")
    args = ap.parse_args()

    cfg = json.loads(SOURCES.read_text(encoding="utf-8"))
    print("取得官方資料…")
    law_zip = args.law_zip.read_bytes() if args.law_zip else http_get(cfg["datasets"]["law"])
    order_zip = args.order_zip.read_bytes() if args.order_zip else http_get(cfg["datasets"]["order"])
    new = build(law_zip, order_zip)

    if args.check:
        old = json.loads(CORPUS.read_text(encoding="utf-8"))
        diffs = []
        for pc, ent in new["laws"].items():
            for k, a in ent["articles"].items():
                o = old["laws"].get(pc, {}).get("articles", {}).get(k)
                if not o or o["text"] != a["text"]:
                    diffs.append(f"{ent['name']} 第{k}條 與官方現行版本不同")
            for ann in ent["annexes"]:
                o = next((x for x in old["laws"].get(pc, {}).get("annexes", []) if x["file_id"] == ann["file_id"]), None)
                if not o or o["sha256"] != ann["sha256"]:
                    diffs.append(f"{ent['name']} {ann['label']} 與官方現行版本不同")
        print("\n".join(diffs) if diffs else "✓ 全部與官方現行版本一致")
        sys.exit(1 if diffs else 0)

    CORPUS.write_text(json.dumps(new, ensure_ascii=False, indent=1), encoding="utf-8")
    n_art = sum(len(e["articles"]) for e in new["laws"].values())
    n_item = sum(len(a["items"]) for e in new["laws"].values() for a in e["annexes"])
    print(f"已寫入 {CORPUS}：{len(new['laws'])} 部法規、{n_art} 條條文、{n_item} 項附件詞句")


if __name__ == "__main__":
    main()
