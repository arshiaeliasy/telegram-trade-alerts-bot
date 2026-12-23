from __future__ import annotations

import json
import math
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any


class MarketDataError(RuntimeError):
    """A public market endpoint failed or returned unusable data."""


@dataclass(frozen=True)
class Candle:
    timestamp: int
    open: float
    high: float
    low: float
    close: float
    volume: float


@dataclass(frozen=True)
class Ticker:
    exchange: str
    base: str
    quote: str
    price: float
    bid: float
    ask: float
    high_24h: float | None = None
    low_24h: float | None = None
    open_24h: float | None = None
    change_24h_pct: float | None = None
    change_7d_pct: float | None = None
    min_notional: float | None = None
    is_closed: bool = False

    @property
    def spread_pct(self) -> float:
        mid = (self.bid + self.ask) / 2
        return ((self.ask - self.bid) / mid * 100) if mid > 0 else math.inf


class JsonHttpClient:
    def __init__(self, timeout: int = 12) -> None:
        self.timeout = timeout

    def get(self, url: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        if params:
            url += ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
        request = urllib.request.Request(
            url,
            headers={"User-Agent": "TraderBot/1.0.0", "Accept": "application/json"},
            method="GET",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                body = response.read()
            payload = json.loads(body.decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read(300).decode("utf-8", errors="replace")
            raise MarketDataError(f"خطای HTTP {exc.code} از سرویس بازار: {detail}") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise MarketDataError(f"اتصال به سرویس بازار ناموفق بود: {exc}") from exc
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise MarketDataError("پاسخ سرویس بازار JSON معتبر نبود.") from exc
        if not isinstance(payload, dict):
            raise MarketDataError("ساختار پاسخ سرویس بازار معتبر نیست.")
        return payload


def _number(value: Any, field: str, *, optional: bool = False) -> float | None:
    if value is None or value == "" or value == "-":
        if optional:
            return None
        raise MarketDataError(f"مقدار {field} در پاسخ بازار موجود نیست.")
    try:
        result = float(value)
    except (TypeError, ValueError) as exc:
        if optional:
            return None
        raise MarketDataError(f"مقدار {field} عددی نیست.") from exc
    if not math.isfinite(result):
        if optional:
            return None
        raise MarketDataError(f"مقدار {field} معتبر نیست.")
    return result


def quote_for_exchange(exchange: str, capital_currency: str) -> str:
    currency = capital_currency.upper()
    if exchange == "nobitex":
        if currency in {"TMN", "RLS"}:
            return "RLS"
        if currency == "USDT":
            return "USDT"
    elif exchange == "wallex":
        if currency in {"TMN", "RLS"}:
            return "TMN"
        if currency == "USDT":
            return "USDT"
    raise MarketDataError("واحد سرمایه باید یکی از TMN، RLS یا USDT باشد.")


class NobitexProvider:
    BASE_URL = "https://apiv2.nobitex.ir"

    def __init__(self, client: JsonHttpClient) -> None:
        self.client = client
        self._stats_cache: dict[str, tuple[float, dict[str, Any]]] = {}

    @staticmethod
    def _base_key(base: str) -> str:
        return base.lower().strip()

    @staticmethod
    def _quote_key(quote: str) -> str:
        quote = quote.upper()
        if quote in {"RLS", "TMN"}:
            return "rls"
        if quote == "USDT":
            return "usdt"
        raise MarketDataError("نوبیتکس در این ربات فقط بازارهای ریالی و تتر را پشتیبانی می‌کند.")

    def _stats(self, quote: str) -> dict[str, Any]:
        quote_key = self._quote_key(quote)
        cached = self._stats_cache.get(quote_key)
        if cached and time.monotonic() - cached[0] < 8:
            return cached[1]
        payload = self.client.get(f"{self.BASE_URL}/market/stats", {"dstCurrency": quote_key})
        if payload.get("status") != "ok" or not isinstance(payload.get("stats"), dict):
            raise MarketDataError("نوبیتکس آمار بازار را برنگرداند.")
        stats = payload["stats"]
        self._stats_cache[quote_key] = (time.monotonic(), stats)
        return stats

    def get_ticker(self, base: str, quote: str) -> Ticker:
        base_key = self._base_key(base)
        quote_key = self._quote_key(quote)
        pair = f"{base_key}-{quote_key}"
        data = self._stats(quote).get(pair)
        if not isinstance(data, dict):
            raise MarketDataError(f"بازار {base.upper()}/{quote_key.upper()} در نوبیتکس پیدا نشد.")
        closed = bool(data.get("isClosed", False))
        price = _number(data.get("latest") or data.get("dayClose"), "latest", optional=True)
        bid = _number(data.get("bestBuy"), "bestBuy", optional=True)
        ask = _number(data.get("bestSell"), "bestSell", optional=True)
        if closed or price is None or price <= 0:
            raise MarketDataError(f"بازار {base.upper()} در نوبیتکس بسته است یا قیمت معتبر ندارد.")
        if bid is None or bid <= 0:
            bid = price
        if ask is None or ask <= 0:
            ask = price
        return Ticker(
            exchange="nobitex",
            base=base.upper(),
            quote="RLS" if quote_key == "rls" else "USDT",
            price=price,
            bid=bid,
            ask=ask,
            high_24h=_number(data.get("dayHigh"), "dayHigh", optional=True),
            low_24h=_number(data.get("dayLow"), "dayLow", optional=True),
            open_24h=_number(data.get("dayOpen"), "dayOpen", optional=True),
            change_24h_pct=_number(data.get("dayChange"), "dayChange", optional=True),
            is_closed=closed,
        )

    def get_candles(self, base: str, quote: str, *, resolution: int = 60, count: int = 150) -> list[Candle]:
        if resolution not in {1, 5, 15, 30, 60, 180, 240, 360, 720}:
            raise MarketDataError("تایم‌فریم کندل پشتیبانی نمی‌شود.")
        quote_key = self._quote_key(quote)
        suffix = "IRT" if quote_key == "rls" else "USDT"
        symbol = f"{base.upper()}{suffix}"
        payload = self.client.get(
            f"{self.BASE_URL}/market/udf/history",
            {
                "symbol": symbol,
                "resolution": str(resolution),
                "countback": min(max(int(count), 60), 500),
                "to": int(time.time()),
            },
        )
        if payload.get("s") != "ok":
            reason = payload.get("errmsg") or payload.get("s") or "داده‌ای موجود نیست"
            raise MarketDataError(f"دادهٔ کندل نوبیتکس در دسترس نیست: {reason}")
        keys = ("t", "o", "h", "l", "c", "v")
        arrays = [payload.get(key) for key in keys]
        if any(not isinstance(values, list) for values in arrays):
            raise MarketDataError("ساختار کندل‌های نوبیتکس ناقص است.")
        timestamps, opens, highs, lows, closes, volumes = arrays
        size = min(map(len, arrays))
        candles: list[Candle] = []
        for index in range(size):
            try:
                candle = Candle(
                    timestamp=int(timestamps[index]),
                    open=float(opens[index]),
                    high=float(highs[index]),
                    low=float(lows[index]),
                    close=float(closes[index]),
                    volume=float(volumes[index]),
                )
            except (TypeError, ValueError, OverflowError):
                continue
            if not all(math.isfinite(value) for value in (candle.open, candle.high, candle.low, candle.close, candle.volume)):
                continue
            if min(candle.open, candle.high, candle.low, candle.close) <= 0:
                continue
            if candle.high < candle.low or candle.timestamp + resolution * 60 > int(time.time()):
                continue
            candles.append(candle)
        candles.sort(key=lambda candle: candle.timestamp)
        if len(candles) < 60:
            raise MarketDataError("برای تحلیل نوبیتکس حداقل ۶۰ کندل معتبر لازم است.")
        return candles


class WallexProvider:
    BASE_URL = "https://api.wallex.ir/v1"

    def __init__(self, client: JsonHttpClient) -> None:
        self.client = client
        self._markets_cache: tuple[float, dict[str, Any]] | None = None

    def _markets(self) -> dict[str, Any]:
        cached = self._markets_cache
        if cached and time.monotonic() - cached[0] < 8:
            return cached[1]
        payload = self.client.get(f"{self.BASE_URL}/markets")
        symbols = payload.get("result", {}).get("symbols") if isinstance(payload.get("result"), dict) else None
        if not isinstance(symbols, dict):
            raise MarketDataError("والکس فهرست بازارها را برنگرداند.")
        self._markets_cache = (time.monotonic(), symbols)
        return symbols

    def get_ticker(self, base: str, quote: str) -> Ticker:
        base_key = base.upper().strip()
        quote_key = quote.upper().strip()
        if quote_key not in {"TMN", "USDT"}:
            raise MarketDataError("والکس در این ربات فقط بازارهای تومانی و تتری را پشتیبانی می‌کند.")
        item = self._markets().get(f"{base_key}{quote_key}")
        if not isinstance(item, dict):
            raise MarketDataError(f"بازار {base_key}/{quote_key} در والکس پیدا نشد.")
        stats = item.get("stats")
        if not isinstance(stats, dict):
            raise MarketDataError("آمار نماد از والکس ناقص است.")
        price = _number(stats.get("lastPrice"), "lastPrice", optional=True)
        bid = _number(stats.get("bidPrice"), "bidPrice", optional=True)
        ask = _number(stats.get("askPrice"), "askPrice", optional=True)
        if price is None or price <= 0:
            raise MarketDataError(f"بازار {base_key}/{quote_key} در والکس معاملهٔ اخیر یا قیمت معتبر ندارد.")
        if bid is None or bid <= 0:
            bid = price
        if ask is None or ask <= 0:
            ask = price
        return Ticker(
            exchange="wallex",
            base=base_key,
            quote=quote_key,
            price=price,
            bid=bid,
            ask=ask,
            high_24h=_number(stats.get("24h_highPrice"), "24h_highPrice", optional=True),
            low_24h=_number(stats.get("24h_lowPrice"), "24h_lowPrice", optional=True),
            change_24h_pct=_number(stats.get("24h_ch"), "24h_ch", optional=True),
            change_7d_pct=_number(stats.get("7d_ch"), "7d_ch", optional=True),
            min_notional=_number(item.get("minNotional"), "minNotional", optional=True),
        )

    def get_candles(self, base: str, quote: str, **_: Any) -> list[Candle]:
        raise MarketDataError(
            "نسخهٔ فعلی API عمومی والکس که استفاده می‌کنیم کندل تاریخی را در پاسخ فهرست بازارها نمی‌دهد؛ "
            "برای والکس فقط از روند ۲۴ساعته/۷روزه و دامنهٔ روز استفاده می‌شود."
        )


class ExchangeRegistry:
    def __init__(self, timeout: int = 12) -> None:
        client = JsonHttpClient(timeout=timeout)
        self.providers = {
            "nobitex": NobitexProvider(client),
            "wallex": WallexProvider(client),
        }

    def get(self, exchange: str) -> NobitexProvider | WallexProvider:
        name = exchange.lower().strip()
        if name not in self.providers:
            raise MarketDataError("صرافی باید nobitex یا wallex باشد.")
        return self.providers[name]
