from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def load_dotenv(path: Path = Path(".env")) -> None:
    """Load simple KEY=VALUE entries without overwriting real environment variables."""
    if not path.is_file():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key:
            os.environ.setdefault(key, value)


def _parse_ids(raw: str) -> frozenset[int]:
    ids: set[int] = set()
    for part in raw.split(","):
        part = part.strip()
        if part:
            ids.add(int(part))
    return frozenset(ids)


@dataclass(frozen=True)
class Settings:
    telegram_token: str
    database_path: Path
    allowed_user_ids: frozenset[int]
    poll_interval_seconds: int
    request_timeout_seconds: int
    kavenegar_api_key: str | None
    sms_receptor: str | None

    @classmethod
    def from_environment(cls) -> "Settings":
        load_dotenv()
        token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
        if not token:
            raise ValueError(
                "TELEGRAM_BOT_TOKEN تنظیم نشده است. فایل .env را از روی .env.example بسازید."
            )
        raw_path = os.getenv("DATABASE_PATH", "trader_bot.sqlite3").strip()
        poll = int(os.getenv("PRICE_POLL_SECONDS", "30"))
        timeout = int(os.getenv("HTTP_TIMEOUT_SECONDS", "12"))
        if not 10 <= poll <= 300:
            raise ValueError("PRICE_POLL_SECONDS باید بین 10 و 300 باشد.")
        if not 3 <= timeout <= 60:
            raise ValueError("HTTP_TIMEOUT_SECONDS باید بین 3 و 60 باشد.")
        api_key = os.getenv("KAVENEGAR_API_KEY", "").strip() or None
        receptor = os.getenv("SMS_RECEPTOR", "").strip() or None
        if bool(api_key) != bool(receptor):
            raise ValueError("برای پیامک باید KAVENEGAR_API_KEY و SMS_RECEPTOR هر دو تنظیم شوند.")
        return cls(
            telegram_token=token,
            database_path=Path(raw_path),
            allowed_user_ids=_parse_ids(os.getenv("ALLOWED_USER_IDS", "")),
            poll_interval_seconds=poll,
            request_timeout_seconds=timeout,
            kavenegar_api_key=api_key,
            sms_receptor=receptor,
        )
