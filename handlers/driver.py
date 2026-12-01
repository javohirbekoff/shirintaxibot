from __future__ import annotations

from typing import TYPE_CHECKING

from aiogram import F, Router
from aiogram.enums import ChatType
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery,
    CopyTextButton,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
    ReplyKeyboardRemove,
)

from config import Config
from validation import clean_text, parse_phone

if TYPE_CHECKING:
    from database import Database
    from services import TaxiServices


router = Router(name="driver")
router.message.filter(F.chat.type == ChatType.PRIVATE)
router.callback_query.filter(F.message.func(lambda message: isinstance(message, Message)))
router.callback_query.filter(F.message.chat.type == ChatType.PRIVATE)

BALANCE_BUTTON = "💰 Balansni ko‘rish"
TOP_UP_BUTTON = "💳 Balansni to‘ldirish"
DRIVER_MENU = ReplyKeyboardMarkup(
    keyboard=[[KeyboardButton(text=BALANCE_BUTTON), KeyboardButton(text=TOP_UP_BUTTON)]],
    resize_keyboard=True,
    is_persistent=True,
)

RETRY_REGISTRATION = ReplyKeyboardMarkup(
    keyboard=[[KeyboardButton(text="Qayta ariza yuborish")]],
    resize_keyboard=True,
    is_persistent=True,
)


class DriverRegistration(StatesGroup):
    full_name = State()
    phone = State()
    car_model = State()
    plate_number = State()
    photo = State()


@router.message(F.text.in_({"🚘 Haydovchi", "Qayta ariza yuborish"}))
async def driver_menu(message: Message, state: FSMContext, db: Database) -> None:
    if not await db.choose_role(message.from_user.id, "driver"):
        await message.answer("Bu akkauntda yo‘lovchi rolini tanlagansiz. Bitta akkaunt faqat bitta rolda ishlaydi.")
        return
    await state.clear()
    driver = await db.get_driver(message.from_user.id)
    if driver is not None and driver.is_approved:
        commission = await db.get_commission()
        balance = f"{driver.balance:,}".replace(",", " ")
        commission_text = f"{commission:,}".replace(",", " ")
        text = (
            "🚘 Haydovchi bo'limi\n"
            f"Balans: {balance} so'm\n"
            f"Telegram ID: {driver.telegram_id}\n"
            f"Har bir zakaz uchun komissiya {commission_text} so'm."
        )
        if driver.balance < commission:
            text += "\nZakazlar kelishi uchun balansni to'ldiring."
        await message.answer(text, reply_markup=DRIVER_MENU)
        return
    if driver is not None and driver.review_status == "pending":
        await message.answer("Arizangiz administrator ko'rib chiqishini kutmoqda.", reply_markup=ReplyKeyboardRemove())
        return
    if driver is not None and message.text != "Qayta ariza yuborish":
        await message.answer(
            "Arizangiz rad etilgan. Yangidan ariza yuborishingiz mumkin.",
            reply_markup=RETRY_REGISTRATION,
        )
        return

    await state.set_state(DriverRegistration.full_name)
    await message.answer(
        "Ism va familiyangizni yozing.\nBekor qilish uchun /cancel ni yuboring.",
        reply_markup=ReplyKeyboardRemove(),
    )


@router.message(F.text == BALANCE_BUTTON)
async def show_balance(message: Message, db: Database) -> None:
    driver = await db.get_driver(message.from_user.id)
    if driver is None or not driver.is_approved:
        await message.answer("Haydovchi profilingiz tasdiqlanmagan.")
        return
    balance = f"{driver.balance:,}".replace(",", " ")
    await message.answer(f"Balansingiz {balance} so‘m.", reply_markup=DRIVER_MENU)


@router.message(F.text == TOP_UP_BUTTON)
async def request_balance_top_up(message: Message, config: Config, db: Database) -> None:
    driver = await db.get_driver(message.from_user.id)
    if driver is None or not driver.is_approved:
        await message.answer("Haydovchi profilingiz tasdiqlanmagan.")
        return
    admin_username = await db.get_app_setting("admin_username", config.admin_username or "")
    if admin_username:
        contact = f"@{admin_username}"
        text = f"Balansni to‘ldirish uchun admin bilan bog‘laning: https://t.me/{admin_username} ({contact})"
    else:
        text = "Balansni to‘ldirish uchun bot administratoriga murojaat qiling. Admin username’i sozlanmagan."
    admin_ids = ", ".join(f"<code>{value}</code>" for value in config.admin_ids)
    text += f"\nBot adminining Telegram ID’si: {admin_ids}\nSizning Telegram ID’ingiz: <code>{driver.telegram_id}</code>"
    copy_rows = [[InlineKeyboardButton(text="Mening ID raqamimni nusxalash",
                                       copy_text=CopyTextButton(text=str(driver.telegram_id)))]]
    if admin_username:
        copy_rows.append([InlineKeyboardButton(text="Admin username’ini nusxalash",
                                               copy_text=CopyTextButton(text=f"@{admin_username}"))])
    await message.answer(text, parse_mode="HTML", reply_markup=InlineKeyboardMarkup(inline_keyboard=copy_rows))


