from __future__ import annotations

import logging
from html import escape
from typing import TYPE_CHECKING
from uuid import uuid4

from aiogram import F, Router
from aiogram.enums import ChatType, ParseMode
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
    ReplyKeyboardRemove,
)

from validation import clean_text, parse_phone
from handlers.driver import DRIVER_MENU

if TYPE_CHECKING:
    from database import Database
    from services import TaxiServices


router = Router(name="passenger")
logger = logging.getLogger(__name__)
router.message.filter(F.chat.type == ChatType.PRIVATE)
router.callback_query.filter(F.message.func(lambda message: isinstance(message, Message)))
router.callback_query.filter(F.message.chat.type == ChatType.PRIVATE)

ROLE_CHOICE = ReplyKeyboardMarkup(
    keyboard=[[KeyboardButton(text="🚖 Yo‘lovchi"), KeyboardButton(text="🚘 Haydovchi")]],
    resize_keyboard=True,
    is_persistent=True,
)
CALL_TAXI = "🚖 Taksi chaqirish"
PASSENGER_MENU = ReplyKeyboardMarkup(
    keyboard=[[KeyboardButton(text=CALL_TAXI)]],
    resize_keyboard=True,
    is_persistent=True,
)
DRIVER_ENTRY = ReplyKeyboardMarkup(
    keyboard=[[KeyboardButton(text="🚘 Haydovchi")]],
    resize_keyboard=True,
    is_persistent=True,
)
ORDER_CONFIRMATION = InlineKeyboardMarkup(inline_keyboard=[
    [
        InlineKeyboardButton(text="✅ Tasdiqlash", callback_data="user:confirm"),
        InlineKeyboardButton(text="❌ Bekor qilish", callback_data="user:cancel"),
    ],
])


ORDER_DESCRIPTION_PROMPT = (
    "Sizga yaqin bo'lgan haydovchilar aloqaga chiqishi uchun turgan joyingizni va boradigan joyingizni aniq yozing.\n"
    "Masalan Shirindan Hokimiyat yonidan Bekobodga 2 kishi bor hozirga"
)


class OrderForm(StatesGroup):
    phone = State()
    description = State()
    confirmation = State()


@router.message(CommandStart())
async def start(message: Message, state: FSMContext, db: Database) -> None:
    await state.clear()
    role = await db.get_user_role(message.from_user.id)
    default = "Xush kelibsiz!" if role else "Xush kelibsiz! Rolingizni tanlang."
    welcome = await db.get_app_setting("start_message", default)
    markup = PASSENGER_MENU if role == "passenger" else ROLE_CHOICE
    if role == "driver":
        markup = await driver_keyboard(db, message.from_user.id)
    await message.answer(welcome, reply_markup=markup)


async def driver_keyboard(db: Database, user_id: int) -> ReplyKeyboardMarkup:
    driver = await db.get_driver(user_id)
    return DRIVER_MENU if driver and driver.is_approved else DRIVER_ENTRY


@router.message(Command("cancel"))
async def cancel(message: Message, state: FSMContext, db: Database) -> None:
    current_state = await state.get_state()
    await state.clear()
    role = await db.get_user_role(message.from_user.id)
    text = "Joriy amal bekor qilindi." if current_state else "Bo‘limni tanlang."
    markup = PASSENGER_MENU if role == "passenger" else ROLE_CHOICE
    if role == "driver":
        markup = await driver_keyboard(db, message.from_user.id)
    await message.answer(text, reply_markup=markup)


@router.message(F.text == "🚖 Yo‘lovchi")
async def passenger_menu(message: Message, state: FSMContext, db: Database) -> None:
    if not await db.choose_role(message.from_user.id, "passenger"):
        await message.answer("Bu akkauntda haydovchi rolini tanlagansiz. Bitta akkaunt faqat bitta rolda ishlaydi.")
        return
    await state.clear()
    await db.register_user(message.from_user.id)
    await message.answer("Yo‘lovchi bo‘limi", reply_markup=PASSENGER_MENU)


@router.message(F.text.in_({CALL_TAXI, "📍 Zakaz berish"}))
async def start_order(message: Message, state: FSMContext, db: Database) -> None:
    role = await db.get_user_role(message.from_user.id)
    if role == "driver":
        await message.answer("Siz haydovchi sifatida ro‘yxatdan o‘tgansiz.", reply_markup=await driver_keyboard(db, message.from_user.id))
        return
    if role != "passenger":
        await message.answer("Avval yo‘lovchi rolini tanlang.", reply_markup=ROLE_CHOICE)
        return
    await state.clear()
    await state.set_state(OrderForm.phone)
    await message.answer(
        "Telefon raqamingizni yozing. Masalan, +998 90 123 45 67.\n"
        "Bekor qilish uchun /cancel ni yuboring.",
        reply_markup=ReplyKeyboardRemove(),
    )


