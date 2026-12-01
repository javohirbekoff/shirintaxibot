from __future__ import annotations

import asyncio
from contextlib import closing
import sqlite3
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

from aiogram.enums import ChatType

from config import Config
from database import SCHEMA, ClaimResult, Database, Driver, Order, OrderOffer
from services import TaxiServices


class MemoryDatabase:
    """Fast isolated database double for the 100-order service flow test."""

    def __init__(self, driver: Driver, commission: int) -> None:
        self.driver = driver
        self.commission = commission
        self.orders: dict[int, Order] = {}
        self.offers: dict[int, dict[int, int]] = {}

    async def get_order(self, order_id: int) -> Order | None:
        return self.orders.get(order_id)

    async def get_driver(self, telegram_id: int) -> Driver | None:
        return self.driver if telegram_id == self.driver.telegram_id else None

    async def list_order_offers(self, order_id: int) -> list[OrderOffer]:
        return [OrderOffer(driver_id, message_id) for driver_id, message_id in self.offers.get(order_id, {}).items()]

    async def list_eligible_driver_ids(self) -> list[int]:
        if self.driver.is_approved and self.driver.balance >= self.commission:
            return [self.driver.telegram_id]
        return []

    async def record_order_offer(self, order_id: int, driver_id: int, message_id: int) -> bool:
        self.offers.setdefault(order_id, {})[driver_id] = message_id
        return self.orders[order_id].status == "pending"

    async def mark_order_published(self, order_id: int) -> None:
        self.orders[order_id] = replace(self.orders[order_id], is_published=True)

    async def claim_order(self, order_id: int, driver_id: int, *, offer_message_id: int) -> ClaimResult:
        order = self.orders[order_id]
        if order.status != "pending":
            return ClaimResult("already_taken", order, self.driver, order.commission)
        if driver_id != self.driver.telegram_id or not self.driver.is_approved:
            return ClaimResult("unapproved")
        if self.offers.get(order_id, {}).get(driver_id) != offer_message_id:
            return ClaimResult("not_offered")
        if self.driver.balance < self.commission:
            return ClaimResult("insufficient_balance", commission=self.commission)
        self.driver = replace(self.driver, balance=self.driver.balance - self.commission)
        order = replace(
            order,
            status="accepted",
            driver_id=driver_id,
            commission=self.commission,
            accepted_at="test-time",
        )
        self.orders[order_id] = order
        return ClaimResult("accepted", order, self.driver, self.commission)

    async def mark_order_notified(self, order_id: int) -> None:
        self.orders[order_id] = replace(self.orders[order_id], is_notified=True)

    async def mark_passenger_notified(self, order_id: int) -> None:
        self.orders[order_id] = replace(self.orders[order_id], is_passenger_notified=True)

    async def mark_order_archived(self, order_id: int) -> None:
        self.orders[order_id] = replace(self.orders[order_id], is_archived=True)

    async def delete_order_offer(self, order_id: int, driver_id: int, message_id: int) -> None:
        self.offers.get(order_id, {}).pop(driver_id, None)


class FakeTelegram:
    def __init__(self) -> None:
        self.next_message_id = 1
        self.sent_messages: list[dict[str, object]] = []

    async def send_message(self, chat_id: int, text: str, **kwargs: object) -> SimpleNamespace:
        self.sent_messages.append({"chat_id": chat_id, "text": text, **kwargs})
        message = SimpleNamespace(message_id=self.next_message_id)
        self.next_message_id += 1
        return message

    async def get_chat(self, chat_id: int) -> SimpleNamespace:
        return SimpleNamespace(type=ChatType.CHANNEL, username=None, active_usernames=[])

    async def edit_message_text(self, *, chat_id: int, message_id: int, text: str, **kwargs: object) -> None:
        return None

    async def delete_message(self, chat_id: int, message_id: int) -> None:
        return None


