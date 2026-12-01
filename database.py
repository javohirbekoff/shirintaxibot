import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

import aiosqlite


DEFAULT_COMMISSION = 1_000
MAX_AMOUNT = 1_000_000_000
MAX_BALANCE = 1_000_000_000_000

ReviewStatus = Literal["pending", "approved", "rejected"]
OrderStatus = Literal["pending", "accepted"]
ClaimStatus = Literal[
    "accepted", "already_taken", "insufficient_balance", "unapproved", "not_found", "not_offered"
]


@dataclass(frozen=True)
class Driver:
    telegram_id: int
    full_name: str
    phone: str = field(repr=False)
    car_model: str
    plate_number: str
    photo_file_id: str = field(repr=False)
    balance: int
    is_approved: bool
    review_status: ReviewStatus
    application_version: int
    is_application_published: bool
    is_review_notified: bool
    is_archived: bool


@dataclass(frozen=True)
class Order:
    id: int
    passenger_id: int
    passenger_name: str
    phone: str = field(repr=False)
    description: str = field(repr=False)
    status: OrderStatus
    driver_id: int | None
    commission: int | None
    is_published: bool
    is_notified: bool
    is_passenger_notified: bool
    is_archived: bool
    created_at: str
    accepted_at: str | None


@dataclass(frozen=True)
class ClaimResult:
    status: ClaimStatus
    order: Order | None = None
    driver: Driver | None = None
    commission: int | None = None


@dataclass(frozen=True)
class OrderOffer:
    driver_id: int
    message_id: int


@dataclass(frozen=True)
class Stats:
    passengers: int
    approved_drivers: int
    accepted_orders: int
    pending_orders: int
    profit: int

    @property
    def total_orders(self) -> int:
        return self.accepted_orders + self.pending_orders


SCHEMA = f"""
CREATE TABLE IF NOT EXISTS users (
    telegram_id INTEGER PRIMARY KEY,
    role TEXT CHECK (role IN ('passenger', 'driver') OR role IS NULL),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS drivers (
    telegram_id INTEGER PRIMARY KEY,
    full_name TEXT NOT NULL,
    phone TEXT NOT NULL,
    car_model TEXT NOT NULL,
    plate_number TEXT NOT NULL,
    photo_file_id TEXT NOT NULL,
    balance INTEGER NOT NULL DEFAULT 0 CHECK (balance BETWEEN 0 AND {MAX_BALANCE}),
    is_approved INTEGER NOT NULL DEFAULT 0 CHECK (is_approved IN (0, 1)),
    review_status TEXT NOT NULL DEFAULT 'pending'
        CHECK (review_status IN ('pending', 'approved', 'rejected')),
    application_version INTEGER NOT NULL DEFAULT 1,
    is_application_published INTEGER NOT NULL DEFAULT 0
        CHECK (is_application_published IN (0, 1)),
    is_review_notified INTEGER NOT NULL DEFAULT 0 CHECK (is_review_notified IN (0, 1)),
    is_archived INTEGER NOT NULL DEFAULT 0 CHECK (is_archived IN (0, 1)),
    CHECK (is_approved = (review_status = 'approved'))
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value INTEGER NOT NULL CHECK (value BETWEEN 0 AND {MAX_AMOUNT})
);

CREATE TABLE IF NOT EXISTS app_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS routes (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE
);

CREATE TABLE IF NOT EXISTS broadcasts (
    id INTEGER PRIMARY KEY,
    audience TEXT NOT NULL CHECK (audience IN ('drivers', 'passengers')),
    status TEXT NOT NULL CHECK (status IN ('running', 'completed', 'interrupted')),
    total INTEGER NOT NULL DEFAULT 0,
    delivered INTEGER NOT NULL DEFAULT 0,
    failed INTEGER NOT NULL DEFAULT 0,
    started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    finished_at TEXT
);

CREATE TABLE IF NOT EXISTS orders (
    id INTEGER PRIMARY KEY,
    passenger_id INTEGER NOT NULL REFERENCES users(telegram_id),
    passenger_name TEXT NOT NULL DEFAULT '',
    phone TEXT NOT NULL,
    description TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'accepted')),
    driver_id INTEGER REFERENCES drivers(telegram_id),
    commission INTEGER CHECK (commission BETWEEN 0 AND {MAX_AMOUNT}),
    confirmation_key TEXT,
    is_published INTEGER NOT NULL DEFAULT 0 CHECK (is_published IN (0, 1)),
    is_notified INTEGER NOT NULL DEFAULT 0 CHECK (is_notified IN (0, 1)),
    is_passenger_notified INTEGER NOT NULL DEFAULT 0 CHECK (is_passenger_notified IN (0, 1)),
    is_archived INTEGER NOT NULL DEFAULT 0 CHECK (is_archived IN (0, 1)),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    accepted_at TEXT,
    UNIQUE (passenger_id, confirmation_key),
    CHECK (
        (status = 'pending' AND driver_id IS NULL AND commission IS NULL AND accepted_at IS NULL)
        OR (status = 'accepted' AND driver_id IS NOT NULL AND commission IS NOT NULL AND accepted_at IS NOT NULL)
    )
);

CREATE TABLE IF NOT EXISTS order_offers (
    order_id INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
    driver_id INTEGER NOT NULL REFERENCES drivers(telegram_id),
    message_id INTEGER NOT NULL,
    PRIMARY KEY (order_id, driver_id)
);

CREATE TABLE IF NOT EXISTS driver_application_deliveries (
    driver_id INTEGER NOT NULL REFERENCES drivers(telegram_id) ON DELETE CASCADE,
    application_version INTEGER NOT NULL,
    admin_id INTEGER NOT NULL,
    PRIMARY KEY (driver_id, application_version, admin_id)
);

CREATE INDEX IF NOT EXISTS drivers_by_balance ON drivers(is_approved, balance);
CREATE INDEX IF NOT EXISTS orders_by_status ON orders(status);
"""


