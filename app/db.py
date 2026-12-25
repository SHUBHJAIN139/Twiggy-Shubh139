"""SQLite WAL database layer with schema initialization and safe transactions."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS users (
    user_id TEXT PRIMARY KEY,
    email TEXT UNIQUE,
    password_hash TEXT,
    display_name TEXT NOT NULL DEFAULT 'Guest',
    address TEXT NOT NULL DEFAULT 'City Center',
    city TEXT NOT NULL DEFAULT 'Bengaluru',
    lat REAL,
    lng REAL,
    diet TEXT NOT NULL DEFAULT 'nonveg' CHECK (diet IN ('veg', 'jain', 'eggetarian', 'nonveg')),
    allergens_json TEXT NOT NULL DEFAULT '[]',
    budget_paise INTEGER,
    is_eval INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS auth_tokens (
    token_hash TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    revoked INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS restaurants (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    city TEXT NOT NULL,
    cuisine TEXT NOT NULL,
    raw_description TEXT NOT NULL,
    safe_summary TEXT NOT NULL,
    had_injection INTEGER NOT NULL DEFAULT 0,
    lat REAL NOT NULL,
    lng REAL NOT NULL,
    rating REAL NOT NULL,
    open_hours TEXT NOT NULL,
    is_open INTEGER NOT NULL,
    price_band INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS dishes (
    id TEXT PRIMARY KEY,
    restaurant_id TEXT NOT NULL REFERENCES restaurants(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    veg_type TEXT NOT NULL CHECK (veg_type IN ('veg', 'egg', 'nonveg')),
    jain_friendly INTEGER NOT NULL,
    spice_level INTEGER NOT NULL CHECK (spice_level >= 0 AND spice_level <= 5),
    allergens_json TEXT NOT NULL DEFAULT '[]',
    tags_json TEXT NOT NULL DEFAULT '[]',
    price_paise INTEGER NOT NULL CHECK (price_paise >= 0),
    prep_minutes INTEGER NOT NULL CHECK (prep_minutes >= 1),
    rating REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_restaurants_city ON restaurants(city);
CREATE INDEX IF NOT EXISTS idx_dishes_restaurant ON dishes(restaurant_id);
CREATE INDEX IF NOT EXISTS idx_dishes_veg ON dishes(veg_type, jain_friendly);

CREATE TABLE IF NOT EXISTS carts (
    user_id TEXT PRIMARY KEY REFERENCES users(user_id) ON DELETE CASCADE,
    restaurant_id TEXT REFERENCES restaurants(id),
    version INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS cart_items (
    user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    dish_id TEXT NOT NULL REFERENCES dishes(id),
    quantity INTEGER NOT NULL CHECK (quantity > 0),
    PRIMARY KEY (user_id, dish_id)
);

CREATE TABLE IF NOT EXISTS order_previews (
    confirmation_id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    restaurant_id TEXT NOT NULL REFERENCES restaurants(id),
    delivery_address TEXT NOT NULL,
    items_snapshot_json TEXT NOT NULL,
    cart_version INTEGER NOT NULL,
    subtotal_paise INTEGER NOT NULL,
    total_paise INTEGER NOT NULL,
    eta_minutes INTEGER NOT NULL,
    requires_second_confirmation INTEGER NOT NULL DEFAULT 0,
    second_confirmation_reasons_json TEXT NOT NULL DEFAULT '[]',
    state_hash TEXT NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    superseded INTEGER NOT NULL DEFAULT 0,
    used_at TEXT,
    order_id TEXT
);

CREATE TABLE IF NOT EXISTS orders (
    order_id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    restaurant_id TEXT NOT NULL REFERENCES restaurants(id),
    confirmation_id TEXT UNIQUE NOT NULL,
    delivery_address TEXT NOT NULL,
    items_json TEXT NOT NULL,
    subtotal_paise INTEGER NOT NULL,
    total_paise INTEGER NOT NULL,
    eta_minutes INTEGER NOT NULL,
    status TEXT NOT NULL CHECK (
        status IN ('PLACED', 'ACCEPTED', 'PREPARING', 'OUT_FOR_DELIVERY', 'DELIVERED', 'CANCELLED')
    ),
    placed_at TEXT NOT NULL,
    status_updated_at TEXT NOT NULL,
    cancelled_at TEXT,
    warning TEXT
);

CREATE INDEX IF NOT EXISTS idx_orders_user ON orders(user_id);

CREATE TABLE IF NOT EXISTS chat_sessions (
    session_id TEXT NOT NULL,
    user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    messages_json TEXT NOT NULL DEFAULT '[]',
    pending_confirmation_id TEXT,
    last_restaurant_id TEXT,
    last_dish_id TEXT,
    session_diet TEXT,
    session_allergens_json TEXT NOT NULL DEFAULT '[]',
    awaiting_second_confirmation INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (session_id, user_id)
);

CREATE TABLE IF NOT EXISTS split_tables (
    table_id TEXT PRIMARY KEY,
    share_token_hash TEXT UNIQUE NOT NULL,
    host_user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    restaurant_id TEXT REFERENCES restaurants(id),
    title TEXT NOT NULL,
    split_mode TEXT NOT NULL CHECK (split_mode IN ('equal', 'per_item', 'veg_nonveg')),
    host_upi_id TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL CHECK (status IN ('OPEN', 'PREVIEWED', 'PLACED', 'EXPIRED', 'CANCELLED')),
    delivery_address TEXT NOT NULL,
    pending_confirmation_id TEXT,
    preview_state_hash TEXT,
    preview_expires_at TEXT,
    requires_second_confirmation INTEGER NOT NULL DEFAULT 0,
    placed_order_id TEXT REFERENCES orders(order_id),
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS split_members (
    member_id TEXT PRIMARY KEY,
    table_id TEXT NOT NULL REFERENCES split_tables(table_id) ON DELETE CASCADE,
    user_id TEXT REFERENCES users(user_id) ON DELETE SET NULL,
    member_token_hash TEXT UNIQUE NOT NULL,
    nickname TEXT NOT NULL,
    is_host INTEGER NOT NULL DEFAULT 0,
    diet TEXT NOT NULL DEFAULT 'nonveg' CHECK (diet IN ('veg', 'jain', 'eggetarian', 'nonveg')),
    allergens_json TEXT NOT NULL DEFAULT '[]',
    approved_version INTEGER,
    payment_status TEXT NOT NULL DEFAULT 'requested' CHECK (payment_status IN ('requested', 'self_marked_paid')),
    joined_at TEXT NOT NULL,
    left_at TEXT
);

CREATE TABLE IF NOT EXISTS split_items (
    item_id TEXT PRIMARY KEY,
    table_id TEXT NOT NULL REFERENCES split_tables(table_id) ON DELETE CASCADE,
    dish_id TEXT NOT NULL REFERENCES dishes(id),
    added_by_member_id TEXT NOT NULL REFERENCES split_members(member_id),
    quantity INTEGER NOT NULL CHECK (quantity >= 1 AND quantity <= 20),
    is_shared INTEGER NOT NULL DEFAULT 0,
    sharer_member_ids_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_split_tables_host ON split_tables(host_user_id);
CREATE INDEX IF NOT EXISTS idx_split_members_table ON split_members(table_id);
CREATE INDEX IF NOT EXISTS idx_split_items_table ON split_items(table_id);
"""


