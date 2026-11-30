import asyncio
import logging
import re

from aiogram import Bot, F, Router
from aiogram.enums import ChatType, ContentType, ParseMode
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import BaseFilter, Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from config import Config
from database import MAX_AMOUNT, Database
from services import TaxiServices, driver_caption, send_with_retry

logger = logging.getLogger(__name__)
router = Router(name="admin")
_broadcast_lock = asyncio.Lock()


class AdminOnly(BaseFilter):
    async def __call__(self, event: Message | CallbackQuery, config: Config) -> bool:
        return event.from_user is not None and event.from_user.id in config.admin_ids


router.message.filter(F.chat.type == ChatType.PRIVATE, AdminOnly())
router.callback_query.filter(F.message.chat.type == ChatType.PRIVATE, AdminOnly())


class AdminPanel(StatesGroup):
    driver_id = State()
    balance_amount = State()
    commission = State()
    broadcast = State()
<<<<<<< HEAD
    route_name = State()
=======
>>>>>>> 84f2aa7 (Update taxi bot menus and order flow)
    start_message = State()
    admin_username = State()


def _button(text: str, action: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, callback_data=f"admin:{action}")


_MENU = InlineKeyboardMarkup(inline_keyboard=[
    [_button("💳 Haydovchi balansini to‘ldirish", "balance"), _button("💵 Komissiya", "commission")],
    [_button("➖ Balansdan ayirish", "withdraw")],
<<<<<<< HEAD
    [_button("🗺 Yo‘nalishlar", "routes"), _button("📊 Statistika", "stats")],
=======
>>>>>>> 84f2aa7 (Update taxi bot menus and order flow)
    [_button("📊 Statistika", "stats")],
    [_button("📝 Start xabarini tahrirlash", "start_message"), _button("👤 Admin lichkasini tahrirlash", "admin_contact")],
    [_button("📢 Xabar yuborish", "broadcast:choose"), _button("📬 Xabarlar holati", "message_status")],
])
_BACK = InlineKeyboardMarkup(inline_keyboard=[[_button("⬅️ Admin panel", "menu")]])


def _money(amount: int) -> str:
    return f"{amount:,}".replace(",", " ") + " so‘m"


def _read_amount(value: str | None, *, minimum: int) -> int | None:
    value = (value or "").strip()
    if not re.fullmatch(r"[0-9]{1,10}|[0-9]{1,3}(?: [0-9]{3}){1,3}", value):
        return None
    amount = int(value.replace(" ", ""))
    return amount if minimum <= amount <= MAX_AMOUNT else None


@router.message(Command("admin"))
async def admin_menu(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer("Admin panel", reply_markup=_MENU)


@router.callback_query(F.data == "admin:menu")
async def return_to_menu(callback: CallbackQuery, state: FSMContext, bot: Bot) -> None:
    await state.clear()
    await callback.answer()
    await bot.send_message(callback.from_user.id, "Admin panel", reply_markup=_MENU)


@router.callback_query(F.data == "admin:stats")
async def show_stats(callback: CallbackQuery, state: FSMContext, db: Database, bot: Bot) -> None:
    await state.clear()
    await callback.answer()
    stats = await db.get_stats()
    await bot.send_message(
        callback.from_user.id,
        "<b>📊 Statistika</b>\n\n"
        f"Yo‘lovchilar {stats.passengers} ta\n"
        f"Tasdiqlangan haydovchilar {stats.approved_drivers} ta\n"
        f"Jami zakazlar {stats.total_orders} ta\n"
        f"Olingan zakazlar {stats.accepted_orders} ta\n"
        f"Kutilayotgan zakazlar {stats.pending_orders} ta\n"
        f"Bot foydasi {_money(stats.profit)}",
        parse_mode=ParseMode.HTML,
        reply_markup=_BACK,
    )


@router.callback_query(F.data == "admin:broadcast:choose")
async def choose_broadcast(callback: CallbackQuery, state: FSMContext, bot: Bot) -> None:
    await state.clear()
    await callback.answer()
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [_button("🚘 Haydovchilarga", "broadcast:drivers")],
        [_button("🚖 Yo‘lovchilarga", "broadcast:passengers")],
        [_button("⬅️ Admin panel", "menu")],
    ])
    await bot.send_message(callback.from_user.id, "Xabar yuboriladigan guruhni tanlang.", reply_markup=keyboard)


@router.callback_query(F.data == "admin:withdraw")
async def request_driver_withdrawal(callback: CallbackQuery, state: FSMContext, bot: Bot) -> None:
    await state.clear()
    await state.update_data(withdrawal=True)
    await state.set_state(AdminPanel.driver_id)
    await callback.answer()
    await bot.send_message(callback.from_user.id, "Balansidan ayiriladigan haydovchining Telegram ID sini kiriting.", reply_markup=_BACK)