def _driver(row: aiosqlite.Row) -> Driver:
    data = dict(row)
    for key in ("is_approved", "is_application_published", "is_review_notified", "is_archived"):
        data[key] = bool(data[key])
    return Driver(**data)


def _order(row: aiosqlite.Row) -> Order:
    data = dict(row)
    del data["confirmation_key"]
    for key in ("is_published", "is_notified", "is_passenger_notified", "is_archived"):
        data[key] = bool(data[key])
    return Order(**data)


class Database:
    def __init__(self, path: str | Path, default_commission: int = DEFAULT_COMMISSION) -> None:
        if not 0 <= default_commission <= MAX_AMOUNT:
            raise ValueError("Invalid default commission")
        self.path = Path(path)
        self.default_commission = default_commission
        self._claim_lock = asyncio.Lock()

    @asynccontextmanager
    async def _connect(self) -> AsyncIterator[aiosqlite.Connection]:
        async with aiosqlite.connect(self.path, timeout=30) as connection:
            connection.row_factory = aiosqlite.Row
            async with connection.execute("PRAGMA foreign_keys = ON"):
                pass
            yield connection

    @staticmethod
    async def _one(
        connection: aiosqlite.Connection, sql: str, parameters: tuple = ()
    ) -> aiosqlite.Row | None:
        async with connection.execute(sql, parameters) as cursor:
            return await cursor.fetchone()

    async def _ids(self, sql: str, parameters: tuple = ()) -> list[int]:
        async with self._connect() as connection:
            async with connection.execute(sql, parameters) as cursor:
                return [row[0] for row in await cursor.fetchall()]

    async def _change(self, sql: str, parameters: tuple) -> None:
        async with self._connect() as connection:
            async with connection.execute(sql, parameters):
                pass
            await connection.commit()

    async def initialize(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        async with self._connect() as connection:
            async with connection.execute("PRAGMA journal_mode = WAL") as cursor:
                await cursor.fetchone()
            async with connection.executescript(SCHEMA):
                pass
            async with connection.execute("PRAGMA table_info(orders)") as cursor:
                order_columns = {row["name"] for row in await cursor.fetchall()}
            if "passenger_name" not in order_columns:
                async with connection.execute(
                    "ALTER TABLE orders ADD COLUMN passenger_name TEXT NOT NULL DEFAULT ''"
                ):
                    pass
            if "is_passenger_notified" not in order_columns:
                async with connection.execute(
                    "ALTER TABLE orders ADD COLUMN is_passenger_notified INTEGER NOT NULL DEFAULT 0 CHECK (is_passenger_notified IN (0, 1))"
                ):
                    pass
                # Do not send new notifications for old accepted orders during migration.
                async with connection.execute(
                    "UPDATE orders SET is_passenger_notified = 1 WHERE status = 'accepted'"
                ):
                    pass
            async with connection.execute("PRAGMA table_info(users)") as cursor:
                user_columns = {row["name"] for row in await cursor.fetchall()}
            if "role" not in user_columns:
                async with connection.execute(
                    "ALTER TABLE users ADD COLUMN role TEXT CHECK (role IN ('passenger', 'driver') OR role IS NULL)"
                ):
                    pass
            async with connection.execute(
                "INSERT OR IGNORE INTO users(telegram_id, role) SELECT telegram_id, 'driver' FROM drivers"
            ):
                pass
            async with connection.execute(
                "UPDATE users SET role = 'driver' WHERE EXISTS (SELECT 1 FROM drivers WHERE drivers.telegram_id = users.telegram_id)"
            ):
                pass
            async with connection.execute("UPDATE users SET role = 'passenger' WHERE role IS NULL"):
                pass
            async with connection.execute(
                "INSERT OR IGNORE INTO settings(key, value) VALUES ('commission', ?)",
                (self.default_commission,),
            ):
                pass
            async with connection.execute(
                "UPDATE broadcasts SET status = 'interrupted', finished_at = CURRENT_TIMESTAMP WHERE status = 'running'"
            ):
                pass
            version = await self._one(connection, "PRAGMA user_version")
            if version[0] < 2:
                # Earlier versions marked pending orders published even with an empty audience.
                async with connection.execute(
                    """
                    UPDATE orders SET is_published = 0
                    WHERE status = 'pending' AND is_published = 1
                      AND NOT EXISTS (SELECT 1 FROM order_offers WHERE order_id = orders.id)
                    """
                ):
                    pass
                async with connection.execute("PRAGMA user_version = 2"):
                    pass
            await connection.commit()

    async def get_app_setting(self, key: str, default: str = "") -> str:
        async with self._connect() as connection:
            row = await self._one(connection, "SELECT value FROM app_settings WHERE key = ?", (key,))
        return row["value"] if row is not None else default

    async def set_app_setting(self, key: str, value: str) -> None:
        async with self._connect() as connection:
            async with connection.execute(
                """
                INSERT INTO app_settings(key, value) VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (key, value),
            ):
                pass
            await connection.commit()

    async def list_routes(self) -> list[tuple[int, str]]:
        async with self._connect() as connection:
            async with connection.execute("SELECT id, name FROM routes ORDER BY name COLLATE NOCASE") as cursor:
                return [(row["id"], row["name"]) for row in await cursor.fetchall()]

    async def add_route(self, name: str) -> bool:
        async with self._connect() as connection:
            async with connection.execute("INSERT OR IGNORE INTO routes(name) VALUES (?)", (name,)) as cursor:
                added = cursor.rowcount == 1
            await connection.commit()
        return added

    async def remove_route(self, route_id: int) -> bool:
        async with self._connect() as connection:
            async with connection.execute("DELETE FROM routes WHERE id = ?", (route_id,)) as cursor:
                removed = cursor.rowcount == 1
            await connection.commit()
        return removed

    async def start_broadcast(self, audience: str, total: int) -> int:
        if audience not in {"drivers", "passengers"} or total < 0:
            raise ValueError("Invalid broadcast")
        async with self._connect() as connection:
            async with connection.execute(
                "INSERT INTO broadcasts(audience, status, total) VALUES (?, 'running', ?)",
                (audience, total),
            ) as cursor:
                broadcast_id = cursor.lastrowid
            await connection.commit()
        return broadcast_id

    async def update_broadcast_progress(self, broadcast_id: int, delivered: int, failed: int) -> None:
        await self._change(
            "UPDATE broadcasts SET delivered = ?, failed = ? WHERE id = ? AND status = 'running'",
            (delivered, failed, broadcast_id),
        )

    async def finish_broadcast(self, broadcast_id: int, status: str = "completed") -> None:
        if status not in {"completed", "interrupted"}:
            raise ValueError("Invalid broadcast status")
        await self._change(
            """
            UPDATE broadcasts SET status = ?, finished_at = CURRENT_TIMESTAMP
            WHERE id = ? AND status = 'running'
            """,
            (status, broadcast_id),
        )

    async def get_latest_broadcast(self) -> dict[str, object] | None:
        async with self._connect() as connection:
            row = await self._one(connection, "SELECT * FROM broadcasts ORDER BY id DESC LIMIT 1")
        return dict(row) if row is not None else None

    async def choose_role(self, telegram_id: int, role: str) -> bool:
        if role not in {"passenger", "driver"}:
            raise ValueError("Invalid user role")
        async with self._connect() as connection:
            async with connection.execute(
                "INSERT OR IGNORE INTO users(telegram_id, role) VALUES (?, ?)",
                (telegram_id, role),
            ):
                pass
            async with connection.execute(
                "UPDATE users SET role = ? WHERE telegram_id = ? AND role IS NULL",
                (role, telegram_id),
            ):
                pass
            row = await self._one(connection, "SELECT role FROM users WHERE telegram_id = ?", (telegram_id,))
            await connection.commit()
        return row["role"] == role

    async def get_user_role(self, telegram_id: int) -> str | None:
        async with self._connect() as connection:
            row = await self._one(connection, "SELECT role FROM users WHERE telegram_id = ?", (telegram_id,))
        return row["role"] if row is not None else None

    async def register_user(self, telegram_id: int) -> None:
        await self._change(
            "INSERT OR IGNORE INTO users(telegram_id, role) VALUES (?, 'passenger')", (telegram_id,)
        )

    async def list_passenger_ids(self) -> list[int]:
        return await self._ids("SELECT telegram_id FROM users WHERE role = 'passenger' ORDER BY telegram_id")

    async def list_approved_driver_ids(self) -> list[int]:
        return await self._ids(
            "SELECT telegram_id FROM drivers WHERE is_approved = 1 ORDER BY telegram_id"
        )

    async def list_eligible_driver_ids(self) -> list[int]:
        return await self._ids(
            """
            SELECT telegram_id FROM drivers
            WHERE is_approved = 1
              AND balance >= (SELECT value FROM settings WHERE key = 'commission')
            ORDER BY telegram_id
            """
        )

    async def get_driver(self, telegram_id: int) -> Driver | None:
        async with self._connect() as connection:
            row = await self._one(
                connection, "SELECT * FROM drivers WHERE telegram_id = ?", (telegram_id,)
            )
        return _driver(row) if row is not None else None

    async def submit_driver(
        self,
        telegram_id: int,
        full_name: str,
        phone: str,
        car_model: str,
        plate_number: str,
        photo_file_id: str,
    ) -> Driver | None:
        async with self._connect() as connection:
            async with connection.execute(
                """
                INSERT INTO drivers(telegram_id, full_name, phone, car_model, plate_number, photo_file_id)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(telegram_id) DO UPDATE SET
                    full_name = excluded.full_name,
                    phone = excluded.phone,
                    car_model = excluded.car_model,
                    plate_number = excluded.plate_number,
                    photo_file_id = excluded.photo_file_id,
                    review_status = 'pending',
                    application_version = drivers.application_version + 1,
                    is_application_published = 0,
                    is_review_notified = 0,
                    is_archived = 0
                WHERE drivers.review_status = 'rejected'
                """,
                (telegram_id, full_name, phone, car_model, plate_number, photo_file_id),
            ) as cursor:
                if cursor.rowcount != 1:
                    return None
            row = await self._one(
                connection, "SELECT * FROM drivers WHERE telegram_id = ?", (telegram_id,)
            )
            await connection.commit()
        return _driver(row)

    async def review_driver(
        self, telegram_id: int, application_version: int, approved: bool
    ) -> Driver | None:
        review_status = "approved" if approved else "rejected"
        async with self._connect() as connection:
            async with connection.execute(
                """
                UPDATE drivers SET is_approved = ?, review_status = ?
                WHERE telegram_id = ? AND application_version = ? AND review_status = 'pending'
                """,
                (int(approved), review_status, telegram_id, application_version),
            ) as cursor:
                if cursor.rowcount != 1:
                    return None
            row = await self._one(
                connection, "SELECT * FROM drivers WHERE telegram_id = ?", (telegram_id,)
            )
            await connection.commit()
        return _driver(row)

    async def list_unpublished_application_ids(self) -> list[int]:
        return await self._ids(
            """
            SELECT telegram_id FROM drivers
            WHERE review_status = 'pending' AND is_application_published = 0
            ORDER BY telegram_id
            """
        )

    async def list_application_recipients(
        self, driver_id: int, application_version: int
    ) -> list[int]:
        return await self._ids(
            """
            SELECT admin_id FROM driver_application_deliveries
            WHERE driver_id = ? AND application_version = ?
            """,
            (driver_id, application_version),
        )

    async def record_application_recipient(
        self, driver_id: int, application_version: int, admin_id: int
    ) -> None:
        await self._change(
            """
            INSERT OR IGNORE INTO driver_application_deliveries(driver_id, application_version, admin_id)
            VALUES (?, ?, ?)
            """,
            (driver_id, application_version, admin_id),
        )

    async def mark_application_published(self, driver_id: int, application_version: int) -> None:
        await self._change(
            """
            UPDATE drivers SET is_application_published = 1
            WHERE telegram_id = ? AND application_version = ?
            """,
            (driver_id, application_version),
        )

    async def list_unfinished_review_ids(self) -> list[int]:
        return await self._ids(
            """
            SELECT telegram_id FROM drivers
            WHERE review_status != 'pending'
              AND (is_review_notified = 0 OR (is_approved = 1 AND is_archived = 0))
            ORDER BY telegram_id
            """
        )

    async def mark_review_notified(self, driver_id: int, application_version: int) -> None:
        await self._change(
            """
            UPDATE drivers SET is_review_notified = 1
            WHERE telegram_id = ? AND application_version = ? AND review_status != 'pending'
            """,
            (driver_id, application_version),
        )

    async def mark_driver_archived(self, driver_id: int, application_version: int) -> None:
        await self._change(
            """
            UPDATE drivers SET is_archived = 1
            WHERE telegram_id = ? AND application_version = ? AND is_approved = 1
            """,
            (driver_id, application_version),
        )

    async def add_balance(self, telegram_id: int, amount: int) -> int | None:
        if not 1 <= amount <= MAX_AMOUNT:
            raise ValueError("Invalid top-up amount")
        async with self._connect() as connection:
            async with connection.execute(
                """
                UPDATE drivers SET balance = balance + ?
                WHERE telegram_id = ? AND is_approved = 1 AND balance <= ?
                """,
                (amount, telegram_id, MAX_BALANCE - amount),
            ) as cursor:
                balance_changed = cursor.rowcount == 1
            row = await self._one(
                connection,
                "SELECT balance FROM drivers WHERE telegram_id = ? AND is_approved = 1",
                (telegram_id,),
            )
            if row is None:
                return None
            if not balance_changed:
                raise OverflowError("Driver balance limit exceeded")
            await connection.commit()
            return row["balance"]

    async def subtract_balance(self, telegram_id: int, amount: int) -> int | None:
        if not 1 <= amount <= MAX_AMOUNT:
            raise ValueError("Invalid withdrawal amount")
        async with self._connect() as connection:
            async with connection.execute(
                """
                UPDATE drivers SET balance = balance - ?
                WHERE telegram_id = ? AND is_approved = 1 AND balance >= ?
                """,
                (amount, telegram_id, amount),
            ) as cursor:
                changed = cursor.rowcount == 1
            row = await self._one(
                connection,
                "SELECT balance FROM drivers WHERE telegram_id = ? AND is_approved = 1",
                (telegram_id,),
            )
            if row is None or not changed:
                return None
            await connection.commit()
            return row["balance"]

    async def get_commission(self) -> int:
        async with self._connect() as connection:
            row = await self._one(connection, "SELECT value FROM settings WHERE key = 'commission'")
            return row["value"]

    async def set_commission(self, amount: int) -> None:
        if not 0 <= amount <= MAX_AMOUNT:
            raise ValueError("Invalid commission")
        await self._change("UPDATE settings SET value = ? WHERE key = 'commission'", (amount,))

    async def get_stats(self) -> Stats:
        async with self._connect() as connection:
            row = await self._one(
                connection,
                """
                SELECT
                    (SELECT COUNT(*) FROM users WHERE role = 'passenger') AS passengers,
                    (SELECT COUNT(*) FROM drivers WHERE is_approved = 1) AS approved_drivers,
                    COUNT(CASE WHEN status = 'accepted' THEN 1 END) AS accepted_orders,
                    COUNT(CASE WHEN status = 'pending' THEN 1 END) AS pending_orders,
                    COALESCE(SUM(commission), 0) AS profit
                FROM orders
                """,
            )
        return Stats(**dict(row))

    async def create_order(
        self,
        passenger_id: int,
        passenger_name: str,
        phone: str,
        description: str,
        confirmation_key: str | None = None,
    ) -> int:
        async with self._connect() as connection:
            async with connection.execute(
                "INSERT OR IGNORE INTO users(telegram_id, role) VALUES (?, 'passenger')", (passenger_id,)
            ):
                pass
            async with connection.execute(
                """
                INSERT INTO orders(passenger_id, passenger_name, phone, description, confirmation_key)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(passenger_id, confirmation_key) DO NOTHING
                """,
                (passenger_id, passenger_name, phone, description, confirmation_key),
            ) as cursor:
                order_id = cursor.lastrowid if cursor.rowcount == 1 else None
            if order_id is None:
                row = await self._one(
                    connection,
                    "SELECT id FROM orders WHERE passenger_id = ? AND confirmation_key = ?",
                    (passenger_id, confirmation_key),
                )
                order_id = row["id"]
            await connection.commit()
        return order_id

    async def get_order(self, order_id: int) -> Order | None:
        async with self._connect() as connection:
            row = await self._one(connection, "SELECT * FROM orders WHERE id = ?", (order_id,))
        return _order(row) if row is not None else None

    async def claim_order(
        self, order_id: int, driver_id: int, *, offer_message_id: int | None = None
    ) -> ClaimResult:
        async with self._claim_lock, self._connect() as connection:
            async with connection.execute("BEGIN IMMEDIATE"):
                pass
            driver = await self._one(
                connection,
                "SELECT * FROM drivers WHERE telegram_id = ? AND is_approved = 1",
                (driver_id,),
            )
            if driver is None:
                return ClaimResult("unapproved")

            order = await self._one(connection, "SELECT * FROM orders WHERE id = ?", (order_id,))
            if order is None:
                return ClaimResult("not_found")
            if order["status"] != "pending":
                if order["driver_id"] == driver_id:
                    return ClaimResult("already_taken", _order(order), _driver(driver), order["commission"])
                return ClaimResult("already_taken")

            setting = await self._one(connection, "SELECT value FROM settings WHERE key = 'commission'")
            commission = setting["value"]
            if driver["balance"] < commission:
                return ClaimResult("insufficient_balance", commission=commission)

            if offer_message_id is not None:
                offer = await self._one(
                    connection,
                    """
                    SELECT 1 FROM order_offers
                    WHERE order_id = ? AND driver_id = ? AND message_id = ?
                    """,
                    (order_id, driver_id, offer_message_id),
                )
                if offer is None:
                    return ClaimResult("not_offered")

            async with connection.execute(
                """
                UPDATE orders SET status = 'accepted', driver_id = ?, commission = ?,
                    accepted_at = CURRENT_TIMESTAMP
                WHERE id = ? AND status = 'pending'
                """,
                (driver_id, commission, order_id),
            ) as cursor:
                if cursor.rowcount != 1:
                    return ClaimResult("already_taken")

            async with connection.execute(
                """
                UPDATE drivers SET balance = balance - ?
                WHERE telegram_id = ? AND is_approved = 1 AND balance >= ?
                """,
                (commission, driver_id, commission),
            ) as cursor:
                if cursor.rowcount != 1:
                    return ClaimResult("insufficient_balance", commission=commission)

            order = await self._one(connection, "SELECT * FROM orders WHERE id = ?", (order_id,))
            driver = await self._one(
                connection, "SELECT * FROM drivers WHERE telegram_id = ?", (driver_id,)
            )
            await connection.commit()
            return ClaimResult("accepted", _order(order), _driver(driver), commission)

    async def record_order_offer(self, order_id: int, driver_id: int, message_id: int) -> bool:
        async with self._connect() as connection:
            async with connection.execute(
                """
                INSERT INTO order_offers(order_id, driver_id, message_id) VALUES (?, ?, ?)
                ON CONFLICT(order_id, driver_id) DO UPDATE SET message_id = excluded.message_id
                """,
                (order_id, driver_id, message_id),
            ):
                pass
            row = await self._one(connection, "SELECT status FROM orders WHERE id = ?", (order_id,))
            await connection.commit()
        return row["status"] == "pending"

    async def list_order_offers(self, order_id: int) -> list[OrderOffer]:
        async with self._connect() as connection:
            async with connection.execute(
                "SELECT driver_id, message_id FROM order_offers WHERE order_id = ?", (order_id,)
            ) as cursor:
                return [OrderOffer(row["driver_id"], row["message_id"]) for row in await cursor.fetchall()]

    async def delete_order_offer(self, order_id: int, driver_id: int, message_id: int) -> None:
        await self._change(
            "DELETE FROM order_offers WHERE order_id = ? AND driver_id = ? AND message_id = ?",
            (order_id, driver_id, message_id),
        )

    async def list_unpublished_order_ids(self) -> list[int]:
        return await self._ids(
            """
            SELECT id FROM orders
            WHERE status = 'pending' AND is_published = 0
              AND EXISTS (
                SELECT 1 FROM drivers WHERE is_approved = 1
                AND balance >= (SELECT value FROM settings WHERE key = 'commission')
              )
            ORDER BY id
            """
        )

    async def mark_order_published(self, order_id: int) -> None:
        await self._change("UPDATE orders SET is_published = 1 WHERE id = ?", (order_id,))

    async def list_unfinished_order_ids(self) -> list[int]:
        return await self._ids(
            """
            SELECT id FROM orders
            WHERE status = 'accepted' AND (
                is_notified = 0 OR is_archived = 0
                OR is_passenger_notified = 0
                OR EXISTS (SELECT 1 FROM order_offers WHERE order_offers.order_id = orders.id)
            )
            ORDER BY id
            """
        )

    async def mark_order_notified(self, order_id: int) -> None:
        await self._change(
            "UPDATE orders SET is_notified = 1 WHERE id = ? AND status = 'accepted'", (order_id,)
        )

    async def mark_passenger_notified(self, order_id: int) -> None:
        await self._change(
            "UPDATE orders SET is_passenger_notified = 1 WHERE id = ? AND status = 'accepted'",
            (order_id,),
        )

    async def mark_order_archived(self, order_id: int) -> None:
        await self._change(
            "UPDATE orders SET is_archived = 1 WHERE id = ? AND status = 'accepted'", (order_id,)
        )