@router.message(DriverRegistration.full_name)
async def enter_name(message: Message, state: FSMContext) -> None:
    name = clean_text(message.text, min_length=3, max_length=100)
    if name is None or len(name.split()) < 2:
        await message.answer("Ism va familiyangizni bitta xabarda yozing.")
        return

    await state.update_data(full_name=name)
    await state.set_state(DriverRegistration.phone)
    await message.answer("Telefon raqamingizni yozing. Masalan, +998 90 123 45 67.")


@router.message(DriverRegistration.phone)
async def enter_phone(message: Message, state: FSMContext) -> None:
    phone = parse_phone(message.text)
    if phone is None:
        await message.answer("Telefon raqamingizni +998 90 123 45 67 shaklida yozing.")
        return

    await state.update_data(phone=phone)
    await state.set_state(DriverRegistration.car_model)
    await message.answer("Mashina rusumini yozing. Masalan, Cobalt.")


@router.message(DriverRegistration.car_model)
async def enter_car_model(message: Message, state: FSMContext) -> None:
    car_model = clean_text(message.text, min_length=2, max_length=80)
    if car_model is None:
        await message.answer("Mashina rusumini 2–80 belgida matn ko'rinishida yozing.")
        return

    await state.update_data(car_model=car_model)
    await state.set_state(DriverRegistration.plate_number)
    await message.answer("Mashinaning davlat raqamini yozing. Masalan, 20 A 777 AA.")


@router.message(DriverRegistration.plate_number)
async def enter_plate(message: Message, state: FSMContext) -> None:
    plate_number = clean_text((message.text or "").upper(), min_length=3, max_length=20)
    if plate_number is None:
        await message.answer("Davlat raqamini matn ko'rinishida yozing. Masalan, 20 A 777 AA.")
        return

    await state.update_data(plate_number=plate_number)
    await state.set_state(DriverRegistration.photo)
    await message.answer("Mashinangizning rasmini foto ko'rinishida yuboring.")


@router.message(DriverRegistration.photo, F.photo)
async def submit_registration(
    message: Message,
    state: FSMContext,
    db: Database,
    services: TaxiServices,
) -> None:
    data = await state.get_data()
    driver = await db.submit_driver(
        telegram_id=message.from_user.id,
        full_name=data["full_name"],
        phone=data["phone"],
        car_model=data["car_model"],
        plate_number=data["plate_number"],
        photo_file_id=message.photo[-1].file_id,
    )
    await state.clear()
    if driver is None:
        await message.answer("Ariza avval yuborilgan. Holatini Haydovchi bo'limidan tekshiring.")
        return

    sent = await services.request_driver_review(driver.telegram_id)
    if sent:
        await message.answer("Arizangiz administratorga yuborildi. Javobni shu chatda olasiz.")
    else:
        await message.answer("Arizangiz saqlandi. Holatini Haydovchi bo'limidan tekshiring.")


@router.message(DriverRegistration.photo)
async def repeat_photo_prompt(message: Message) -> None:
    await message.answer("Mashinangizning rasmini foto sifatida yuboring.")


@router.callback_query(F.data.regexp(r"^driver:claim:[1-9][0-9]{0,18}$"))
async def take_order(callback: CallbackQuery, db: Database, services: TaxiServices) -> None:
    order_id = int(callback.data.rsplit(":", 1)[1])
    if order_id > 2**63 - 1:
        await callback.answer("Zakaz topilmadi.", show_alert=True)
        return

    driver_id = callback.from_user.id
    result = await db.claim_order(order_id, driver_id, offer_message_id=callback.message.message_id)
    if result.status == "accepted":
        try:
            await callback.answer("✅ Zakaz sizga biriktirildi.")
        finally:
            await services.complete_order(order_id)
        return
    if result.status == "already_taken":
        order = result.order
        if order is not None and order.driver_id == driver_id:
            try:
                await callback.answer("Bu zakaz sizga biriktirilgan.")
            finally:
                if not order.is_notified:
                    await services.complete_order(order_id)
            return
        await callback.answer("Bu zakazni boshqa haydovchi olgan.", show_alert=True)
        return
    if result.status == "insufficient_balance":
        commission = f"{result.commission:,}".replace(",", " ")
        await callback.answer(
            f"Zakaz komissiyasi {commission} so'm. Balansingizni to'ldiring.",
            show_alert=True,
        )
        return
    if result.status == "unapproved":
        await callback.answer("Avval haydovchi arizangiz tasdiqlanishi kerak.", show_alert=True)
        return
    if result.status == "not_offered":
        await callback.answer("Zakaz taklifi hali tayyor emas yoki eskirgan. Qayta urinib ko'ring.", show_alert=True)
        return

    await callback.answer("Zakaz topilmadi.", show_alert=True)