<<<<<<< HEAD
@router.callback_query(F.data == "admin:routes")
async def manage_routes(callback: CallbackQuery, db: Database, bot: Bot) -> None:
    await callback.answer()
    await _send_routes(callback.from_user.id, db, bot)


async def _send_routes(user_id: int, db: Database, bot: Bot) -> None:
    routes = await db.list_routes()
    rows = [
        [_button(f"❌ {name[:45]}", f"route:remove:{route_id}")]
        for route_id, name in routes
    ]
    rows.append([_button("➕ Yo‘nalish qo‘shish", "route:add")])
    rows.append([_button("⬅️ Admin panel", "menu")])
    text = "Saqlangan yo‘nalishlar:" if routes else "Hozircha yo‘nalishlar kiritilmagan."
    await bot.send_message(user_id, text, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))


@router.callback_query(F.data == "admin:route:add")
async def request_route(callback: CallbackQuery, state: FSMContext, bot: Bot) -> None:
    await state.clear()
    await state.set_state(AdminPanel.route_name)
    await callback.answer()
    await bot.send_message(callback.from_user.id, "Yangi yo‘nalish nomini yuboring. Bekor qilish uchun /cancel.", reply_markup=_BACK)


@router.message(AdminPanel.route_name, ~Command("start", "cancel"))
async def add_route(message: Message, state: FSMContext, db: Database) -> None:
    name = (message.text or "").strip()
    if not 3 <= len(name) <= 120:
        await message.answer("Yo‘nalish nomini 3–120 belgida yozing.", reply_markup=_BACK)
        return
    if not await db.add_route(name):
        await message.answer("Bu yo‘nalish ro‘yxatda bor. Boshqa nom kiriting.", reply_markup=_BACK)
        return
    await state.clear()
    await message.answer("Yo‘nalish saqlandi.", reply_markup=_MENU)


@router.callback_query(F.data.regexp(r"^admin:route:remove:[1-9][0-9]{0,8}$"))
async def remove_route(callback: CallbackQuery, db: Database, bot: Bot) -> None:
    route_id = int(callback.data.rsplit(":", 1)[1])
    removed = await db.remove_route(route_id)
    await callback.answer("Yo‘nalish o‘chirildi." if removed else "Yo‘nalish topilmadi.")
    await _send_routes(callback.from_user.id, db, bot)


=======
>>>>>>> 84f2aa7 (Update taxi bot menus and order flow)
@router.callback_query(F.data == "admin:start_message")
async def request_start_message(callback: CallbackQuery, state: FSMContext, db: Database, bot: Bot) -> None:
    await state.clear()
    await state.set_state(AdminPanel.start_message)
    await callback.answer()
    current = await db.get_app_setting("start_message", "Xush kelibsiz! Rolingizni tanlang.")
    await bot.send_message(callback.from_user.id, f"Hozirgi xabar:\n{current}\n\nYangi start xabarini yuboring.", reply_markup=_BACK)


@router.message(AdminPanel.start_message, ~Command("start", "cancel"))
async def save_start_message(message: Message, state: FSMContext, db: Database) -> None:
    value = (message.text or "").strip()
    if not 1 <= len(value) <= 1000:
        await message.answer("Start xabarini 1–1000 belgida matn qilib yuboring.", reply_markup=_BACK)
        return
    await db.set_app_setting("start_message", value)
    await state.clear()
    await message.answer("Start xabari saqlandi.", reply_markup=_MENU)


@router.callback_query(F.data == "admin:admin_contact")
async def request_admin_username(callback: CallbackQuery, state: FSMContext, config: Config, db: Database, bot: Bot) -> None:
    await state.clear()
    await state.set_state(AdminPanel.admin_username)
    await callback.answer()
    current = await db.get_app_setting("admin_username", config.admin_username or "")
    shown = f"@{current}" if current else "kiritilmagan"
    await bot.send_message(callback.from_user.id, f"Hozirgi admin username’i: {shown}.\nYangi username yuboring. O‘chirish uchun 0 yozing.", reply_markup=_BACK)


@router.message(AdminPanel.admin_username, ~Command("start", "cancel"))
async def save_admin_username(message: Message, state: FSMContext, db: Database) -> None:
    username = (message.text or "").strip().lstrip("@")
    if username == "0":
        username = ""
    elif not re.fullmatch(r"[A-Za-z0-9_]{5,32}", username):
        await message.answer("Telegram username’ni kiriting yoki o‘chirish uchun 0 yuboring.", reply_markup=_BACK)
        return
    await db.set_app_setting("admin_username", username)
    await state.clear()
    await message.answer("Admin username’i saqlandi.", reply_markup=_MENU)


