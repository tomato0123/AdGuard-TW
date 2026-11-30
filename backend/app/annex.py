"""把官方附件 PDF 抽出的文字，解析成逐項清單（保留原文，不改寫）。

三種版面：
  chinese   「一、幫助消化。」（食品準則附件一）
  nutrient  營養素標題＋「一、…。」（食品準則附件二）
  numbered  「1. 詞句、詞句」，可能折行（化粧品準則各附件）
"""
from __future__ import annotations

import re

CN_NUM = "一二三四五六七八九十ㄧ"
RE_CN_ITEM = re.compile(rf"^\s*([{CN_NUM}]+)\s*、\s*(.*)$")
RE_NUM_ITEM = re.compile(r"^\s*(\d{1,2})\s*[.．](?!\d)\s*(.*)$")  # 「0.3%」不是項目編號
RE_PAGE_NO = re.compile(r"^\s*\d{1,3}\s*$")
RE_NOTE = re.compile(r"^\s*註")
RE_PAREN_GROUP = re.compile(r"^\s*[（(][一二三四五六七八九十]+[）)]")


def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", s.replace("　", " ")).strip()


def parse_annex(text: str, mode: str) -> dict:
    lines = [l.rstrip() for l in text.replace("\r", "").split("\n")]
    items: list[dict] = []
    notes: list[str] = []
    in_notes = False
    cur: dict | None = None
    group = ""
    group_open = False  # 目前的 group 還在累積標題行

    def flush():
        nonlocal cur
        if cur is not None:
            cur["text"] = _clean(cur["text"])
            if cur["text"]:
                items.append(cur)
        cur = None

    for raw in lines:
        line = raw.strip()
        if not line or RE_PAGE_NO.match(line):
            continue
        if RE_NOTE.match(line):
            flush()
            in_notes = True
            notes.append(_clean(line))
            continue
        if in_notes:
            notes[-1] = _clean(notes[-1] + line)  # 註的折行
            continue

        if mode == "chinese":
            m = RE_CN_ITEM.match(line)
            if m:
                flush()
                cur = {"no": m.group(1), "text": m.group(2)}
            elif cur is not None:
                cur["text"] += line
            continue

        if mode == "numbered":
            m = RE_NUM_ITEM.match(line)
            if m:
                flush()
                cur = {"no": m.group(1), "text": m.group(2)}
            elif RE_CN_ITEM.match(line) or RE_PAREN_GROUP.match(line):
                flush()  # 表格的類別欄，不是詞句
            elif cur is not None:
                cur["text"] += line
            continue

        if mode == "nutrient":
            if line in ("營養素或特定成分", "得敘述之生理功能詞句或類似詞句") or line.startswith(("附件", "食品及相關產品", "或醫療效能")):
                flush()
                group_open = False
                continue
            m = RE_CN_ITEM.match(line)
            if m:
                flush()
                cur = {"no": m.group(1), "text": m.group(2), "group": group}
                group_open = False
            elif cur is not None and not cur["text"].endswith("。"):
                cur["text"] += line
            elif line.endswith("。"):  # 沒有編號的單一功能詞句（例如鉻、硒）
                flush()
                items.append({"no": "", "text": _clean(line), "group": group})
                group_open = False  # 這個營養素已結束，下一行標題是新的營養素
            else:  # 營養素名稱（可能折成多行）
                flush()
                group = _clean(f"{group} {line}") if group_open else _clean(line)
                group_open = True
            continue

        raise ValueError(f"未知的附件版面：{mode}")

    flush()
    return {"items": items, "notes": notes}


# ---------- 把一項附件原文拆成可比對的詞句 ----------

_PAREN = re.compile(r"[（(]([^（）()]*)[）)]")


def expand_parens(piece: str) -> list[str]:
    """「消除(揮別)黑眼圈」→ 消除黑眼圈、揮別黑眼圈、（不含括號的）消除黑眼圈。

    括號內可能是「替換前一詞」（消除(揮別)）或「可有可無的補充」（牙齦(組織)），
    兩種都產生變體；多出來的無意義變體不會在真實文案裡出現，不影響比對。
    """
    results = {piece}
    for _ in range(4):
        new = set()
        for p in results:
            m = _PAREN.search(p)
            if not m:
                new.add(p)
                continue
            before, inner, after = p[: m.start()], m.group(1), p[m.end():]
            new.add(before + after)               # 括號內容省略
            k = len(inner)
            if inner and len(before) >= k:
                new.add(before[:-k] + inner + after)  # 替換前面同長度的詞
            new.add(before + inner + after)       # 直接插入
        if new == results:
            break
        results = new
    return sorted(r for r in results if "(" not in r and "（" not in r and r)


_STUTTER = re.compile(r"(.{2,}?)\1+")


def collapse_stutter(text: str) -> str:
    """官方 PDF 的文字層偶有重複的字（例如「受傷受傷」「不適感適感」），比對前先收斂。
    corpus 內仍保留抽出的原樣，只有建立比對詞句時才收斂。"""
    return _STUTTER.sub(r"\1", text)


def split_item(text: str) -> list[str]:
    """一項附件原文 → 多個詞句。以「、」「，」「；」「,」與「/」分隔，並展開括號。"""
    text = collapse_stutter(re.sub(r"\*\d+", "", text)).strip().rstrip("。")
    out: list[str] = []
    for chunk in re.split(r"[、，,；;]", text):
        for alt in chunk.split("/"):
            alt = alt.strip()
            if alt:
                out.extend(expand_parens(alt))
    seen, uniq = set(), []
    for o in out:
        if o not in seen:
            seen.add(o)
            uniq.append(o)
    return uniq
