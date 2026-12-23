from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Sequence

from exchanges import Candle, Ticker


@dataclass(frozen=True)
class SignalSetup:
    ticker: Ticker
    entry: float
    stop: float
    target: float
    risk_reward: float
    strategy_name: str
    details: tuple[str, ...]
    rsi: float | None = None
    ema_fast: float | None = None
    ema_slow: float | None = None


@dataclass(frozen=True)
class PositionSize:
    quantity: Decimal
    notional: Decimal
    risk_budget: Decimal
    capital_in_quote: Decimal


def ema(values: Sequence[float], period: int) -> float:
    if period < 1 or len(values) < period:
        raise ValueError("داده برای محاسبهٔ EMA کافی نیست.")
    alpha = 2 / (period + 1)
    value = sum(values[:period]) / period
    for item in values[period:]:
        value = item * alpha + value * (1 - alpha)
    return value


def rsi(values: Sequence[float], period: int = 14) -> float:
    if len(values) <= period:
        raise ValueError("داده برای محاسبهٔ RSI کافی نیست.")
    changes = [values[index] - values[index - 1] for index in range(1, len(values))]
    gains = [max(change, 0.0) for change in changes[:period]]
    losses = [max(-change, 0.0) for change in changes[:period]]
    avg_gain = sum(gains) / period
    avg_loss = sum(losses) / period
    for change in changes[period:]:
        avg_gain = (avg_gain * (period - 1) + max(change, 0.0)) / period
        avg_loss = (avg_loss * (period - 1) + max(-change, 0.0)) / period
    if avg_loss == 0:
        return 100.0 if avg_gain > 0 else 50.0
    relative_strength = avg_gain / avg_loss
    return 100 - (100 / (1 + relative_strength))


def atr(candles: Sequence[Candle], period: int = 14) -> float:
    if len(candles) <= period:
        raise ValueError("داده برای محاسبهٔ ATR کافی نیست.")
    ranges: list[float] = []
    for index in range(1, len(candles)):
        current = candles[index]
        previous_close = candles[index - 1].close
        ranges.append(max(current.high - current.low, abs(current.high - previous_close), abs(current.low - previous_close)))
    value = sum(ranges[:period]) / period
    for current_range in ranges[period:]:
        value = (value * (period - 1) + current_range) / period
    return value


def analyze_nobitex(ticker: Ticker, candles: Sequence[Candle]) -> SignalSetup | None:
    if len(candles) < 60:
        return None
    closes = [candle.close for candle in candles]
    fast = ema(closes, 20)
    slow = ema(closes, 50)
    strength = rsi(closes, 14)
    volatility = atr(candles, 14)
    price = ticker.price
    if ticker.spread_pct > 0.8:
        return None
    if fast <= slow or closes[-1] <= fast:
        return None
    if not 50 <= strength <= 68:
        return None
    if price > fast + 2.5 * volatility:
        return None
    recent_low = min(candle.low for candle in candles[-12:])
    stop = recent_low - 0.15 * volatility
    entry = max(ticker.ask, price)
    risk_per_unit = entry - stop
    risk_pct = risk_per_unit / entry * 100 if entry > 0 else 100
    if not 0.5 <= risk_pct <= 5.0:
        return None
    target = entry + 2 * risk_per_unit
    return SignalSetup(
        ticker=ticker,
        entry=entry,
        stop=stop,
        target=target,
        risk_reward=2.0,
        strategy_name="روند EMA20/EMA50 به‌همراه RSI14 و ATR14، کندل یک‌ساعته",
        details=("سیگنال فقط تا وقتی معتبر است که قیمت از محدودهٔ ورود دور نشده باشد.",),
        rsi=strength,
        ema_fast=fast,
        ema_slow=slow,
    )


def analyze_wallex(ticker: Ticker) -> SignalSetup | None:
    # Wallex's public markets endpoint supplies ticker statistics but not historical OHLC candles.
    # This is intentionally a conservative momentum heuristic, with lower confidence than the
    # Nobitex candle-based setup.
    change_24h = ticker.change_24h_pct
    change_7d = ticker.change_7d_pct
    day_low = ticker.low_24h
    day_high = ticker.high_24h
    if None in (change_24h, change_7d, day_low, day_high):
        return None
    assert change_24h is not None and change_7d is not None
    assert day_low is not None and day_high is not None
    if day_low <= 0 or day_high <= day_low or ticker.spread_pct > 1.0:
        return None
    if change_7d <= 0 or not 0.25 <= change_24h <= 7.0:
        return None
    entry = max(ticker.ask, ticker.price)
    if entry >= day_high or entry <= day_low:
        return None
    location = (entry - day_low) / (day_high - day_low)
    if location > 0.88:
        return None
    stop = day_low - max(entry * 0.002, (ticker.ask - ticker.bid) * 0.5)
    risk_per_unit = entry - stop
    risk_pct = risk_per_unit / entry * 100
    if not 0.5 <= risk_pct <= 4.0:
        return None
    return SignalSetup(
        ticker=ticker,
        entry=entry,
        stop=stop,
        target=entry + 2 * risk_per_unit,
        risk_reward=2.0,
        strategy_name="مومنتوم ۲۴ساعته/۷روزه و فاصله از کف/سقف روز؛ دادهٔ کندل تاریخی در دسترس نیست",
        details=("این فیلتر والکس از نوبیتکس کم‌اطمینان‌تر است و فقط یک طرح معاملاتی آزمایشی می‌دهد.",),
    )


def analyze(ticker: Ticker, candles: Sequence[Candle] | None = None) -> SignalSetup | None:
    if ticker.exchange == "nobitex":
        if candles is None:
            return None
        return analyze_nobitex(ticker, candles)
    if ticker.exchange == "wallex":
        return analyze_wallex(ticker)
    return None


def capital_in_quote(amount: str | float, capital_currency: str, quote: str) -> Decimal | None:
    try:
        value = Decimal(str(amount))
    except InvalidOperation:
        return None
    if not value.is_finite() or value <= 0:
        return None
    source = capital_currency.upper()
    target = quote.upper()
    if source == target:
        return value
    if source == "TMN" and target == "RLS":
        return value * Decimal(10)
    if source == "RLS" and target == "TMN":
        return value / Decimal(10)
    return None


def size_position(
    *,
    capital: str | float,
    capital_currency: str,
    quote: str,
    entry: float,
    stop: float,
    risk_pct: float,
    max_allocation_pct: float = 25.0,
    min_notional: float | None = None,
) -> PositionSize | None:
    if entry <= stop or stop <= 0 or not 0 < risk_pct <= 2 or not 0 < max_allocation_pct <= 100:
        return None
    capital_quote = capital_in_quote(capital, capital_currency, quote)
    if capital_quote is None:
        return None
    entry_d = Decimal(str(entry))
    stop_d = Decimal(str(stop))
    risk_budget = capital_quote * Decimal(str(risk_pct)) / Decimal(100)
    risk_quantity = risk_budget / (entry_d - stop_d)
    allocation = capital_quote * Decimal(str(max_allocation_pct)) / Decimal(100)
    allocation_quantity = allocation / entry_d
    quantity = min(risk_quantity, allocation_quantity)
    notional = quantity * entry_d
    if quantity <= 0 or (min_notional is not None and notional < Decimal(str(min_notional))):
        return None
    return PositionSize(
        quantity=quantity,
        notional=notional,
        risk_budget=risk_budget,
        capital_in_quote=capital_quote,
    )