@router.callback_query(F.data == "admin:message_status")
async def show_message_status(callback: CallbackQuery, db: Database, bot: Bot) -> None:
    await callback.answer()
    item = await db.get_latest_broadcast()
    if item is None:
        text = "Hozircha xabar yuborilmagan."
    else:
        audience = "haydovchilar" if item["audience"] == "drivers" else "yo‘lovchilar"
        statuses = {"running": "Yuborilmoqda", "completed": "Tugallandi", "interrupted": "Uzilgan"}
        text = (
            f"Oxirgi xabar ID {item['id']}\n"
            f"Holati: {statuses[item['status']]}\n"
            f"Qabul qiluvchilar: {audience}\n"
            f"Yetkazildi: {item['delivered']} / {item['total']}\n"
            f"Yetkazilmadi: {item['failed']}"
        )
    await bot.send_message(callback.from_user.id, text, reply_markup=_BACK)


@router.callback_query(F.data.regexp(r"^admin:review:(approve|reject):[0-9]{1,16}:[0-9]{1,18}$"))
async def review_driver(callback: CallbackQuery, db: Database, services: TaxiServices, bot: Bot) -> None:
    _, _, action, driver_id, version = callback.data.split(":")
    approved = action == "approve"
    driver = await db.review_driver(int(driver_id), int(version), approved)
    if driver is None:
        await callback.answer("Bu ariza avval ko‘rib chiqilgan yoki yangilangan.", show_alert=True)
        return
    if approved:
        services.wake_delivery()

    decision = "Ariza tasdiqlandi." if approved else "Ariza rad etildi."
    try:
        await callback.answer(decision)
    except TelegramAPIError:
        logger.warning("Could not answer review callback for driver %s", driver.telegram_id)

    if isinstance(callback.message, Message):
        try:
            await callback.message.edit_reply_markup(reply_markup=None)
        except TelegramAPIError:
            logger.warning("Could not remove review buttons for driver %s", driver.telegram_id)

    notified, archived = await services.notify_driver_review(driver.telegram_id)
    pending = []
    if not notified:
        pending.append("Haydovchiga xabar yuborish qayta uriniladi.")
    if approved and not archived:
        pending.append("Haydovchilar kanaliga ma’lumot yuborish qayta uriniladi.")
    if pending:
        await send_with_retry(bot.send_message, callback.from_user.id, "\n".join([decision, *pending]))


@router.callback_query(F.data == "admin:balance")
async def request_driver_id(callback: CallbackQuery, state: FSMContext, bot: Bot) -> None:
    await state.clear()
    await state.set_state(AdminPanel.driver_id)
    await callback.answer()
    await bot.send_message(callback.from_user.id, "Haydovchining Telegram ID sini kiriting.", reply_markup=_BACK)


@router.message(AdminPanel.driver_id, ~Command("start", "cancel"))
async def show_driver(message: Message, state: FSMContext, db: Database) -> None:
    value = (message.text or "").strip()
    if not re.fullmatch(r"[1-9][0-9]{0,15}", value):
        await message.answer("Telegram ID sini raqamlar bilan kiriting.", reply_markup=_BACK)
        return

    driver = await db.get_driver(int(value))
    if driver is None or not driver.is_approved:
        await message.answer("Bu ID bo‘yicha tasdiqlangan haydovchi topilmadi.", reply_markup=_BACK)
        return

    data = await state.get_data()
    withdrawal = data.get("withdrawal", False)
    await state.update_data(balance_driver_id=driver.telegram_id)
    await state.set_state(AdminPanel.balance_amount)
    instruction = "Balansdan ayiriladigan summani so‘mda kiriting." if withdrawal else "Balansga qo‘shiladigan summani so‘mda kiriting."
    await message.answer(
        f"{driver_caption(driver)}\n\n"
        f"Balansda {_money(driver.balance)} bor.\n"
        f"{instruction}",
        parse_mode=ParseMode.HTML,
        reply_markup=_BACK,
    )


@router.message(AdminPanel.balance_amount, ~Command("start", "cancel"))
async def add_driver_balance(
    message: Message, state: FSMContext, db: Database, bot: Bot, services: TaxiServices
) -> None:
    amount = _read_amount(message.text, minimum=1)
    if amount is None:
        await message.answer(f"1 dan {_money(MAX_AMOUNT)}gacha butun son kiriting.", reply_markup=_BACK)
        return

    driver_id = (await state.get_data()).get("balance_driver_id")
    withdrawal = (await state.get_data()).get("withdrawal", False)
    if driver_id is None:
        await admin_menu(message, state)
        return

    try:
        balance = await db.subtract_balance(driver_id, amount) if withdrawal else await db.add_balance(driver_id, amount)
    except OverflowError:
        await message.answer("Balans chegarasidan oshmaydigan summani kiriting.", reply_markup=_BACK)
        return
    await state.clear()
    if balance is None:
        result = "Haydovchi balansi bu summaga yetmaydi." if withdrawal else "Balansni to‘ldirib bo‘lmadi."
        await message.answer(result, reply_markup=_MENU)
        return
    services.wake_delivery()

    action = "Balansdan" if withdrawal else "Balansga"
    verb = "ayirildi" if withdrawal else "qo‘shildi"
    notice = f"{action} {_money(amount)} {verb}. Yangi balans {_money(balance)}."
    try:
        await send_with_retry(bot.send_message, driver_id, f"💰 {notice}")
    except TelegramAPIError:
        logger.warning("Could not notify driver %s of the balance top-up", driver_id)
        notice += "\nHaydovchiga xabar yuborilmadi."

    await message.answer(notice, reply_markup=_MENU)


