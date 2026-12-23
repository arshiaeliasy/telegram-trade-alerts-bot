from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any


class TelegramAPIError(RuntimeError):
    pass


class TelegramClient:
    def __init__(self, token: str, timeout: int = 12) -> None:
        self._base_url = f"https://api.telegram.org/bot{token}"
        self.timeout = max(timeout, 35)

    def _request(self, method: str, payload: dict[str, Any]) -> Any:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(
            f"{self._base_url}/{method}",
            data=body,
            headers={"Content-Type": "application/json", "User-Agent": "TraderBot/1.0.0"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                result = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            try:
                detail = json.loads(exc.read().decode("utf-8", errors="replace")).get("description", "")
            except (json.JSONDecodeError, AttributeError):
                detail = ""
            raise TelegramAPIError(f"خطای تلگرام ({exc.code}): {detail}") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise TelegramAPIError(f"اتصال به تلگرام ناموفق بود: {exc}") from exc
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise TelegramAPIError("پاسخ تلگرام قابل‌خواندن نبود.") from exc
        if not isinstance(result, dict) or not result.get("ok"):
            description = result.get("description", "خطای نامشخص") if isinstance(result, dict) else "پاسخ نامعتبر"
            raise TelegramAPIError(str(description))
        return result.get("result")

    def get_updates(self, offset: int | None, timeout: int = 25) -> list[dict[str, Any]]:
        payload: dict[str, Any] = {"timeout": timeout, "allowed_updates": ["message"]}
        if offset is not None:
            payload["offset"] = offset
        result = self._request("getUpdates", payload)
        return result if isinstance(result, list) else []

    def send_message(self, chat_id: int, text: str) -> bool:
        self._request("sendMessage", {"chat_id": chat_id, "text": text, "disable_web_page_preview": True})
        return True


class KavenegarSMS:
    def __init__(self, api_key: str | None, receptor: str | None, timeout: int = 12) -> None:
        self.api_key = api_key
        self.receptor = receptor
        self.timeout = timeout

    @property
    def configured(self) -> bool:
        return bool(self.api_key and self.receptor)

    def send(self, message: str) -> bool:
        if not self.configured:
            return False
        assert self.api_key is not None and self.receptor is not None
        url = f"https://api.kavenegar.com/v1/{self.api_key}/sms/send.json"
        body = urllib.parse.urlencode({"receptor": self.receptor, "message": message[:500]}).encode("utf-8")
        request = urllib.request.Request(
            url,
            data=body,
            headers={"Content-Type": "application/x-www-form-urlencoded", "User-Agent": "TraderBot/1.0.0"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, OSError, UnicodeDecodeError, json.JSONDecodeError):
            return False
        return bool(isinstance(payload, dict) and payload.get("return", {}).get("status") == 200)
