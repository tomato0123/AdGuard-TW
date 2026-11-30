"""載入 .env（若存在）。先讀 backend/.env，再讀專案根目錄的 .env；已存在的系統環境變數優先。"""
from pathlib import Path

from dotenv import load_dotenv

_here = Path(__file__).resolve().parent
for _env in (_here.parent / ".env", _here.parent.parent / ".env"):
    load_dotenv(_env, override=False)
