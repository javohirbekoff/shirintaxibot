import asyncio
import logging
import re
import unicodedata
from collections.abc import Awaitable, Callable
from html import escape
from typing import ParamSpec, TypeVar

from aiogram import Bot
from aiogram.enums import ChatType, ParseMode
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramNotFound,
    TelegramRetryAfter,
)
from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    LinkPreviewOptions,
    ReplyKeyboardMarkup,
)

from config import Config
from database import Database, Driver, Order, OrderOffer

logger = logging.getLogger(__name__)
P = ParamSpec("P")
T = TypeVar("T")

_PHONE_LIKE = re.compile(r"\+?\d(?:[\W_]*\d){6,}")
_NO_PREVIEW = LinkPreviewOptions(is_disabled=True)
_PERMANENT_CHAT_ERRORS = (TelegramBadRequest, TelegramForbiddenError, TelegramNotFound)


class PrivateChannelError(ValueError):
    pass


async def send_with_retry(
    operation: Callable[P, Awaitable[T]], *args: P.args, **kwargs: P.kwargs
) -> T:
    for _ in range(2):
        try:
            return await operation(*args, **kwargs)
        except TelegramRetryAfter as error:
            await asyncio.sleep(error.retry_after + 0.1)
    return await operation(*args, **kwargs)


async def send_private_channel(
    bot: Bot, chat_id: int, operation: Callable[..., Awaitable[T]], **kwargs: object
) -> T:
    chat = await send_with_retry(bot.get_chat, chat_id)
    if chat.type != ChatType.CHANNEL or chat.username or chat.active_usernames:
        raise PrivateChannelError("Yopiq Telegram kanali kerak.")
    return await send_with_retry(operation, chat_id=chat_id, protect_content=True, **kwargs)


def _archive_error(error: TelegramAPIError | PrivateChannelError) -> str:
    if isinstance(error, PrivateChannelError):
        return str(error)
    if isinstance(error, TelegramBadRequest) and "chat not found" in error.message.lower():
        return "Kanal topilmadi. Haqiqiy kanal ID sini va botning kanaldagi a’zoligini tekshiring."
    if isinstance(error, (TelegramBadRequest, TelegramForbiddenError)) and any(
        reason in error.message.lower()
        for reason in ("not enough rights", "chat_admin_required", "chat_write_forbidden", "not a member")
    ):
        return "Botga kanalda post yuborish huquqini bering."
    return f"{type(error.method).__name__} ({type(error).__name__})"


def driver_caption(driver: Driver) -> str:
    return (
        f"<b>Ism va familiya</b> {escape(driver.full_name)}\n"
        f"<b>Telefon</b> {escape(driver.phone)}\n"
        f"<b>Mashina</b> {escape(driver.car_model)}\n"
        f"<b>Davlat raqami</b> {escape(driver.plate_number)}\n"
        f"<b>Telegram ID</b> <code>{driver.telegram_id}</code>"
    )


def public_description(order: Order) -> str:
    text = unicodedata.normalize("NFKC", order.description)
    text = "".join(str(unicodedata.decimal(char)) if char.isdecimal() else char for char in text)
    # Also catch the registered number when it is separated by words or symbols.
    digits = "".join(char for char in order.phone if char.isdecimal())
    if digits.startswith("998") and len(digits) == 12:
        digits = digits[3:]
    if digits:
        separated = r"\D*".join(map(re.escape, digits))
        text = re.sub(r"(?:\+?9\D*9\D*8\D*)?" + separated, "[telefon yashirildi]", text)
    return escape(_PHONE_LIKE.sub("[telefon yashirildi]", text))