@router.message(OrderForm.phone)
async def enter_phone(message: Message, state: FSMContext, db: Database) -> None:
    phone = parse_phone(message.text)
    if phone is None:
        await message.answer("Telefon raqamingizni +998 90 123 45 67 shaklida yozing.")
        return

    await state.update_data(phone=phone)
    await state.set_state(OrderForm.description)
    prompt = await db.get_app_setting("order_description_prompt", ORDER_DESCRIPTION_PROMPT)
    await message.answer(prompt, parse_mode=None)


@router.message(OrderForm.description)
async def enter_description(message: Message, state: FSMContext, db: Database) -> None:
    description = clean_text(message.text or "", min_length=3, max_length=500)
    if description is None:
        await message.answer("Zakaz tavsifini 3–500 belgida matn ko'rinishida yozing.")
        return

    data = await state.get_data()
    reminder = await db.get_app_setting("order_confirmation_reminder", "")
    reminder_line = f"\n\n<b>Eslatma:</b> {escape(reminder)}" if reminder else ""
    preview = await message.answer(
        "<b>Zakazni tasdiqlaysizmi?</b>\n"
        f"Telefon raqami: {escape(data['phone'])}\n"
        f"Tavsif: {escape(description)}{reminder_line}",
        parse_mode=ParseMode.HTML,
        reply_markup=ORDER_CONFIRMATION,
    )
    await state.update_data(
        description=description,
        preview_message_id=preview.message_id,
        confirmation_key=uuid4().hex,
    )
    await state.set_state(OrderForm.confirmation)


@router.message(OrderForm.confirmation)
async def wait_for_confirmation(message: Message) -> None:
    await message.answer("Zakazni yuborish yoki bekor qilish uchun tasdiqlash tugmalaridan foydalaning.")


@router.callback_query(F.data == "user:confirm")
async def confirm_order(
    callback: CallbackQuery,
    state: FSMContext,
    db: Database,
    services: TaxiServices,
) -> None:
    data = await state.get_data()
    if (
        await state.get_state() != OrderForm.confirmation.state
        or data.get("preview_message_id") != callback.message.message_id
    ):
        await callback.answer("Bu tasdiqlash tugmasining muddati o'tgan.")
        return

    order_id = await db.create_order(
        passenger_id=callback.from_user.id,
        passenger_name=callback.from_user.full_name,
        phone=data["phone"],
        description=data["description"],
        confirmation_key=data["confirmation_key"],
    )
    await state.clear()
    try:
        await callback.answer("Zakaz saqlandi.")
    except TelegramAPIError:
        logger.info("Could not acknowledge confirmation for order %s", order_id)
    try:
        delivered = await services.publish_order(order_id)
        if delivered:
            status = (
                f"✅ Zakaz #{order_id} saqlandi va {delivered} ta haydovchiga yuborildi. "
                "Haydovchi qabul qilishini kuting."
            )
        else:
            eligible_drivers = await db.list_eligible_driver_ids()
            if eligible_drivers:
                reason = "Haydovchilarga yetkazishda muammo bo‘ldi; bot avtomatik qayta urinadi."
            else:
                reason = (
                    "Hozircha komissiyani to‘lashga balansi yetadigan tasdiqlangan haydovchi yo‘q. "
                    "Bot haydovchilar tayyor bo‘lganda zakazni avtomatik yuboradi."
                )
            status = f"✅ Zakaz #{order_id} saqlandi. {reason}"
    except Exception:
        logger.exception("Order %s saved but immediate delivery failed", order_id)
        status = f"✅ Zakaz #{order_id} saqlandi, lekin yuborishda xato bo‘ldi. Bot qayta urinadi."

    try:
        await callback.message.edit_reply_markup(reply_markup=None)
    except TelegramAPIError as error:
        logger.info("Could not remove confirmation buttons for order %s (%s)", order_id, type(error).__name__)
    try:
        await callback.message.edit_text(status)
    except TelegramAPIError as error:
        logger.warning("Could not update confirmation preview for order %s (%s)", order_id, type(error).__name__)
        await callback.message.answer(status, reply_markup=PASSENGER_MENU)
    else:
        await callback.message.answer("Bosh menyu", reply_markup=PASSENGER_MENU)


@router.callback_query(F.data == "user:cancel")
async def cancel_order(callback: CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    if (
        await state.get_state() != OrderForm.confirmation.state
        or data.get("preview_message_id") != callback.message.message_id
    ):
        await callback.answer("Bu tugmaning muddati o'tgan.")
        return

    await state.clear()
    await callback.answer("Zakaz bekor qilindi.")
    try:
        await callback.message.edit_text("Zakaz bekor qilindi.")
    finally:
        await callback.message.answer("Bosh menyu", reply_markup=PASSENGER_MENU)