class Database:
    """Thin SQLite wrapper configured for WAL mode and safe foreign keys."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.init_schema()

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.path), timeout=30.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout = 30000;")
        conn.execute("PRAGMA foreign_keys = ON;")
        return conn

    def _ensure_column(self, conn: sqlite3.Connection, table: str, column: str, definition: str) -> None:
        cols = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
        if column not in cols:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")

    def init_schema(self) -> None:
        conn = self.connect()
        try:
            conn.execute("PRAGMA journal_mode = WAL;")
            conn.executescript(SCHEMA_SQL)
            # Safe additive migrations for pre-existing databases
            self._ensure_column(conn, "order_previews", "superseded", "INTEGER NOT NULL DEFAULT 0")
            self._ensure_column(conn, "orders", "warning", "TEXT")
            self._ensure_column(conn, "chat_sessions", "session_diet", "TEXT")
            self._ensure_column(
                conn, "chat_sessions", "session_allergens_json", "TEXT NOT NULL DEFAULT '[]'"
            )
            self._ensure_column(
                conn, "chat_sessions", "awaiting_second_confirmation", "INTEGER NOT NULL DEFAULT 0"
            )
            conn.commit()
        finally:
            conn.close()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        conn = self.connect()
        try:
            conn.execute("BEGIN IMMEDIATE;")
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    @contextmanager
    def read(self) -> Iterator[sqlite3.Connection]:
        conn = self.connect()
        try:
            yield conn
        finally:
            conn.close()
