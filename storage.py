from __future__ import annotations

import sqlite3
import uuid
from pathlib import Path
from typing import Any


class Store:
    def __init__(self, database_path: str | Path) -> None:
        raw_path = str(database_path)
        self._uri = raw_path == ":memory:"
        self._memory_anchor: sqlite3.Connection | None = None
        if self._uri:
            self.database_path = f"file:traderbot_{uuid.uuid4().hex}?mode=memory&cache=shared"
            self._memory_anchor = sqlite3.connect(self.database_path, timeout=10, uri=True)
        else:
            self.database_path = Path(database_path)
            self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(str(self.database_path), timeout=10, uri=self._uri)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    def _initialize(self) -> None:
        with self._connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS users (
                    user_id INTEGER PRIMARY KEY,
                    chat_id INTEGER NOT NULL,
                    username TEXT NOT NULL DEFAULT '',
                    exchange TEXT NOT NULL DEFAULT 'nobitex',
                    capital TEXT,
                    capital_currency TEXT NOT NULL DEFAULT 'TMN',
                    risk_pct REAL NOT NULL DEFAULT 1.0,
                    sms_enabled INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE IF NOT EXISTS positions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    chat_id INTEGER NOT NULL,
                    exchange TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    quote TEXT NOT NULL,
                    entry TEXT NOT NULL,
                    stop TEXT NOT NULL,
                    target TEXT NOT NULL,
                    quantity TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'open',
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    triggered_at TEXT,
                    FOREIGN KEY(user_id) REFERENCES users(user_id)
                );
                CREATE INDEX IF NOT EXISTS idx_positions_open ON positions(status, exchange, symbol, quote);
                """
            )

    @staticmethod
    def _user_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
        return dict(row) if row is not None else None

    @staticmethod
    def _position_dict(row: sqlite3.Row) -> dict[str, Any]:
        return dict(row)

    def get_user(self, user_id: int) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute("SELECT * FROM users WHERE user_id = ?", (user_id,)).fetchone()
        return self._user_dict(row)

    def first_user_id(self) -> int | None:
        with self._connect() as connection:
            row = connection.execute("SELECT user_id FROM users ORDER BY created_at LIMIT 1").fetchone()
        return int(row[0]) if row is not None else None

    def upsert_user(self, user_id: int, chat_id: int, username: str) -> dict[str, Any]:
        with self._connect() as connection:
            connection.execute(
                """INSERT INTO users(user_id, chat_id, username) VALUES (?, ?, ?)
                   ON CONFLICT(user_id) DO UPDATE SET chat_id = excluded.chat_id,
                   username = excluded.username""",
                (user_id, chat_id, username),
            )
            row = connection.execute("SELECT * FROM users WHERE user_id = ?", (user_id,)).fetchone()
        return dict(row)

    def update_user(self, user_id: int, **fields: Any) -> None:
        allowed = {"exchange", "capital", "capital_currency", "risk_pct", "sms_enabled"}
        if not fields or any(name not in allowed for name in fields):
            raise ValueError("فیلد نامعتبر برای تنظیمات کاربر")
        columns = ", ".join(f"{name} = ?" for name in fields)
        values = list(fields.values()) + [user_id]
        with self._connect() as connection:
            cursor = connection.execute(f"UPDATE users SET {columns} WHERE user_id = ?", values)
            if cursor.rowcount != 1:
                raise ValueError("کاربر ثبت‌شده پیدا نشد")

    def create_position(
        self,
        *,
        user_id: int,
        chat_id: int,
        exchange: str,
        symbol: str,
        quote: str,
        entry: str,
        stop: str,
        target: str,
        quantity: str,
    ) -> int:
        with self._connect() as connection:
            cursor = connection.execute(
                """INSERT INTO positions
                   (user_id, chat_id, exchange, symbol, quote, entry, stop, target, quantity)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (user_id, chat_id, exchange, symbol, quote, entry, stop, target, quantity),
            )
            return int(cursor.lastrowid)

    def open_positions(self, user_id: int | None = None) -> list[dict[str, Any]]:
        query = "SELECT * FROM positions WHERE status = 'open'"
        parameters: tuple[Any, ...] = ()
        if user_id is not None:
            query += " AND user_id = ?"
            parameters = (user_id,)
        query += " ORDER BY id"
        with self._connect() as connection:
            rows = connection.execute(query, parameters).fetchall()
        return [self._position_dict(row) for row in rows]

    def all_users_with_open_positions(self) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                """SELECT DISTINCT u.* FROM users u JOIN positions p ON p.user_id = u.user_id
                   WHERE p.status = 'open'"""
            ).fetchall()
        return [dict(row) for row in rows]

    def set_position_status(self, position_id: int, user_id: int, status: str) -> bool:
        if status not in {"open", "closed", "stop_hit", "target_hit"}:
            raise ValueError("وضعیت پوزیشن معتبر نیست")
        triggered_at = "CURRENT_TIMESTAMP" if status in {"stop_hit", "target_hit"} else "NULL"
        with self._connect() as connection:
            cursor = connection.execute(
                f"UPDATE positions SET status = ?, triggered_at = {triggered_at} WHERE id = ? AND user_id = ?",
                (status, position_id, user_id),
            )
            return cursor.rowcount == 1

    def get_position(self, position_id: int, user_id: int) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM positions WHERE id = ? AND user_id = ?", (position_id, user_id)
            ).fetchone()
        return self._position_dict(row) if row is not None else None
