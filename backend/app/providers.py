"""AI 模型提供者：Claude 或 Gemini，介面相同（輸入文字／圖片，輸出指定結構的 JSON）。

選擇方式（環境變數）：
  AI_PROVIDER=gemini  搭配 GEMINI_API_KEY（可用 Google AI Studio 免費金鑰）
  AI_PROVIDER=claude  搭配 ANTHROPIC_API_KEY
  未設定 AI_PROVIDER 時：有 GEMINI_API_KEY 就用 Gemini，否則有 Claude 憑證就用 Claude，都沒有就停用 AI。
  模型可用 GEMINI_MODEL / CLAUDE_MODEL 覆寫。
"""
from __future__ import annotations

import base64
import logging
import os

from pydantic import BaseModel

log = logging.getLogger(__name__)


class Provider:
    name = "none"
    model = ""
    max_images = 6

    async def structured(self, schema: type[BaseModel], system: str, text: str,
                         image: dict | None = None, max_tokens: int = 4000) -> BaseModel | None:
        raise NotImplementedError


class ClaudeProvider(Provider):
    name = "claude"

    def __init__(self):
        import anthropic
        self.anthropic = anthropic
        self.client = anthropic.AsyncAnthropic()
        self.model = os.getenv("CLAUDE_MODEL", "claude-opus-5-5")

    async def structured(self, schema, system, text, image=None, max_tokens=4000):
        content: list[dict] = []
        if image:
            if image.get("data"):
                content.append({"type": "image", "source": {
                    "type": "base64", "media_type": image.get("media_type", "image/jpeg"), "data": image["data"]}})
            else:
                content.append({"type": "image", "source": {"type": "url", "url": image["url"]}})
        content.append({"type": "text", "text": text})
        kwargs = dict(model=self.model, max_tokens=max_tokens, system=system,
                      messages=[{"role": "user", "content": content}],
                      output_format=schema, output_config={"effort": "low"})
        try:  # 若帳號支援，啟用伺服器端拒答備援
            resp = await self.client.beta.messages.parse(
                betas=["server-side-fallback-2026-07-01"], fallbacks="default", **kwargs)
        except (TypeError, AttributeError, self.anthropic.BadRequestError):
            resp = await self.client.messages.parse(**kwargs)
        if resp.stop_reason == "refusal":
            return None
        return resp.parsed_output


class GeminiProvider(Provider):
    name = "gemini"
    max_images = 2  # 免費額度每分鐘請求數很低，圖片只讀最大的兩張

    def __init__(self):
        from google import genai
        from google.genai import types
        self.types = types
        self.client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
        self.model = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")

    async def _image_part(self, image: dict):
        if image.get("data"):
            data = base64.b64decode(image["data"])
            mime = image.get("media_type", "image/jpeg")
        else:
            import httpx  # Gemini 不能直接讀網址，先下載
            async with httpx.AsyncClient(timeout=15, follow_redirects=True) as c:
                r = await c.get(image["url"])
                r.raise_for_status()
                if len(r.content) > 5_000_000:
                    raise ValueError("圖片太大")
                data = r.content
                mime = r.headers.get("content-type", "image/jpeg").split(";")[0]
        return self.types.Part.from_bytes(data=data, mime_type=mime)

    async def structured(self, schema, system, text, image=None, max_tokens=4000):
        contents: list = []
        if image:
            contents.append(await self._image_part(image))
        contents.append(text)
        resp = await self.client.aio.models.generate_content(
            model=self.model,
            contents=contents,
            config=self.types.GenerateContentConfig(
                system_instruction=system,
                response_mime_type="application/json",
                response_schema=schema,
                max_output_tokens=max(max_tokens, 8192),  # 2.5 系列預設會思考，預留空間
                temperature=0,
            ),
        )
        if not resp.text:
            return None
        return schema.model_validate_json(resp.text)


def _claude_credentials() -> bool:
    if any(os.getenv(k) for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE")):
        return True
    return os.path.isdir(os.path.expanduser("~/.config/anthropic"))  # `ant auth login`


def make_provider() -> Provider | None:
    if os.getenv("DISABLE_AI") == "1":
        return None
    choice = os.getenv("AI_PROVIDER", "").lower()
    if not choice:
        choice = "gemini" if os.getenv("GEMINI_API_KEY") else "claude" if _claude_credentials() else ""
    try:
        if choice == "gemini":
            if not os.getenv("GEMINI_API_KEY"):
                raise RuntimeError("AI_PROVIDER=gemini 但沒有設定 GEMINI_API_KEY")
            return GeminiProvider()
        if choice == "claude":
            return ClaudeProvider()
    except Exception as e:
        log.warning("AI 提供者初始化失敗：%s", e)
        return None
    log.warning("未設定 AI 金鑰，AI 判斷與圖片辨識停用，只使用規則比對。")
    return None