class OrderDeliveryTest(unittest.IsolatedAsyncioTestCase):
    async def test_order_stays_pending_when_no_driver_can_pay_commission(self) -> None:
        driver = Driver(
            telegram_id=9003,
            full_name="Balansi kam haydovchi",
            phone="+998901112233",
            car_model="Test car",
            plate_number="01 A 123 BC",
            photo_file_id="test-photo",
            balance=0,
            is_approved=True,
            review_status="approved",
            application_version=1,
            is_application_published=True,
            is_review_notified=True,
            is_archived=True,
        )
        db = MemoryDatabase(driver, commission=1_000)
        db.orders[1] = Order(
            id=1,
            passenger_id=20_001,
            passenger_name="Test Yo‘lovchi",
            phone="+998907776655",
            description="Test manzil",
            status="pending",
            driver_id=None,
            commission=None,
            is_published=False,
            is_notified=False,
            is_passenger_notified=False,
            is_archived=False,
            created_at="test-time",
            accepted_at=None,
        )
        telegram = FakeTelegram()
        config = Config("1:TESTTOKEN", (8001,), -1001234567891, -1001234567890, None, Path("test.sqlite3"))
        services = TaxiServices(telegram, db, config)

        self.assertEqual(await services.publish_order(1), 0)
        self.assertFalse(db.orders[1].is_published)
        self.assertEqual(telegram.sent_messages, [])

    async def test_existing_sqlite_database_migrates_notification_columns(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "legacy.sqlite3"
            legacy_schema = SCHEMA.replace(
                "    passenger_name TEXT NOT NULL DEFAULT '',\n", ""
            ).replace(
                "    is_passenger_notified INTEGER NOT NULL DEFAULT 0 CHECK (is_passenger_notified IN (0, 1)),\n",
                "",
            )
            with closing(sqlite3.connect(path)) as connection:
                connection.executescript(legacy_schema)

            await Database(path).initialize()
            with closing(sqlite3.connect(path)) as connection:
                columns = {row[1] for row in connection.execute("PRAGMA table_info(orders)")}
            self.assertIn("passenger_name", columns)
            self.assertIn("is_passenger_notified", columns)

    async def test_database_stores_passenger_name_and_notification_state(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            db = Database(Path(directory) / "order.sqlite3")
            await db.initialize()
            order_id = await db.create_order(
                passenger_id=101,
                passenger_name="Test Yo‘lovchi",
                phone="+998901112233",
                description="Test manzil",
                confirmation_key="test-confirmation",
            )
            order = await db.get_order(order_id)
            self.assertEqual(order.passenger_name, "Test Yo‘lovchi")
            self.assertFalse(order.is_passenger_notified)

    async def test_sqlite_claim_notifies_passenger_and_archives_both_parties(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "full-flow.sqlite3"
            db = Database(path)
            await db.initialize()
            driver_id = 9002
            await db.submit_driver(
                driver_id,
                "Real DB Haydovchi",
                "+998901112233",
                "Chevrolet Cobalt",
                "01 A 123 BC",
                "test-photo",
            )
            driver = await db.get_driver(driver_id)
            approved_driver = await db.review_driver(driver_id, driver.application_version, True)
            self.assertIsNotNone(approved_driver)
            await db.add_balance(driver_id, 1_000)

            orders_channel_id = -1001234567890
            config = Config(
                bot_token="1:TESTTOKEN",
                admin_ids=(8001,),
                drivers_channel_id=-1001234567891,
                orders_channel_id=orders_channel_id,
                admin_username=None,
                db_path=path,
            )
            telegram = FakeTelegram()
            services = TaxiServices(telegram, db, config)
            order_id = await db.create_order(
                passenger_id=20_001,
                passenger_name="Real DB Yo‘lovchi",
                phone="+998907776655",
                description="Test manzil",
                confirmation_key="real-db-flow",
            )

            self.assertEqual(await services.publish_order(order_id), 1)
            offer = (await db.list_order_offers(order_id))[0]
            claim = await db.claim_order(order_id, driver_id, offer_message_id=offer.message_id)
            self.assertEqual(claim.status, "accepted")
            self.assertTrue(await services.complete_order(order_id))

            order = await db.get_order(order_id)
            self.assertTrue(order.is_notified)
            self.assertTrue(order.is_passenger_notified)
            self.assertTrue(order.is_archived)
            passenger_message = next(item for item in telegram.sent_messages if item["chat_id"] == 20_001)
            archive_message = next(item for item in telegram.sent_messages if item["chat_id"] == orders_channel_id)
            self.assertIn("Real DB Haydovchi", passenger_message["text"])
            self.assertIn("01 A 123 BC", passenger_message["text"])
            self.assertIn("Real DB Yo‘lovchi", archive_message["text"])
            self.assertIn("Real DB Haydovchi", archive_message["text"])

    async def test_100_orders_reach_driver_passengers_and_archive(self) -> None:
        driver_id = 9001
        driver = Driver(
            telegram_id=driver_id,
            full_name="Test Haydovchi",
            phone="+998901112233",
            car_model="Chevrolet Cobalt",
            plate_number="01 A 123 BC",
            photo_file_id="test-photo",
            balance=100_000,
            is_approved=True,
            review_status="approved",
            application_version=1,
            is_application_published=True,
            is_review_notified=True,
            is_archived=True,
        )
        orders_channel_id = -1001234567890
        db = MemoryDatabase(driver, commission=1_000)
        telegram = FakeTelegram()
        config = Config(
            bot_token="1:TESTTOKEN",
            admin_ids=(8001,),
            drivers_channel_id=-1001234567891,
            orders_channel_id=orders_channel_id,
            admin_username=None,
            db_path=Path("test.sqlite3"),
        )
        services = TaxiServices(telegram, db, config)

        for index in range(100):
            passenger_id = 20_000 + index
            order_id = index + 1
            db.orders[order_id] = Order(
                id=order_id,
                passenger_id=passenger_id,
                passenger_name=f"Test Yo‘lovchi {index}",
                phone=f"+99890123{index:04d}",
                description=f"Test manzil {index}",
                status="pending",
                driver_id=None,
                commission=None,
                is_published=False,
                is_notified=False,
                is_passenger_notified=False,
                is_archived=False,
                created_at="test-time",
                accepted_at=None,
            )

        delivered_counts = await asyncio.gather(*(services.publish_order(order_id) for order_id in range(1, 101)))
        self.assertEqual(delivered_counts, [1] * 100)

        async def accept_order(order_id: int) -> str:
            offer = (await db.list_order_offers(order_id))[0]
            claim = await db.claim_order(order_id, driver_id, offer_message_id=offer.message_id)
            return claim.status

        claim_results = await asyncio.gather(*(accept_order(order_id) for order_id in range(1, 101)))
        self.assertEqual(claim_results, ["accepted"] * 100)

        completion_results = await asyncio.gather(*(services.complete_order(order_id) for order_id in range(1, 101)))
        self.assertEqual(completion_results, [True] * 100)

        passenger_messages = [
            message for message in telegram.sent_messages
            if 20_000 <= message["chat_id"] < 20_100
        ]
        driver_messages = [message for message in telegram.sent_messages if message["chat_id"] == driver_id]
        archive_messages = [
            message for message in telegram.sent_messages if message["chat_id"] == orders_channel_id
        ]
        self.assertEqual(len(passenger_messages), 100)
        self.assertEqual(len(driver_messages), 200)
        self.assertEqual(len(archive_messages), 100)
        for index, message in enumerate(passenger_messages):
            self.assertIn("Test Haydovchi", message["text"])
            self.assertIn("+998901112233", message["text"])
            self.assertIn("Chevrolet Cobalt", message["text"])
            self.assertIn("01 A 123 BC", message["text"])
        for index, message in enumerate(archive_messages):
            self.assertIn(f"Test Yo‘lovchi {index}", message["text"])
            self.assertIn("Test Haydovchi", message["text"])
            self.assertIn("01 A 123 BC", message["text"])
        self.assertEqual(db.driver.balance, 0)


if __name__ == "__main__":
    unittest.main()
