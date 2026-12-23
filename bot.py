from __future__ import annotations

import logging
import re
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

from config import Settings
from exchanges import ExchangeRegistry, MarketDataError, quote_for_exchange
from notifications import KavenegarSMS, TelegramAPIError, TelegramClient
from storage import Store
from strategy import analyze, size_position

LOG = logging.getLogger("trader_bot")
SYMBOL_RE = re.compile(r"^[A-Z0-9_]{1,20}$")
DIGIT_TRANSLATION = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩٫٬", "01234567890123456789.,")
EXCHANGE_LABELS = {"nobitex": "نوبیتکس", "wallex": "والکس"}


def parse_decimal(raw: str) -> Decimal:
    normalized = raw.translate(DIGIT_TRANSLATION).replace(",", "").replace(" ", "")
    try:
        value = Decimal(normalized)
    except InvalidOperation as exc:
        raise ValueError("عدد واردشده قابل‌خواندن نیست.") from exc
    if not value.is_finite():
        raise ValueError("عدد باید محدود و معتبر باشد.")
    return value


def fmt(value: float | Decimal | str, max_decimals: int = 8) -> str:
    number = Decimal(str(value))
    if not number.is_finite():
        return "ناموجود"
    if abs(number) >= 1000:
        text = f"{number:,.{max_decimals}f}"
    else:
        text = f"{number:.{max_decimals}f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


def currency_label(currency: str) -> str:
    return {"RLS": "ریال", "TMN": "تومان", "USDT": "تتر"}.get(currency.upper(), currency.upper())


def normalize_symbol(raw: str) -> str:
    symbol = raw.strip().upper()
    if "/" in symbol:
        symbol = symbol.split("/", 1)[0]
    if not SYMBOL_RE.fullmatch(symbol):
        raise ValueError("نماد باید مانند BTC یا ETH باشد.")
    return symbol