class TaxiServices:
    def __init__(self, bot: Bot, db: Database, config: Config) -> None:
        self.bot = bot
        self.db = db
        self.config = config
        self._publish_lock = asyncio.Lock()
        self._application_lock = asyncio.Lock()
        self._review_lock = asyncio.Lock()
        self._winner_lock = asyncio.Lock()
        self._passenger_lock = asyncio.Lock()
        self._finish_lock = asyncio.Lock()
        self._wakeup = asyncio.Event()

    def wake_delivery(self) -> None:
        self._wakeup.set()

    async def publish_order(self, order_id: int) -> int:
        async with self._publish_lock:
            order = await self.db.get_order(order_id)
            if order is None or order.status != "pending":
                return 0
            existing_offers = await self.db.list_order_offers(order_id)
            if order.is_published:
                return len(existing_offers)
            eligible_drivers = await self.db.list_eligible_driver_ids()
            if not eligible_drivers:
                logger.warning(
                    "Order %s saved but not delivered: no approved driver has enough balance",
                    order_id,
                )
                return 0

            delivered = {offer.driver_id for offer in existing_offers}
            keyboard = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(
                text="🚖 Taksi chaqirish", callback_data=f"driver:claim:{order_id}",
            )]])
            offer_text = f"🚕 <b>Yangi zakaz #{order_id}</b>\n\n{public_description(order)}"
            retry_needed = False
            for driver_id in eligible_drivers:
                if driver_id in delivered:
                    continue
                try:
                    message = await send_with_retry(
                        self.bot.send_message,
                        driver_id,
                        offer_text,
                        parse_mode=ParseMode.HTML,
                        link_preview_options=_NO_PREVIEW,
                        protect_content=True,
                        reply_markup=keyboard,
                    )
                except _PERMANENT_CHAT_ERRORS as error:
                    logger.info("Offer %s to driver %s unavailable (%s)", order_id, driver_id, type(error).__name__)
                except TelegramAPIError as error:
                    retry_needed = True
                    logger.warning("Offer %s to driver %s failed (%s)", order_id, driver_id, type(error).__name__)
                else:
                    is_pending = await self.db.record_order_offer(order_id, driver_id, message.message_id)
                    delivered.add(driver_id)
                    if not is_pending:
                        self._wakeup.set()
                        return len(delivered)
                await asyncio.sleep(0.05)
            if delivered and not retry_needed:
                await self.db.mark_order_published(order_id)
            if not delivered:
                logger.warning(
                    "Order %s saved but no driver chat accepted the offer; delivery will retry",
                    order_id,
                )
            return len(delivered)

    async def request_driver_review(self, driver_id: int) -> bool:
        async with self._application_lock:
            driver = await self.db.get_driver(driver_id)
            if driver is None or driver.review_status != "pending":
                return False
            if driver.is_application_published:
                return True

            version = driver.application_version
            delivered = set(await self.db.list_application_recipients(driver_id, version))
            keyboard = InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="✅ Tasdiqlash", callback_data=f"admin:review:approve:{driver_id}:{version}"),
                InlineKeyboardButton(text="❌ Rad etish", callback_data=f"admin:review:reject:{driver_id}:{version}"),
            ]])
            for admin_id in self.config.admin_ids:
                if admin_id in delivered:
                    continue
                try:
                    await send_with_retry(
                        self.bot.send_photo,
                        admin_id,
                        driver.photo_file_id,
                        caption="🚘 <b>Yangi haydovchi arizasi</b>\n\n" + driver_caption(driver),
                        parse_mode=ParseMode.HTML,
                        protect_content=True,
                        reply_markup=keyboard,
                    )
                except TelegramAPIError as error:
                    logger.warning("Driver application %s to admin %s failed (%s)", driver_id, admin_id, type(error).__name__)
                else:
                    await self.db.record_application_recipient(driver_id, version, admin_id)
                    delivered.add(admin_id)
            if all(admin_id in delivered for admin_id in self.config.admin_ids):
                await self.db.mark_application_published(driver_id, version)
            return bool(delivered)

    async def notify_driver_review(self, driver_id: int) -> tuple[bool, bool]:
        async with self._review_lock:
            driver = await self.db.get_driver(driver_id)
            if driver is None or driver.review_status == "pending":
                return False, False

            notified = driver.is_review_notified
            archived = driver.is_archived or not driver.is_approved
            if not notified:
                text = (
                    "✅ Arizangiz tasdiqlandi. Haydovchi menyusi orqali balansingizni tekshirishingiz mumkin."
                    if driver.is_approved else
                    "❌ Arizangiz rad etildi. Haydovchi menyusidan qayta ariza yuborishingiz mumkin."
                )
                keyboard = ReplyKeyboardMarkup(
                    keyboard=[[
                        KeyboardButton(text="💰 Balansni ko‘rish"),
                        KeyboardButton(text="💳 Balansni to‘ldirish"),
                    ]],
                    resize_keyboard=True,
                    is_persistent=True,
                ) if driver.is_approved else None
                try:
                    await send_with_retry(self.bot.send_message, driver_id, text, reply_markup=keyboard)
                except TelegramAPIError as error:
                    logger.warning("Driver review notice %s failed (%s)", driver_id, type(error).__name__)
                else:
                    await self.db.mark_review_notified(driver_id, driver.application_version)
                    notified = True
            if not archived:
                try:
                    await send_private_channel(
                        self.bot,
                        self.config.drivers_channel_id,
                        self.bot.send_photo,
                        photo=driver.photo_file_id,
                        caption="✅ <b>Tasdiqlangan haydovchi</b>\n\n" + driver_caption(driver),
                        parse_mode=ParseMode.HTML,
                    )
                except (TelegramAPIError, PrivateChannelError) as error:
                    logger.warning("Haydovchi %s arxivi (DRIVERS_CHANNEL_ID) %s", driver_id, _archive_error(error))
                else:
                    await self.db.mark_driver_archived(driver_id, driver.application_version)
                    archived = True
            return notified, archived

    async def complete_order(self, order_id: int) -> bool:
        try:
            await self._finish_order(order_id)
            order = await self.db.get_order(order_id)
            return bool(
                order is not None
                and order.is_notified
                and order.is_passenger_notified
                and order.is_archived
            )
        finally:
            self._wakeup.set()

    async def _notify_winner(self, order_id: int) -> bool:
        async with self._winner_lock:
            order = await self.db.get_order(order_id)
            if order is None or order.status != "accepted" or order.driver_id is None:
                return False
            if order.is_notified:
                return True
            commission = f"{order.commission:,}".replace(",", " ")
            try:
                await send_with_retry(
                    self.bot.send_message,
                    order.driver_id,
                    f"✅ <b>Zakaz #{order.id} sizga biriktirildi</b>\n\n"
                    f"<b>Mijoz raqami</b> {escape(order.phone)}\n"
                    f"<b>Zakaz tavsifi</b> {escape(order.description)}\n"
                    f"<b>Yechilgan komissiya</b> {commission} so‘m",
                    parse_mode=ParseMode.HTML,
                    link_preview_options=_NO_PREVIEW,
                    protect_content=True,
                )
            except TelegramAPIError as error:
                logger.warning("Order %s winner notice failed (%s)", order.id, type(error).__name__)
                return False
            await self.db.mark_order_notified(order.id)
            return True

    async def _notify_passenger(self, order: Order) -> bool:
        async with self._passenger_lock:
            if order.is_passenger_notified:
                return True
            if order.status != "accepted" or order.driver_id is None:
                return False
            driver = await self.db.get_driver(order.driver_id)
            if driver is None:
                return False
            try:
                await send_with_retry(
                    self.bot.send_message,
                    order.passenger_id,
                    f"✅ <b>Zakazingizni haydovchi qabul qildi</b>\n\n"
                    f"<b>Haydovchi</b> {escape(driver.full_name)}\n"
                    f"<b>Haydovchi telefoni</b> {escape(driver.phone)}\n"
                    f"<b>Mashina</b> {escape(driver.car_model)}\n"
                    f"<b>Mashina raqami</b> {escape(driver.plate_number)}\n\n"
                    f"<b>Safar</b> {escape(order.description)}",
                    parse_mode=ParseMode.HTML,
                    protect_content=True,
                )
            except TelegramAPIError as error:
                logger.warning(
                    "Order %s passenger notification failed (%s)",
                    order.id,
                    type(error).__name__,
                )
                return False
            await self.db.mark_passenger_notified(order.id)
            return True

    async def _archive_order(self, order: Order) -> None:
        if order.is_archived or order.driver_id is None:
            return
        driver = await self.db.get_driver(order.driver_id)
        if driver is None:
            return
        try:
            await send_private_channel(
                self.bot,
                self.config.orders_channel_id,
                self.bot.send_message,
                text=(
                    f"🚕 <b>Olingan zakaz #{order.id}</b>\n\n"
                    f"<b>Zakaz ID</b> {order.id}\n"
                    f"<b>Zakaz tavsifi</b> {escape(order.description)}\n"
                    f"<b>Zakaz egasi</b> {escape(order.passenger_name or 'Yo‘lovchi')}\n"
                    f"<b>Mijoz raqami</b> {escape(order.phone)}\n\n"
                    f"<b>Yo‘lovchi Telegram ID</b> <code>{order.passenger_id}</code>\n\n"
                    f"<b>Haydovchi</b> {escape(driver.full_name)}\n"
                    f"<b>Haydovchi raqami</b> {escape(driver.phone)}\n"
                    f"<b>Mashina</b> {escape(driver.car_model)} ({escape(driver.plate_number)})\n"
                    f"<b>Telegram ID</b> <code>{driver.telegram_id}</code>"
                ),
                parse_mode=ParseMode.HTML,
                link_preview_options=_NO_PREVIEW,
            )
        except (TelegramAPIError, PrivateChannelError) as error:
            logger.warning("Zakaz %s arxivi (ORDERS_CHANNEL_ID) %s", order.id, _archive_error(error))
        else:
            await self.db.mark_order_archived(order.id)

    async def _close_offer(self, order: Order, offer: OrderOffer) -> None:
        text = f"✅ Zakaz #{order.id} sizga biriktirildi."
        if order.driver_id != offer.driver_id:
            text = f"🔒 Zakaz #{order.id} olib bo‘lindi."
        try:
            await send_with_retry(
                self.bot.edit_message_text,
                text=text,
                chat_id=offer.driver_id,
                message_id=offer.message_id,
                reply_markup=None,
            )
        except TelegramBadRequest as error:
            if "message is not modified" not in error.message.lower():
                try:
                    await send_with_retry(self.bot.delete_message, offer.driver_id, offer.message_id)
                except _PERMANENT_CHAT_ERRORS:
                    pass
                except TelegramAPIError as delete_error:
                    logger.warning("Offer %s cleanup failed (%s)", order.id, type(delete_error).__name__)
                    return
        except (TelegramForbiddenError, TelegramNotFound):
            pass
        except TelegramAPIError as error:
            logger.warning("Offer %s cleanup failed (%s)", order.id, type(error).__name__)
            return
        await self.db.delete_order_offer(order.id, offer.driver_id, offer.message_id)

    async def _finish_order(self, order_id: int) -> None:
        async with self._finish_lock:
            await self._notify_winner(order_id)
            order = await self.db.get_order(order_id)
            if order is None or order.status != "accepted":
                return
            await self._notify_passenger(order)
            await self._archive_order(order)
            for offer in await self.db.list_order_offers(order_id):
                await self._close_offer(order, offer)
                await asyncio.sleep(0.05)

    async def _recover(
        self,
        pending_ids: Callable[[], Awaitable[list[int]]],
        operation: Callable[[int], Awaitable[object]],
    ) -> None:
        try:
            ids = await pending_ids()
        except Exception as error:
            logger.error("Cannot load pending work for %s (%s)", operation.__name__, type(error).__name__)
            return
        for item_id in ids:
            try:
                await operation(item_id)
            except Exception as error:
                logger.error("Pending %s for %s failed (%s)", operation.__name__, item_id, type(error).__name__)

    async def run_recovery(self) -> None:
        while True:
            self._wakeup.clear()
            await asyncio.gather(
                self._recover(self.db.list_unpublished_order_ids, self.publish_order),
                self._recover(self.db.list_unfinished_order_ids, self._finish_order),
                self._recover(self.db.list_unpublished_application_ids, self.request_driver_review),
                self._recover(self.db.list_unfinished_review_ids, self.notify_driver_review),
            )
            try:
                await asyncio.wait_for(self._wakeup.wait(), timeout=30)
            except TimeoutError:
                pass