@router.callback_query(F.data == "admin:commission")
async def request_commission(callback: CallbackQuery, state: FSMContext, db: Database, bot: Bot) -> None:
    await state.clear()
    await state.set_state(AdminPanel.commission)
    await callback.answer()
    current = await db.get_commission()
    await bot.send_message(
        callback.from_user.id,
        f"Joriy komissiya {_money(current)}.\nYangi komissiyani so‘mda kiriting.",
        reply_markup=_BACK,
    )


@router.message(AdminPanel.commission, ~Command("start", "cancel"))
async def change_commission(
    message: Message, state: FSMContext, db: Database, services: TaxiServices
) -> None:
    amount = _read_amount(message.text, minimum=0)
    if amount is None:
        await message.answer(f"0 dan {_money(MAX_AMOUNT)}gacha butun son kiriting.", reply_markup=_BACK)
        return

    await db.set_commission(amount)
    services.wake_delivery()
    await state.clear()
    await message.answer(f"Yangi komissiya {_money(amount)}.", reply_markup=_MENU)


@router.callback_query(F.data.in_({"admin:broadcast:drivers", "admin:broadcast:passengers"}))
async def request_broadcast(callback: CallbackQuery, state: FSMContext, bot: Bot) -> None:
    audience = "drivers" if callback.data == "admin:broadcast:drivers" else "passengers"
    await state.clear()
    await state.set_data({"broadcast_audience": audience})
    await state.set_state(AdminPanel.broadcast)
    await callback.answer()
    recipients = "Haydovchilarga" if audience == "drivers" else "Yo‘lovchilarga"
    await bot.send_message(
        callback.from_user.id,
        f"{recipients} yuboriladigan matn, rasm, video yoki ovozli xabarni yuboring.",
        reply_markup=_BACK,
    )


@router.message(
    AdminPanel.broadcast,
    F.content_type.in_({ContentType.PHOTO, ContentType.VIDEO, ContentType.VOICE}),
)
@router.message(AdminPanel.broadcast, F.content_type == ContentType.TEXT, ~Command("start", "cancel"))
async def broadcast(message: Message, state: FSMContext, db: Database, bot: Bot) -> None:
    audience = (await state.get_data()).get("broadcast_audience")
    await state.clear()
    if audience not in {"drivers", "passengers"}:
        await message.answer("Reklama bo‘limini qayta oching.", reply_markup=_MENU)
        return

    if _broadcast_lock.locked():
        await message.answer("Xabar navbatga qo‘yildi.")

    delivered = 0
    failed = 0
    broadcast_id: int | None = None
    async with _broadcast_lock:
        recipient_ids = (
            await db.list_approved_driver_ids() if audience == "drivers" else await db.list_passenger_ids()
        )
        broadcast_id = await db.start_broadcast(audience, len(recipient_ids))
        if recipient_ids:
            await message.answer("Xabar yuborilmoqda.")
        completed = False
        try:
            for user_id in recipient_ids:
                try:
                    await send_with_retry(
                        bot.copy_message,
                        chat_id=user_id,
                        from_chat_id=message.chat.id,
                        message_id=message.message_id,
                        parse_mode=None,
                        reply_markup=message.reply_markup,
                    )
                    delivered += 1
                except TelegramAPIError:
                    failed += 1
                    logger.info("Could not copy broadcast to user %s", user_id)
                await db.update_broadcast_progress(broadcast_id, delivered, failed)
                await asyncio.sleep(0.05)
            completed = True
        finally:
            await db.finish_broadcast(broadcast_id, "completed" if completed else "interrupted")

    await message.answer(
        f"📢 Xabar {delivered} ta foydalanuvchiga yetib bordi.\n"
        f"Yetkazilmagan xabarlar {failed} ta.",
        reply_markup=_MENU,
    )


@router.message(AdminPanel.broadcast, ~Command("start", "cancel"))
async def unsupported_broadcast(message: Message) -> None:
    await message.answer("Matn, rasm, video yoki ovozli xabar yuboring.", reply_markup=_BACK)