class TradingBot:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.store = Store(settings.database_path)
        self.exchanges = ExchangeRegistry(timeout=settings.request_timeout_seconds)
        self.telegram = TelegramClient(settings.telegram_token, timeout=settings.request_timeout_seconds)
        self.sms = KavenegarSMS(
            settings.kavenegar_api_key,
            settings.sms_receptor,
            timeout=settings.request_timeout_seconds,
        )

    def _send(self, chat_id: int, text: str) -> bool:
        try:
            self.telegram.send_message(chat_id, text)
            return True
        except TelegramAPIError:
            LOG.exception("ارسال پیام تلگرام ناموفق بود؛ chat_id=%s", chat_id)
            return False

    def _is_allowed(self, user_id: int, text: str) -> bool:
        if self.settings.allowed_user_ids:
            return user_id in self.settings.allowed_user_ids
        owner_id = self.store.first_user_id()
        if owner_id is None:
            return text.split(maxsplit=1)[0].split("@", 1)[0].lower() == "/start"
        return user_id == owner_id

    def handle_update(self, update: dict[str, Any]) -> None:
        message = update.get("message")
        if not isinstance(message, dict):
            return
        chat = message.get("chat", {})
        sender = message.get("from", {})
        if chat.get("type") != "private" or not isinstance(sender.get("id"), int):
            return
        text = str(message.get("text", "")).strip()
        if not text:
            return
        user_id = int(sender["id"])
        chat_id = int(chat.get("id", user_id))
        username = str(sender.get("username", ""))
        command = text.split(maxsplit=1)[0].split("@", 1)[0].lower()

        if command == "/id":
            self._send(chat_id, f"شناسهٔ تلگرام شما: {user_id}\nبرای محدودکردن دسترسی، این عدد را در ALLOWED_USER_IDS بگذارید.")
            return
        if not self._is_allowed(user_id, text):
            self._send(chat_id, "این ربات خصوصی است و دسترسی برای حساب شما فعال نشده است.")
            return
        self.store.upsert_user(user_id, chat_id, username)
        try:
            self._dispatch(user_id, chat_id, text)
        except (ValueError, MarketDataError) as exc:
            self._send(chat_id, f"خطا: {exc}")
        except Exception:
            LOG.exception("خطای مدیریت فرمان؛ user_id=%s", user_id)
            self._send(chat_id, "یک خطای داخلی رخ داد. جزئیات برای بررسی در گزارش برنامه ثبت شد.")

    def _dispatch(self, user_id: int, chat_id: int, text: str) -> None:
        parts = text.split()
        command = parts[0].split("@", 1)[0].lower()
        args = parts[1:]
        user = self.store.get_user(user_id)
        assert user is not None

        if command == "/start":
            self._send(chat_id, self._start_text())
        elif command == "/help":
            self._send(chat_id, self._help_text())
        elif command == "/guide":
            self._send(chat_id, self._guide_text())
        elif command == "/exchange":
            self._set_exchange(user_id, chat_id, args)
        elif command == "/capital":
            self._set_capital(user_id, chat_id, user, args)
        elif command == "/risk":
            self._set_risk(user_id, chat_id, args)
        elif command == "/status":
            self._show_status(chat_id, user)
        elif command == "/price":
            self._show_price(chat_id, user, args)
        elif command == "/signal":
            self._show_signal(chat_id, user, args)
        elif command in {"/position", "/track"}:
            self._add_position(user_id, chat_id, user, args)
        elif command == "/positions":
            self._show_positions(chat_id, user_id)
        elif command == "/close":
            self._close_position(chat_id, user_id, args)
        elif command == "/sms":
            self._set_sms(user_id, chat_id, args)
        else:
            self._send(chat_id, "فرمان را نشناختم. /help را بفرستید تا فهرست فرمان‌ها را ببینید.")

    def _start_text(self) -> str:
        return (
            "برای شروع، اول صرافی و مبلغی را که خودتان برای این کار در نظر گرفته‌اید وارد کنید. "
            "من مبلغ مناسب یا سود قطعی را حدس نمی‌زنم.\n\n"
            "۱) انتخاب صرافی: /exchange nobitex یا /exchange wallex\n"
            "۲) ثبت سرمایه: /capital 5000000 TMN\n"
            "۳) درصد ریسک: /risk 1\n"
            "۴) قیمت یا طرح: /price BTC یا /signal BTC\n\n"
            "برای دیدن همهٔ فرمان‌ها: /help\n"
            "برای راهنمای احتیاط: /guide\n\n"
            + self._help_text()
        )

    def _help_text(self) -> str:
        return (
            "ربات سیگنال و هشدار قیمت آماده است. سفارش خرید یا فروش ثبت نمی‌کند.\n\n"
            "فرمان‌ها:\n"
            "/exchange nobitex یا /exchange wallex\n"
            "/capital 5000000 TMN — ثبت سرمایه؛ واحدها: TMN، RLS یا USDT\n"
            "/risk 1 — درصد ریسک هر معامله، حداکثر ۲٪\n"
            "/price BTC — قیمت لحظه‌ای و بازار انتخاب‌شده\n"
            "/signal BTC — بررسی setup و برآورد حجم با سرمایهٔ ثبت‌شده\n"
            "/position BTC ENTRY STOP TARGET QTY — ثبت پوزیشن برای هشدار\n"
            "/positions — دیدن پوزیشن‌های باز\n"
            "/close ID — بستن پیگیری پوزیشن\n"
            "/sms on یا /sms off — روشن/خاموش کردن پیامک (نیازمند تنظیم کاوه‌نگار)\n"
            "/status — تنظیمات فعلی\n"
            "/guide — راهنمای احتیاط و کار با ربات\n"
            "/id — شناسهٔ تلگرام شما\n\n"
            "مثال: /position BTC 2500000000 2420000000 2660000000 0.001\n"
            "عددهای ENTRY/STOP/TARGET با واحد قیمت جفت بازارند؛ QTY تعداد خود ارز است. "
            "در نوبیتکس قیمت ریالی و در والکس قیمت تومانی یا تتری است."
        )

    def _guide_text(self) -> str:
        return (
            "راهنمای استفادهٔ محتاطانه\n\n"
            "• سیگنال، پیش‌بینی قطعی نیست و سود تضمین نمی‌شود؛ ممکن است معامله با ضرر بسته شود.\n"
            "• اول روی کاغذ یا با مبلغی که از دست‌دادنش برایتان قابل‌تحمل است امتحان کنید.\n"
            "• قرض، اهرم و پول ضروری زندگی را وارد معامله نکنید. حد ضرر را پیش از خرید مشخص کنید.\n"
            "• اگر قیمت از محدودهٔ ورود سیگنال دور شده، دنبال قیمت ندوید؛ سیگنال تازه بگیرید.\n"
            "• مقدار پیشنهادی فقط از سرمایه و درصد ریسک واردشدهٔ خودتان محاسبه می‌شود؛ ربات سرمایهٔ مناسب شما را حدس نمی‌زند.\n"
            "• هشدار قیمت به اینترنت و روشن‌بودن برنامه وابسته است؛ برای پوزیشن واقعی، اگر صرافی امکان می‌دهد حد ضرر/سفارش شرطی را خود صرافی ثبت کنید.\n"
            "• پیامک و تلگرام ممکن است با تأخیر برسند. قیمت صرافی را پیش از اقدام دوباره بررسی کنید.\n"
            "• این ربات فقط دادهٔ عمومی بازار را می‌خواند و API Key صرافی نمی‌خواهد."
        )

    def _set_exchange(self, user_id: int, chat_id: int, args: list[str]) -> None:
        if len(args) != 1:
            raise ValueError("روش استفاده: /exchange nobitex یا /exchange wallex")
        name = args[0].lower()
        name = {"نوبیتکس": "nobitex", "والکس": "wallex"}.get(name, name)
        if name not in EXCHANGE_LABELS:
            raise ValueError("صرافی پشتیبانی‌شده: nobitex یا wallex")
        self.store.update_user(user_id, exchange=name)
        self._send(chat_id, f"صرافی انتخاب‌شده: {EXCHANGE_LABELS[name]}.")

    def _set_capital(self, user_id: int, chat_id: int, user: dict[str, Any], args: list[str]) -> None:
        if not 1 <= len(args) <= 2:
            raise ValueError("روش استفاده: /capital 5000000 TMN")
        amount = parse_decimal(args[0].replace("٬", ""))
        if amount <= 0:
            raise ValueError("مبلغ سرمایه باید بزرگ‌تر از صفر باشد.")
        currency = args[1].upper() if len(args) == 2 else user["capital_currency"]
        currency = {"تومان": "TMN", "ریال": "RLS", "تتر": "USDT"}.get(currency, currency)
        if currency not in {"TMN", "RLS", "USDT"}:
            raise ValueError("واحد سرمایه باید TMN، RLS یا USDT باشد.")
        self.store.update_user(user_id, capital=str(amount), capital_currency=currency)
        self._send(chat_id, f"سرمایه ثبت شد: {fmt(amount)} {currency_label(currency)}. برای تغییر واحد، دوباره /capital بفرستید.")

    def _set_risk(self, user_id: int, chat_id: int, args: list[str]) -> None:
        if len(args) != 1:
            raise ValueError("روش استفاده: /risk 1 — مقدار بین 0.1 تا 2 درصد")
        risk = parse_decimal(args[0])
        if not Decimal("0.1") <= risk <= Decimal("2"):
            raise ValueError("درصد ریسک باید بین 0.1 و 2 باشد.")
        self.store.update_user(user_id, risk_pct=float(risk))
        self._send(chat_id, f"ریسک هر معامله روی {fmt(risk)}٪ تنظیم شد.")

    def _show_status(self, chat_id: int, user: dict[str, Any]) -> None:
        capital = "ثبت نشده"
        if user.get("capital"):
            capital = f"{fmt(user['capital'])} {currency_label(user['capital_currency'])}"
        sms_state = "روشن" if user["sms_enabled"] else "خاموش"
        if user["sms_enabled"] and not self.sms.configured:
            sms_state = "روشن ولی کلید/شمارهٔ سرویس پیامک تنظیم نشده"
        text = (
            f"صرافی: {EXCHANGE_LABELS[user['exchange']]}\n"
            f"سرمایه: {capital}\n"
            f"ریسک هر معامله: {fmt(user['risk_pct'])}٪\n"
            f"پیامک: {sms_state}\n"
            f"فاصلهٔ بررسی حدها: حدود {self.settings.poll_interval_seconds} ثانیه"
        )
        self._send(chat_id, text)

    def _selected_market(self, user: dict[str, Any], symbol: str):
        exchange = user["exchange"]
        currency = user.get("capital_currency") or "TMN"
        quote = quote_for_exchange(exchange, currency)
        ticker = self.exchanges.get(exchange).get_ticker(symbol, quote)
        return ticker

    def _show_price(self, chat_id: int, user: dict[str, Any], args: list[str]) -> None:
        if len(args) != 1:
            raise ValueError("روش استفاده: /price BTC")
        symbol = normalize_symbol(args[0])
        ticker = self._selected_market(user, symbol)
        change = "ناموجود" if ticker.change_24h_pct is None else f"{ticker.change_24h_pct:+.2f}٪"
        self._send(
            chat_id,
            f"{EXCHANGE_LABELS[ticker.exchange]} — {ticker.base}/{ticker.quote}\n"
            f"آخرین قیمت: {fmt(ticker.price)} {currency_label(ticker.quote)}\n"
            f"بهترین خرید/فروش: {fmt(ticker.bid)} / {fmt(ticker.ask)}\n"
            f"تغییر ۲۴ساعته: {change}\n"
            f"فاصلهٔ خرید/فروش: {ticker.spread_pct:.2f}٪",
        )

    def _show_signal(self, chat_id: int, user: dict[str, Any], args: list[str]) -> None:
        if len(args) != 1:
            raise ValueError("روش استفاده: /signal BTC")
        symbol = normalize_symbol(args[0])
        ticker = self._selected_market(user, symbol)
        provider = self.exchanges.get(user["exchange"])
        candles = provider.get_candles(symbol, ticker.quote) if ticker.exchange == "nobitex" else None
        setup = analyze(ticker, candles)
        if setup is None:
            self._send(
                chat_id,
                f"فعلاً برای {ticker.base}/{ticker.quote} setup خرید مطابق فیلترهای ربات پیدا نشد.\n"
                "این به معنی پیش‌بینی افت قیمت نیست؛ بازار را دنبال کنید و بعداً دوباره بررسی کنید.",
            )
            return
        lines = [
            f"طرح خرید آزمایشی — {EXCHANGE_LABELS[ticker.exchange]} {ticker.base}/{ticker.quote}",
            f"زمان بررسی: {datetime.now(timezone(timedelta(hours=3, minutes=30))).strftime('%Y-%m-%d %H:%M:%S')} (تهران)",
            f"ورود تقریبی: {fmt(setup.entry)} {currency_label(ticker.quote)}",
            f"حد ضرر: {fmt(setup.stop)} {currency_label(ticker.quote)}",
            f"هدف اولیه: {fmt(setup.target)} {currency_label(ticker.quote)}",
            f"نسبت سود به ریسک هدف: 1:{fmt(setup.risk_reward)}",
            f"روش: {setup.strategy_name}",
        ]
        if setup.rsi is not None:
            lines.append(f"RSI14: {setup.rsi:.1f} | EMA20: {fmt(setup.ema_fast)} | EMA50: {fmt(setup.ema_slow)}")
        capital = user.get("capital")
        if capital:
            size = size_position(
                capital=capital,
                capital_currency=user["capital_currency"],
                quote=ticker.quote,
                entry=setup.entry,
                stop=setup.stop,
                risk_pct=float(user["risk_pct"]),
                min_notional=ticker.min_notional,
            )
            if size:
                lines.extend(
                    [
                        f"حجم تقریبی: {fmt(size.quantity)} {ticker.base}",
                        f"ارزش سفارش: {fmt(size.notional)} {currency_label(ticker.quote)}",
                        f"بودجهٔ ریسک تا حد ضرر: حداکثر {fmt(size.risk_budget)} {currency_label(ticker.quote)}",
                        "سقف تخصیص هر معامله در محاسبه: ۲۵٪ سرمایه.",
                    ]
                )
            else:
                lines.append("حجم محاسبه نشد: سرمایه با واحد بازار قابل تبدیل نیست یا مبلغ از حداقل سفارش صرافی کمتر است.")
        else:
            lines.append("برای محاسبهٔ حجم، اول /capital مبلغ واحد را ثبت کنید.")
        lines.extend(setup.details)
        lines.append("این سیگنال ضمانت سود ندارد؛ پیش از اقدام قیمت و حدها را در صرافی بررسی کنید.")
        self._send(chat_id, "\n".join(lines))

    def _add_position(self, user_id: int, chat_id: int, user: dict[str, Any], args: list[str]) -> None:
        if len(args) != 5:
            raise ValueError("روش استفاده: /position BTC ENTRY STOP TARGET QTY")
        symbol = normalize_symbol(args[0])
        entry, stop, target, quantity = (parse_decimal(value) for value in args[1:])
        if min(entry, stop, target, quantity) <= 0:
            raise ValueError("همهٔ قیمت‌ها و مقدار باید بزرگ‌تر از صفر باشند.")
        if stop >= entry or target <= entry:
            raise ValueError("برای پوزیشن خرید، حد ضرر باید پایین‌تر و هدف بالاتر از ورود باشد.")
        ticker = self._selected_market(user, symbol)
        position_id = self.store.create_position(
            user_id=user_id,
            chat_id=chat_id,
            exchange=user["exchange"],
            symbol=symbol,
            quote=ticker.quote,
            entry=str(entry),
            stop=str(stop),
            target=str(target),
            quantity=str(quantity),
        )
        try:
            current = f"قیمت فعلی: {fmt(ticker.price)} {currency_label(ticker.quote)}\n"
        except Exception:
            current = ""
        self._send(
            chat_id,
            f"پوزیشن شمارهٔ {position_id} ثبت شد و هر حدود {self.settings.poll_interval_seconds} ثانیه بررسی می‌شود.\n"
            f"{ticker.base}/{ticker.quote} | ورود {fmt(entry)} | حد ضرر {fmt(stop)} | هدف {fmt(target)} | مقدار {fmt(quantity)} {ticker.base}\n"
            f"{current}برای توقف پیگیری: /close {position_id}",
        )

    def _show_positions(self, chat_id: int, user_id: int) -> None:
        positions = self.store.open_positions(user_id)
        if not positions:
            self._send(chat_id, "پوزیشن بازی برای پیگیری ثبت نشده است.")
            return
        rows = ["پوزیشن‌های تحت‌نظر:"]
        for position in positions:
            rows.append(
                f"#{position['id']} {EXCHANGE_LABELS[position['exchange']]} {position['symbol']}/{position['quote']} "
                f"| ورود {fmt(position['entry'])} | ضرر {fmt(position['stop'])} | هدف {fmt(position['target'])} "
                f"| مقدار {fmt(position['quantity'])}"
            )
        self._send(chat_id, "\n".join(rows))

    def _close_position(self, chat_id: int, user_id: int, args: list[str]) -> None:
        if len(args) != 1:
            raise ValueError("روش استفاده: /close ID")
        try:
            position_id = int(args[0])
        except ValueError as exc:
            raise ValueError("شناسهٔ پوزیشن باید عدد صحیح باشد.") from exc
        position = self.store.get_position(position_id, user_id)
        if position is None or position["status"] != "open":
            self._send(chat_id, "پوزیشن باز با این شناسه پیدا نشد.")
            return
        self.store.set_position_status(position_id, user_id, "closed")
        self._send(chat_id, f"پیگیری پوزیشن #{position_id} متوقف شد.")

    def _set_sms(self, user_id: int, chat_id: int, args: list[str]) -> None:
        if len(args) != 1 or args[0].lower() not in {"on", "off", "روشن", "خاموش"}:
            raise ValueError("روش استفاده: /sms on یا /sms off")
        enabled = args[0].lower() in {"on", "روشن"}
        if enabled and not self.sms.configured:
            raise ValueError("برای پیامک، KAVENEGAR_API_KEY و SMS_RECEPTOR را در فایل .env تنظیم و ربات را دوباره اجرا کنید.")
        self.store.update_user(user_id, sms_enabled=int(enabled))
        self._send(chat_id, "هشدار پیامکی روشن شد." if enabled else "هشدار پیامکی خاموش شد.")

    def monitor_positions(self) -> None:
        for position in self.store.open_positions():
            try:
                ticker = self.exchanges.get(position["exchange"]).get_ticker(position["symbol"], position["quote"])
                current = Decimal(str(ticker.price))
                stop = Decimal(position["stop"])
                target = Decimal(position["target"])
                if current <= stop:
                    status = "stop_hit"
                    label = "حد ضرر"
                    level = stop
                elif current >= target:
                    status = "target_hit"
                    label = "هدف سود"
                    level = target
                else:
                    continue
                message = (
                    f"هشدار پوزیشن #{position['id']} — {label} لمس شد.\n"
                    f"{ticker.exchange} {ticker.base}/{ticker.quote}\n"
                    f"قیمت فعلی: {fmt(current)} | سطح: {fmt(level)} {currency_label(ticker.quote)}\n"
                    "این هشدار سفارش را در صرافی نمی‌بندد؛ وضعیت سفارش را خودتان بررسی کنید."
                )
                if not self._send(int(position["chat_id"]), message):
                    continue
                if self.store.set_position_status(int(position["id"]), int(position["user_id"]), status):
                    user = self.store.get_user(int(position["user_id"]))
                    if user and user["sms_enabled"]:
                        sms_text = (
                            f"هشدار: {ticker.base}/{ticker.quote} به {label} رسید. "
                            f"قیمت {fmt(current)}، سطح {fmt(level)}."
                        )
                        if not self.sms.send(sms_text):
                            LOG.error("ارسال پیامک برای پوزیشن #%s ناموفق بود", position["id"])
            except (MarketDataError, ValueError):
                LOG.exception("بررسی پوزیشن #%s ناموفق بود", position["id"])
            except Exception:
                LOG.exception("خطای بررسی پوزیشن #%s", position["id"])

    def run(self) -> None:
        LOG.info("ربات شروع شد؛ صرافی‌ها: نوبیتکس و والکس")
        offset: int | None = None
        last_monitor = 0.0
        while True:
            try:
                updates = self.telegram.get_updates(offset, timeout=25)
                for update in updates:
                    if isinstance(update.get("update_id"), int):
                        offset = int(update["update_id"]) + 1
                    self.handle_update(update)
                now = time.monotonic()
                if now - last_monitor >= self.settings.poll_interval_seconds:
                    self.monitor_positions()
                    last_monitor = now
            except TelegramAPIError:
                LOG.exception("دریافت پیام از تلگرام ناموفق بود؛ تلاش دوباره پس از ۴ ثانیه")
                time.sleep(4)
            except KeyboardInterrupt:
                LOG.info("ربات متوقف شد.")
                return


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    try:
        settings = Settings.from_environment()
        TradingBot(settings).run()
    except (ValueError, OSError) as exc:
        LOG.error("راه‌اندازی انجام نشد: %s", exc)
        raise SystemExit(1) from exc


if __name__ == "__main__":
    main()
