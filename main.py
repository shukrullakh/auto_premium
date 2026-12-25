# main.py
import os
import asyncio
from typing import Optional
from datetime import datetime
from aiogram import Bot, Dispatcher, F
from aiogram.enums import ParseMode
from aiogram.filters import Command
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton, ReactionTypeEmoji, ChatMemberUpdated
from aiogram.client.default import DefaultBotProperties
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.context import FSMContext
from dotenv import load_dotenv

import database
import card_reader
from card_reader import mask_card_number
from playwright_module import run_full_flow, get_queue, clear_queue

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN")
ADMIN_ID = int(os.getenv("ADMIN_ID", "0"))
TARGET_CHANNEL = os.getenv("TARGET_CHANNEL")
POST_ID = os.getenv("POST_ID", "1")

bot = Bot(token=BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
dp = Dispatcher()

CARDS_PER_PAGE = 6


# ─────────────────────────────────────────
# FSM HOLATLAR
# ─────────────────────────────────────────
class LoginState(StatesGroup):
    waiting_for_phone = State()
    waiting_for_code = State()
    waiting_for_password = State()
    waiting_for_payment_sms = State()
    active_session = State()


class AdminState(StatesGroup):
    waiting_for_cards = State()
    waiting_for_sync_input = State()
    waiting_for_chat_id = State()


# ─────────────────────────────────────────
# VIZUAL PROGRESS BAR VA YORDAMCHILAR
# ─────────────────────────────────────────
def render_bar(current: int, total: int, length: int = 10) -> str:
    """
    Silliq vizual progress bar: ▰▰▰▰▱▱▱▱▱▱ 40%
    """
    if total <= 0:
        return "▱" * length + " 0%"
    pct = min(1.0, max(0.0, current / total))
    filled = int(round(pct * length))
    empty = length - filled
    bar = "▰" * filled + "▱" * empty
    return f"<code>{bar}</code> {int(pct * 100)}%"


# ─────────────────────────────────────────
# JONLI JARAYON DASHBOARDI (ANIMATSIYALI LIVE TRACKER)
# ─────────────────────────────────────────
class LiveFlowDashboard:
    """
    Telegram chatida jarayonni bosqichma-bosqich, chiroyli bitta
    jonli xabar ichida yangilab boruvchi vizual boshqaruvchi.
    """
    def __init__(self, bot: Bot, user_id: int, phone: str, state: Optional[FSMContext] = None):
        self.bot = bot
        self.user_id = user_id
        self.phone = phone
        self.state = state
        self.message_id = None
        self.step_idx = 0
        self.step_names = [
            "Telegram Web ulanishi",
            "SMS kod tasdiqlash",
            "2FA xavfsizlik paroli",
            "Premium to'lov jarayoni",
            "Muvaffaqiyatli faollashtirish"
        ]
        # Holatlar: 🔄 (jarayonda), ✅ (yakunlandi), ⏳ (kutilmoqda), ❌ (xato)
        self.statuses = ["🔄", "⏳", "⏳", "⏳", "⏳"]
        self.progress_pct = 15
        self.status_detail = "Telegram Web serveriga ulanilmoqda..."
        self._lock = asyncio.Lock()

    def _build_text(self) -> str:
        lines = [
            "💎 <b>Telegram Premium Faollashtirish</b>\n",
            f"📱 Hisob: <code>{self.phone}</code>",
            f"📊 Jarayon: {render_bar(self.progress_pct, 100)}\n",
        ]

        for i, (name, icon) in enumerate(zip(self.step_names, self.statuses), 1):
            lines.append(f"{icon} {i}. {name}")

        lines.append(f"\n💬 {self.status_detail}")
        return "\n".join(lines)

    async def start(self):
        text = self._build_text()
        msg = await self.bot.send_message(chat_id=self.user_id, text=text)
        self.message_id = msg.message_id

    async def update(self, step_idx: int, status_detail: str, pct: int, current_icon: str = "🔄"):
        async with self._lock:
            self.step_idx = step_idx
            self.progress_pct = pct
            self.status_detail = status_detail

            # Avvalgi qadamlarni ✅ qilish
            for i in range(len(self.statuses)):
                if i < step_idx:
                    self.statuses[i] = "✅"
                elif i == step_idx:
                    self.statuses[i] = current_icon
                else:
                    self.statuses[i] = "⏳"

            if self.message_id:
                try:
                    await self.bot.edit_message_text(
                        chat_id=self.user_id,
                        message_id=self.message_id,
                        text=self._build_text()
                    )
                except Exception:
                    pass

    async def notify_from_playwright(self, raw_text: str):
        """
        Playwright dan kelgan bildirishnomalarni chiroyli bosqichga moslashtirish.
        """
        low = raw_text.lower()
        if "sms kod yuborildi" in low:
            await self.update(
                step_idx=1,
                status_detail="📩 <b>SMS kod yuborildi!</b>\nIltimos, Telegram yoki SMS orqali kelgan kodni pastga yozing:",
                pct=35,
                current_icon="🔄"
            )
        elif "2fa" in low:
            await self.update(
                step_idx=2,
                status_detail="🔐 <b>2FA Parol talab qilinmoqda!</b>\nIkki bosqichli parolingizni yozing (yo'q bo'lsa — <code>skip</code>):",
                pct=55,
                current_icon="🔄"
            )
        elif "login muvaffaqiyatli" in low or "premiumbot" in low:
            await self.update(
                step_idx=3,
                status_detail="💳 <b>PremiumBot ochildi!</b> To'lov kartasi tekshirilmoqda...",
                pct=70,
                current_icon="🔄"
            )
        elif "karta sinlanmoqda" in low:
            await self.update(
                step_idx=3,
                status_detail=f"💳 {raw_text}\n<i>To'lov amalga oshirilmoqda, kuting...</i>",
                pct=80,
                current_icon="🔄"
            )
        elif "otp" in low:
            await self.update(
                step_idx=3,
                status_detail="📲 <b>Bank OTP kodi talab qilinmoqda!</b>\nBankdan kelgan to'lov tasdiqlash kodini chatga yozing:",
                pct=90,
                current_icon="🔄"
            )
        elif "muvaffaqiyatli aktivlashdi" in low or "🎉" in low or "tabriklaymiz" in low:
            await self.update(
                step_idx=4,
                status_detail="🎉 <b>TABRIKLAYMIZ!</b>\nTelegram Premium hisobingizga muvaffaqiyatli faollashtirildi! ⭐️",
                pct=100,
                current_icon="💎"
            )
            if self.state:
                try:
                    await self.state.clear()
                except Exception:
                    pass
        elif "xatolik" in low or "ishlamadi" in low or "bekor qilindi" in low or "vaqt tugadi" in low:
            await self.update(
                step_idx=self.step_idx,
                status_detail=f"⚠️ {raw_text}",
                pct=self.progress_pct,
                current_icon="⚠️"
            )
            if self.state:
                try:
                    await self.state.clear()
                except Exception:
                    pass
        else:
            await self.update(
                step_idx=self.step_idx,
                status_detail=raw_text,
                pct=self.progress_pct,
                current_icon="🔄"
            )


# ─────────────────────────────────────────
# KEYBOARDS
# ─────────────────────────────────────────
def get_main_keyboard(is_admin: bool = False) -> InlineKeyboardMarkup:
    buttons = [
        [InlineKeyboardButton(text="💎 Telegram Premium olish", callback_data="login")],
        [InlineKeyboardButton(text="💳 Kartalar zaxirasi", callback_data="get_cards")],
    ]
    if is_admin:
        buttons.append([InlineKeyboardButton(text="⚙️ Admin Boshqaruv Paneli", callback_data="admin_panel")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def get_admin_keyboard() -> InlineKeyboardMarkup:
    buttons = [
        [
            InlineKeyboardButton(text="➕ Karta qo'shish", callback_data="admin_add_card"),
            InlineKeyboardButton(text="🗑 Kartani o'chirish", callback_data="cards_list:delete:0"),
        ],
        [
            InlineKeyboardButton(text="⚙️ Kartani boshqarish", callback_data="cards_list:manage:0"),
            InlineKeyboardButton(text="📋 Barcha kartalar", callback_data="cards_list:view:0"),
        ],
        [
            InlineKeyboardButton(text="🔄 Guruh / Kanaldan sinxronlash", callback_data="admin_sync_menu"),
        ],
        [
            InlineKeyboardButton(text="🔄 Yangilash", callback_data="admin_panel"),
            InlineKeyboardButton(text="⬅️ Asosiy menyu", callback_data="back_to_main"),
        ],
    ]
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def get_sync_menu_keyboard() -> InlineKeyboardMarkup:
    buttons = [
        [
            InlineKeyboardButton(text="⚡️ Guruhdagi barcha postlarni avto-o'qish", callback_data="sync_auto_scan"),
        ],
        [
            InlineKeyboardButton(text="📡 Ulangan chatlar (Ko'rish / O'chirish)", callback_data="chats_manage_list:0"),
        ],
        [
            InlineKeyboardButton(text="➕ Yangi chat ulash (ID orqali)", callback_data="add_chat_prompt"),
            InlineKeyboardButton(text="⬅️ Admin Panel", callback_data="admin_panel"),
        ],
    ]
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def build_chats_inline_keyboard(page: int = 0) -> tuple[InlineKeyboardMarkup, int]:
    chats = database.get_connected_chats()
    total = len(chats)

    if total == 0:
        return InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="➕ Yangi chat ulash (ID orqali)", callback_data="add_chat_prompt")],
            [InlineKeyboardButton(text="⬅️ Orqaga", callback_data="admin_sync_menu")]
        ]), 0

    CHATS_PER_PAGE = 5
    total_pages = max(1, (total + CHATS_PER_PAGE - 1) // CHATS_PER_PAGE)
    page = max(0, min(page, total_pages - 1))

    page_chats = chats[page * CHATS_PER_PAGE : (page + 1) * CHATS_PER_PAGE]

    buttons = []
    for c in page_chats:
        icon = "📢" if c.get("chat_type") == "channel" else "👥"
        title = c.get("title") or "Noma'lum"
        if len(title) > 20:
            title = title[:18] + ".."
        btn_text = f"{icon} {title}  •  {c['chat_id']}"
        buttons.append([InlineKeyboardButton(text=btn_text, callback_data=f"chat_detail:{c['chat_id']}:{page}")])

    # Pagination
    nav_row = []
    if page > 0:
        nav_row.append(InlineKeyboardButton(text="⬅️ Oldingi", callback_data=f"chats_manage_list:{page-1}"))
    nav_row.append(InlineKeyboardButton(text=f"📄 {page+1}/{total_pages}", callback_data="ignore_click"))
    if page < total_pages - 1:
        nav_row.append(InlineKeyboardButton(text="Keyingi ➡️", callback_data=f"chats_manage_list:{page+1}"))
    if len(nav_row) > 1 or total_pages > 1:
        buttons.append(nav_row)

    buttons.append([
        InlineKeyboardButton(text="➕ Yangi chat ulash", callback_data="add_chat_prompt"),
        InlineKeyboardButton(text="⬅️ Orqaga", callback_data="admin_sync_menu")
    ])
    return InlineKeyboardMarkup(inline_keyboard=buttons), total


def get_single_chat_manage_keyboard(chat_id: int, from_page: int = 0) -> InlineKeyboardMarkup:
    buttons = [
        [
            InlineKeyboardButton(text="⚡️ Kartalarni avto-o'qish", callback_data=f"chat_scan_single:{chat_id}:{from_page}"),
        ],
        [
            InlineKeyboardButton(text="🗑 Ulanishni o'chirish", callback_data=f"chat_del_confirm:{chat_id}:{from_page}"),
        ],
        [
            InlineKeyboardButton(text="⬅️ Chatlar ro'yxatiga qaytish", callback_data=f"chats_manage_list:{from_page}"),
        ]
    ]
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def build_cards_inline_keyboard(mode: str = "manage", page: int = 0) -> tuple[InlineKeyboardMarkup, int]:
    all_cards = database.list_cards(limit=100)
    total_cards = len(all_cards)

    if total_cards == 0:
        return InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="⬅️ Admin Panelga qaytish", callback_data="admin_panel")]
        ]), 0

    total_pages = max(1, (total_cards + CARDS_PER_PAGE - 1) // CARDS_PER_PAGE)
    page = max(0, min(page, total_pages - 1))

    start_idx = page * CARDS_PER_PAGE
    page_cards = all_cards[start_idx : start_idx + CARDS_PER_PAGE]

    buttons = []
    for c in page_cards:
        status_icon = "🟢" if c["is_open_for_premium"] and c["is_active"] else ("⏳" if c["is_active"] else "🔴")
        masked = mask_card_number(c["card_number"])
        progress = f"[{c['current_cycle_uses']}/{c['max_uses_per_cycle']}]"

        if mode == "delete":
            btn_text = f"🗑 {masked}  •  {status_icon}"
            cb_data = f"del_confirm:{c['id']}:{page}"
        elif mode == "manage":
            btn_text = f"{status_icon} {masked}  •  {progress}"
            cb_data = f"card_view:{c['id']}:{page}"
        else:
            btn_text = f"{status_icon} {masked}  •  {progress}"
            cb_data = f"card_view:{c['id']}:{page}"

        buttons.append([InlineKeyboardButton(text=btn_text, callback_data=cb_data)])

    # Pagination
    nav_row = []
    if page > 0:
        nav_row.append(InlineKeyboardButton(text="⬅️ Oldingi", callback_data=f"cards_list:{mode}:{page-1}"))

    nav_row.append(InlineKeyboardButton(text=f"📄 {page+1}/{total_pages}", callback_data="ignore_click"))

    if page < total_pages - 1:
        nav_row.append(InlineKeyboardButton(text="Keyingi ➡️", callback_data=f"cards_list:{mode}:{page+1}"))

    if len(nav_row) > 1 or total_pages > 1:
        buttons.append(nav_row)

    buttons.append([InlineKeyboardButton(text="⬅️ Admin Panelga qaytish", callback_data="admin_panel")])
    return InlineKeyboardMarkup(inline_keyboard=buttons), total_cards


def get_single_card_manage_keyboard(card: dict, from_page: int = 0) -> InlineKeyboardMarkup:
    card_id = card["id"]
    is_open = card.get("is_open_for_premium", 1)
    is_active = card.get("is_active", 1)

    buttons = []
    if not is_open:
        buttons.append([InlineKeyboardButton(text="🟢 Premium uchun ochish (Limitni bekor qilish)", callback_data=f"act:open:{card_id}:{from_page}")])
    else:
        buttons.append([
            InlineKeyboardButton(text="⏳ 3 kun limit", callback_data=f"act:close3:{card_id}:{from_page}"),
            InlineKeyboardButton(text="⏳ 4 kun limit", callback_data=f"act:close4:{card_id}:{from_page}"),
        ])

    toggle_text = "🔴 Bloklash" if is_active else "✅ Faollashtirish"
    buttons.append([
        InlineKeyboardButton(text=toggle_text, callback_data=f"act:toggle:{card_id}:{from_page}"),
        InlineKeyboardButton(text="🗑 O'chirish", callback_data=f"del_confirm:{card_id}:{from_page}"),
    ])
    buttons.append([InlineKeyboardButton(text="⬅️ Kartalar ro'yxatiga qaytish", callback_data=f"cards_list:manage:{from_page}")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def format_card_info(card: dict) -> str:
    status_icon = "🟢 Ochiq" if card["is_open_for_premium"] and card["is_active"] else ("⏳ Limitda" if card["is_active"] else "🔴 Bloklangan")
    masked = mask_card_number(card["card_number"])
    cd_info = card.get("cooldown_until") or "Yo'q"
    stage_info = f"{card.get('cooldown_stage', 0)}-bosqich ({card.get('cooldown_days', 3)} kun)" if card.get("cooldown_until") else "Yo'q"
    max_uses = card.get("max_uses_per_cycle", 3)

    text = (
        f"💳 <b>Karta:</b> <code>{masked}</code>\n\n"
        f"📅 Muddati: <code>{card['expiry']}</code>\n"
        f"🔒 CVV: <code>{card['cvv']}</code>\n"
        f"📌 Holati: {status_icon}\n"
        f"⏳ Limit tugashi: {cd_info}\n"
        f"📊 Cooldown: {stage_info}\n"
        f"🔄 Joriy tsikl: <b>{card.get('current_cycle_uses', 0)}/{max_uses}</b> ta premium\n"
        f"🎉 Olingan: <b>{card.get('used_count', 0)} ta</b>\n"
        f"⚠️ Xatolar: <b>{card.get('failed_count', 0)} ta</b>"
    )
    if card.get("last_error"):
        text += f"\n\n📝 <b>Oxirgi xatolik:</b> <i>{card['last_error']}</i>"
    return text


# ─────────────────────────────────────────
# START KOMANDASI
# ─────────────────────────────────────────
@dp.message(Command("start"))
async def start_handler(message: Message, state: FSMContext):
    user_id = message.from_user.id
    queue = get_queue(user_id)
    await queue.put("__CANCEL__")
    await state.clear()
    name = message.from_user.first_name or "Foydalanuvchi"
    is_admin = (user_id == ADMIN_ID)

    greeting = "Hurmatli Admin" if is_admin else f"Salom, <b>{name}</b>"
    text = (
        f"💎 <b>Telegram Premium Bot</b>\n\n"
        f"{greeting}! 👋\n\n"
        f"⚡️ Rasmiy Telegram Premium obunasini tezkor va xavfsiz faollashtirish xizmati.\n\n"
        f"<i>Quyidagi menyudan kerakli bo'limni tanlang:</i>"
    )
    await message.answer(text, reply_markup=get_main_keyboard(is_admin))


@dp.callback_query(F.data == "back_to_main")
async def back_to_main_handler(callback: CallbackQuery, state: FSMContext):
    user_id = callback.from_user.id
    queue = get_queue(user_id)
    await queue.put("__CANCEL__")
    await state.clear()
    is_admin = (callback.from_user.id == ADMIN_ID)
    name = callback.from_user.first_name or "Foydalanuvchi"
    greeting = "Hurmatli Admin" if is_admin else f"Salom, <b>{name}</b>"
    text = (
        f"💎 <b>Telegram Premium Bot</b>\n\n"
        f"{greeting}! 👋\n\n"
        f"⚡️ Rasmiy Telegram Premium obunasini tezkor va xavfsiz faollashtirish xizmati.\n\n"
        f"<i>Quyidagi menyudan kerakli bo'limni tanlang:</i>"
    )
    await callback.message.edit_text(text, reply_markup=get_main_keyboard(is_admin))
    await callback.answer()


@dp.callback_query(F.data == "ignore_click")
async def ignore_click_handler(callback: CallbackQuery):
    await callback.answer()


# ─────────────────────────────────────────
# 1. LOGIN JARAYONI
# ─────────────────────────────────────────
@dp.callback_query(F.data == "login")
async def login_start_handler(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    await state.set_state(LoginState.waiting_for_phone)
    text = (
        "📲 <b>Telefon raqamingizni yuboring:</b>\n\n"
        "Masalan: <code>+998901234567</code>\n\n"
        "<i>Bekor qilish: /cancel</i>"
    )
    await callback.message.answer(text)


@dp.message(LoginState.waiting_for_phone)
async def process_phone_handler(message: Message, state: FSMContext):
    user_id = message.from_user.id
    raw_text = message.text.strip() if message.text else ""

    if raw_text.lower() == "/cancel":
        await state.clear()
        await message.answer("Bekor qilindi.", reply_markup=get_main_keyboard(user_id == ADMIN_ID))
        return

    # Telefon raqamini tozalash
    phone = raw_text.replace(" ", "")
    if not (phone.startswith("+") and phone[1:].isdigit() or phone.isdigit()):
        await message.answer(
            "❌ <b>Noto'g'ri telefon raqami formati!</b>\n\n"
            "Iltimos, xalqaro formatda yuboring:\n"
            "Masalan: <code>+998901234567</code>\n\n"
            "<i>Bekor qilish: /cancel</i>"
        )
        return

    if not phone.startswith("+"):
        phone = "+" + phone

    await state.update_data(phone=phone)
    card_reader.reset_session_cache()
    clear_queue(user_id)

    # Jonli dashboard yaratish
    dashboard = LiveFlowDashboard(bot=bot, user_id=user_id, phone=phone, state=state)
    await dashboard.start()
    await state.update_data(dashboard=dashboard)

    # Playwright oqimini fonda ishga tushirish
    asyncio.create_task(run_full_flow(
        user_id=user_id,
        phone=phone,
        notify_func=dashboard.notify_from_playwright,
        bot=bot
    ))
    await state.set_state(LoginState.active_session)


@dp.message(LoginState.active_session)
@dp.message(LoginState.waiting_for_code)
@dp.message(LoginState.waiting_for_password)
@dp.message(LoginState.waiting_for_payment_sms)
async def process_active_session_input_handler(message: Message, state: FSMContext):
    user_id = message.from_user.id
    text = message.text.strip() if message.text else ""

    if text.lower() == "/cancel":
        queue = get_queue(user_id)
        await queue.put("__CANCEL__")
        await state.clear()
        await message.answer("❌ Jarayon bekor qilindi.", reply_markup=get_main_keyboard(user_id == ADMIN_ID))
        return

    queue = get_queue(user_id)
    await queue.put(text)


# ─────────────────────────────────────────
# GET CARDS
# ─────────────────────────────────────────
@dp.callback_query(F.data == "get_cards")
async def get_cards_handler(callback: CallbackQuery):
    stats = database.get_card_stats()
    open_count = stats.get("open_for_premium", 0)
    cooldown_count = stats.get("in_cooldown", 0)
    total = stats.get("total", 0)

    text = (
        f"💳 <b>Kartalar zaxirasi</b>\n\n"
        f"🟢 Premium uchun ochiq: <b>{open_count} ta</b>\n"
        f"⏳ Limitda (cooldown): <b>{cooldown_count} ta</b>\n"
        f"🃏 Jami kartalar: <b>{total} ta</b>\n\n"
        f"📊 {render_bar(open_count, total)}\n\n"
        f"⚡️ <i>Tizim kartalarni avtomatik tarzda eng maqbul tartibda tanlaydi va limitlarni nazorat qiladi.</i>"
    )
    if callback.from_user.id == ADMIN_ID:
        text += "\n\n<i>Boshqarish uchun 'Admin Panel'ga o'ting.</i>"

    await callback.message.answer(text)
    await callback.answer()


# ─────────────────────────────────────────
# ADMIN PANEL
# ─────────────────────────────────────────
@dp.callback_query(F.data == "admin_panel")
async def admin_panel_handler(callback: CallbackQuery, state: FSMContext):
    if callback.from_user.id != ADMIN_ID:
        await callback.answer("⛔️ Faqat admin uchun!", show_alert=True)
        return

    await state.clear()
    stats = database.get_card_stats()
    total = stats['total']
    open_cnt = stats['open_for_premium']

    text = (
        f"⚙️ <b>Admin boshqaruv paneli</b>\n\n"
        f"🃏 Jami kartalar: <b>{total} ta</b>\n"
        f"✅ Faol kartalar: <b>{stats['active']} ta</b>\n"
        f"🟢 Premium uchun ochiq: <b>{open_cnt} ta</b>\n"
        f"⏳ Limitdagi kartalar: <b>{stats['in_cooldown']} ta</b> (3 kun: {stats['cooldown_stage_1']}, 4 kun: {stats['cooldown_stage_2']})\n"
        f"🔴 Bloklangan: <b>{stats['disabled']} ta</b>\n"
        f"🎉 Jami olingan premiumlar: <b>{stats['total_used']} ta</b>\n\n"
        f"📊 {render_bar(open_cnt, total)}\n\n"
        f"💡 <i>Har bir karta 3 ta premiumdan so'ng avtomatik cooldown ga tushadi.</i>"
    )
    await callback.message.edit_text(text, reply_markup=get_admin_keyboard())
    await callback.answer()


# ─────────────────────────────────────────
# 1) KARTA QO'SHISH
# ─────────────────────────────────────────
@dp.callback_query(F.data == "admin_add_card")
async def admin_add_card_handler(callback: CallbackQuery, state: FSMContext):
    if callback.from_user.id != ADMIN_ID:
        await callback.answer("⛔️ Ruxsat yo'q!", show_alert=True)
        return

    await state.set_state(AdminState.waiting_for_cards)
    text = (
        "📥 <b>Kartalarni yuklash (3 ta premiumdan so'ng cooldown):</b>\n\n"
        "Har bir qatorda quyidagi formatda yuboring:\n"
        "<code>8600123412341234 | 12/28 | 123</code>\n"
        "<i>(Yoki 3 qatorda yuborishingiz mumkin)</i>\n\n"
        "💡 <i>Barcha yangi kartalar avtomatik premium uchun ochiq bo'ladi.</i>\n\n"
        "<i>Bekor qilish: /cancel</i>"
    )
    await callback.message.answer(text)
    await callback.answer()


@dp.message(AdminState.waiting_for_cards)
async def process_cards_input(message: Message, state: FSMContext):
    if message.from_user.id != ADMIN_ID:
        return

    text = message.text or ""
    parsed = card_reader.parse_cards(text)

    if not parsed:
        await message.answer(
            "❌ Matndan to'g'ri karta ma'lumotlari topilmadi.\n"
            "Format: <code>8600123412341234 | 12/28 | 123</code>\n\n"
            "Qaytadan urinib ko'ring yoki /cancel bosing."
        )
        return

    res = database.add_cards_bulk(parsed)
    await state.clear()

    if res["added"] == 0:
        await message.answer(
            f"⚠️ <b>Barcha kartalar dublikat!</b>\n\n"
            f"Yuborilgan <b>{res['skipped']} ta</b> karta allaqachon bazada mavjud.\n"
            f"Dublikat kartalar qayta qo'shilmadi.",
            reply_markup=get_admin_keyboard()
        )
        return

    added_masked = [mask_card_number(c["number"]) for c in res.get("added_cards", [])]
    cards_str = ", ".join(added_masked)
    dup_str = f"\n⚠️ Dublikatlar (qo'shilmadi): <b>{res['skipped']} ta</b>" if res['skipped'] > 0 else ""
    await message.answer(
        f"✅ <b>Kartalar saqlandi!</b>\n\n"
        f"📥 Yangi qo'shildi: <b>{res['added']} ta</b> (Barchasi ochiq){dup_str}\n"
        f"💳 Kartalar: <code>{cards_str}</code>\n"
        f"🃏 Jami tekshirildi: <b>{res['total']} ta</b>",
        reply_markup=get_admin_keyboard()
    )


# ─────────────────────────────────────────
# 2) KARTALAR RO'YXATI (INLINE TUGMALAR)
# ─────────────────────────────────────────
@dp.callback_query(F.data.startswith("cards_list:"))
async def cards_list_inline_handler(callback: CallbackQuery, state: FSMContext):
    if callback.from_user.id != ADMIN_ID:
        await callback.answer("⛔️ Ruxsat yo'q!", show_alert=True)
        return

    await state.clear()
    parts = callback.data.split(":")
    mode = parts[1]
    page = int(parts[2]) if len(parts) > 2 else 0

    kb, total = build_cards_inline_keyboard(mode=mode, page=page)

    if total == 0:
        await callback.message.edit_text("ℹ️ Hozircha bazada kartalar mavjud emas.", reply_markup=kb)
        await callback.answer()
        return

    if mode == "delete":
        title = "🗑 <b>Kartani o'chirish</b>\n\n<i>O'chirmoqchi bo'lgan kartangizni bosing:</i>"
    elif mode == "manage":
        title = "⚙️ <b>Kartani boshqarish</b>\n\n<i>Boshqarmoqchi bo'lgan kartangizni bosing:</i>"
    else:
        title = "📋 <b>Barcha kartalar</b>\n\n<i>Ma'lumotlarini ko'rish uchun kartani bosing:</i>"

    await callback.message.edit_text(title, reply_markup=kb)
    await callback.answer()


# ─────────────────────────────────────────
# 3) KARTANI KO'RISH VA BOSHQARISH
# ─────────────────────────────────────────
@dp.callback_query(F.data.startswith("card_view:"))
async def card_view_handler(callback: CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        await callback.answer("⛔️ Ruxsat yo'q!", show_alert=True)
        return

    parts = callback.data.split(":")
    card_id = int(parts[1])
    from_page = int(parts[2]) if len(parts) > 2 else 0

    card = database.get_card_by_id(card_id)
    if not card:
        await callback.answer("❌ Karta topilmadi!", show_alert=True)
        return

    text = format_card_info(card)
    kb = get_single_card_manage_keyboard(card, from_page=from_page)
    await callback.message.edit_text(text, reply_markup=kb)
    await callback.answer()


# ─────────────────────────────────────────
# 4) KARTA AMALLARI (Ochish, Limit, Bloklash)
# ─────────────────────────────────────────
@dp.callback_query(F.data.startswith("act:"))
async def single_card_action_handler(callback: CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        await callback.answer("⛔️ Ruxsat yo'q!", show_alert=True)
        return

    parts = callback.data.split(":")
    action = parts[1]
    card_id = int(parts[2])
    from_page = int(parts[3]) if len(parts) > 3 else 0

    card = database.get_card_by_id(card_id)
    if not card:
        await callback.answer("❌ Karta topilmadi!", show_alert=True)
        return

    if action == "open":
        database.set_card_premium_status(card_id, is_open=True)
        await callback.answer("✅ Karta premium uchun ochildi!", show_alert=True)

    elif action == "close3":
        database.set_card_premium_status(card_id, is_open=False, cooldown_days=3)
        await callback.answer("🔒 Karta 3 kunlik limitga qo'yildi!", show_alert=True)

    elif action == "close4":
        database.set_card_premium_status(card_id, is_open=False, cooldown_days=4)
        await callback.answer("🔒 Karta 4 kunlik limitga qo'yildi!", show_alert=True)

    elif action == "toggle":
        new_active = 0 if card["is_active"] else 1
        database.set_card_active(card_id, bool(new_active))
        msg = "✅ Karta faollashtirildi!" if new_active else "🔴 Karta bloklandi!"
        await callback.answer(msg, show_alert=True)

    updated_card = database.get_card_by_id(card_id)
    if updated_card:
        text = format_card_info(updated_card)
        kb = get_single_card_manage_keyboard(updated_card, from_page=from_page)
        await callback.message.edit_text(text, reply_markup=kb)


# ─────────────────────────────────────────
# 5) KARTANI O'CHIRISHNI TASDIQLASH (Inline)
# ─────────────────────────────────────────
@dp.callback_query(F.data.startswith("del_confirm:"))
async def delete_confirm_handler(callback: CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        await callback.answer("⛔️ Ruxsat yo'q!", show_alert=True)
        return

    parts = callback.data.split(":")
    card_id = int(parts[1])
    from_page = int(parts[2]) if len(parts) > 2 else 0

    card = database.get_card_by_id(card_id)
    if not card:
        await callback.answer("❌ Karta topilmadi!", show_alert=True)
        return

    masked = mask_card_number(card["card_number"])
    text = (
        f"⚠️ <b>Kartani o'chirishni tasdiqlang</b>\n\n"
        f"💳 Karta: <code>{masked}</code>\n"
        f"📅 Muddati: <code>{card['expiry']}</code>\n\n"
        f"<i>Haqiqatan ham ushbu kartani bazadan o'chirmoqchimisiz?</i>"
    )
    confirm_kb = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="🗑 Ha, o'chirilsin", callback_data=f"del_execute:{card_id}:{from_page}"),
            InlineKeyboardButton(text="⬅️ Bekor qilish", callback_data=f"cards_list:delete:{from_page}"),
        ]
    ])
    await callback.message.edit_text(text, reply_markup=confirm_kb)
    await callback.answer()


@dp.callback_query(F.data.startswith("del_execute:"))
async def delete_execute_handler(callback: CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        await callback.answer("⛔️ Ruxsat yo'q!", show_alert=True)
        return

    parts = callback.data.split(":")
    card_id = int(parts[1])
    from_page = int(parts[2]) if len(parts) > 2 else 0

    card = database.get_card_by_id(card_id)
    masked = mask_card_number(card["card_number"]) if card else f"ID {card_id}"

    database.delete_card(card_id)
    await callback.answer(f"🗑 {masked} o'chirildi!", show_alert=True)

    kb, total = build_cards_inline_keyboard(mode="delete", page=from_page)
    await callback.message.edit_text("🗑 <b>Karta o'chirildi. Navbatdagi kartani tanlang:</b>", reply_markup=kb)


# ─────────────────────────────────────────
# 6) GURUH VA KANAL BILAN SINXRONLASH
# ─────────────────────────────────────────
@dp.callback_query(F.data == "admin_sync_menu")
async def admin_sync_menu_handler(callback: CallbackQuery, state: FSMContext):
    if callback.from_user.id != ADMIN_ID:
        await callback.answer("⛔️ Ruxsat yo'q!", show_alert=True)
        return

    await state.clear()
    latest_chat = database.get_latest_connected_chat()

    if latest_chat:
        chat_title = latest_chat["title"]
        chat_id_val = latest_chat["chat_id"]
        last_msg = latest_chat.get("last_message_id", 0)
        status_line = (
            f"📡 Ulangan guruh: <b>{chat_title}</b> (<code>{chat_id_val}</code>)\n"
            f"📨 Oxirgi xabar: <code>#{last_msg}</code>\n"
            f"⚡️ Monitoring: 🟢 Faol\n"
        )
    elif TARGET_CHANNEL:
        status_line = (
            f"📡 Ulangan kanal: <code>{TARGET_CHANNEL}</code>\n"
            f"⚡️ Monitoring: 🟢 Tayyor\n"
        )
    else:
        status_line = (
            "⚠️ <i>Hozircha birorta guruh yoki kanal ulanmagan.</i>\n"
            "Botni guruhga admin qilib qo'shing yoki <code>/sync</code> deb yozing!\n"
        )

    text = (
        f"🔄 <b>Guruh / Kanal bilan sinxronlash</b>\n\n"
        f"{status_line}\n"
        f"• <b>Real-vaqtda:</b> Guruhdagi barcha mavzularga yangi karta tashlansa, bot uni avtomatik bazaga qo'shadi.\n"
        f"• <b>Avto-o'qish:</b> Guruhdagi barcha xabarlarni o'qib, kartalarni avto-qo'shadi.\n\n"
        f"<i>Kerakli amalni tanlang:</i>"
    )
    await callback.message.edit_text(text, reply_markup=get_sync_menu_keyboard())
    await callback.answer()


@dp.callback_query(F.data == "sync_auto_scan")
async def sync_auto_scan_handler(callback: CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        await callback.answer("⛔️ Ruxsat yo'q!", show_alert=True)
        return

    latest_chat = database.get_latest_connected_chat()
    target_id = None
    target_name = "Guruh"

    if latest_chat:
        target_id = latest_chat["chat_id"]
        target_name = latest_chat["title"]
    elif TARGET_CHANNEL:
        target_id = TARGET_CHANNEL
        target_name = f"Kanal ({TARGET_CHANNEL})"

    if not target_id:
        await callback.answer("⚠️ Hali birorta guruh ulanmagan! Botni guruhga admin qilib qo'shing.", show_alert=True)
        return

    await callback.answer("⏳ Barcha xabarlar o'qilmoqda...", show_alert=False)
    progress_msg = await callback.message.answer(
        f"🔍 <b>Xabarlar o'qilmoqda...</b>\n\n"
        f"👥 Manba: <b>{target_name}</b>\n"
        f"⏳ Barcha mavzular va postlar tekshirilmoqda...\n"
        f"<i>Iltimos, kuting...</i>"
    )

    res = await card_reader.scan_chat_messages(bot, target_id, admin_id=ADMIN_ID, scan_depth=150)

    if res.get("status") == "success":
        dup_str = f"\n⚠️ Dublikat: <b>{res['skipped']} ta</b>" if res['skipped'] > 0 else ""
        summary_text = (
            f"✅ <b>Sinxronlash yakunlandi!</b>\n\n"
            f"👥 Guruh: <b>{target_name}</b>\n"
            f"📥 Yangi qo'shildi: <b>{res['added']} ta</b> (Barchasi ochiq){dup_str}\n"
            f"🃏 Jami topildi: <b>{res['total']} ta</b>\n"
            f"📨 Tekshirildi: <b>{res['scanned']} ta xabar</b>"
        )
    elif res.get("status") == "protected":
        summary_text = (
            f"🛡 <b>Guruh himoyasi faol</b>\n\n"
            f"👥 Guruh: <b>{target_name}</b>\n\n"
            f"ℹ️ Telegram serveri guruh sozlamalaridagi himoya tufayli eski xabarlarni forward qilishni chekladi.\n\n"
            f"⚡️ <i>Ammo bot admin bo'lgani sababli, YANGI tashlanadigan barcha kartalar avtomatik qo'shiladi!</i>"
        )
    else:
        summary_text = (
            f"ℹ️ <b>Tekshiruv yakunlandi</b>\n\n"
            f"👥 Guruh: <b>{target_name}</b>\n"
            f"📨 Tekshirildi: <b>{res['scanned']} ta xabar</b>\n\n"
            f"Yangi karta topilmadi. Yangi tashlanadigan kartalar avtomatik yozib olinadi."
        )

    try:
        await progress_msg.delete()
    except Exception:
        pass

    await callback.message.answer(summary_text, reply_markup=get_admin_keyboard())


# ─────────────────────────────────────────
# 6.1) ULANGAN CHATLARNI BOSHQARISH VA O'CHIRISH
# ─────────────────────────────────────────
@dp.callback_query(F.data.startswith("chats_manage_list:"))
async def chats_manage_list_handler(callback: CallbackQuery, state: FSMContext):
    if callback.from_user.id != ADMIN_ID:
        await callback.answer("⛔️ Ruxsat yo'q!", show_alert=True)
        return

    await state.clear()
    page = int(callback.data.split(":")[1])
    kb, total = build_chats_inline_keyboard(page=page)

    if total == 0:
        text = (
            "📡 <b>Ulangan guruh va kanallar</b>\n\n"
            "ℹ️ <i>Hozircha birorta guruh yoki kanal ulanmagan.</i>\n\n"
            "Yangi kanal yoki guruh ulash uchun pastdagi tugmani bosing:"
        )
    else:
        text = (
            f"📡 <b>Ulangan guruh va kanallar</b> (Jami: {total} ta)\n\n"
            "<i>Batafsil ma'lumot olish yoki o'chirish uchun kerakli chatni bosing:</i>"
        )

    await callback.message.edit_text(text, reply_markup=kb)
    await callback.answer()


@dp.callback_query(F.data == "sync_chat_list")
async def sync_chat_list_redirect(callback: CallbackQuery, state: FSMContext):
    await chats_manage_list_handler(callback, state)


@dp.callback_query(F.data.startswith("chat_detail:"))
async def chat_detail_handler(callback: CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        await callback.answer("⛔️ Ruxsat yo'q!", show_alert=True)
        return

    parts = callback.data.split(":")
    chat_id = int(parts[1])
    from_page = int(parts[2]) if len(parts) > 2 else 0

    chat = database.get_connected_chat_by_id(chat_id)
    if not chat:
        await callback.answer("❌ Chat topilmadi!", show_alert=True)
        return

    icon = "📢" if chat.get("chat_type") == "channel" else "👥"
    text = (
        f"{icon} <b>Chat ma'lumotlari:</b>\n\n"
        f"👥 Nomi: <b>{chat['title']}</b>\n"
        f"🆔 Chat ID: <code>{chat['chat_id']}</code>\n"
        f"📌 Turi: <code>{chat['chat_type']}</code>\n"
        f"📨 Oxirgi xabar: <code>#{chat.get('last_message_id', 0)}</code>\n"
        f"🕒 Ulangan vaqti: <code>{chat.get('created_at', '')}</code>\n"
        f"🔄 Oxirgi faollik: <code>{chat.get('updated_at', '')}</code>\n\n"
        f"⚡️ <i>Bot ushbu chatdagi barcha mavzularni avtomatik kuzatib boradi.</i>"
    )
    kb = get_single_chat_manage_keyboard(chat_id, from_page=from_page)
    await callback.message.edit_text(text, reply_markup=kb)
    await callback.answer()


@dp.callback_query(F.data.startswith("chat_scan_single:"))
async def chat_scan_single_handler(callback: CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        await callback.answer("⛔️ Ruxsat yo'q!", show_alert=True)
        return

    parts = callback.data.split(":")
    chat_id = int(parts[1])
    from_page = int(parts[2]) if len(parts) > 2 else 0

    chat = database.get_connected_chat_by_id(chat_id)
    target_name = chat["title"] if chat else f"Chat {chat_id}"

    await callback.answer("⏳ Xabarlar o'qilmoqda...", show_alert=False)
    progress_msg = await callback.message.answer(
        f"⏳ <b>{target_name}</b> xabarlari o'qilmoqda...\n<i>Iltimos, kuting...</i>"
    )

    res = await card_reader.scan_chat_messages(bot, chat_id, admin_id=ADMIN_ID, scan_depth=150)

    if res.get("status") == "success":
        dup_str = f"\n⚠️ Dublikat: <b>{res['skipped']} ta</b>" if res['skipped'] > 0 else ""
        summary_text = (
            f"✅ <b>Sinxronlash yakunlandi!</b>\n\n"
            f"👥 Chat: <b>{target_name}</b>\n"
            f"📥 Yangi qo'shildi: <b>{res['added']} ta</b> (Barchasi ochiq){dup_str}\n"
            f"🃏 Jami topildi: <b>{res['total']} ta</b>\n"
            f"📨 Tekshirildi: <b>{res['scanned']} ta xabar</b>"
        )
    elif res.get("status") == "protected":
        summary_text = (
            f"🛡 <b>Chat himoyasi faol</b>\n\n"
            f"👥 Chat: <b>{target_name}</b>\n\n"
            f"ℹ️ Telegram serveri ushbu chatdan eski xabarlarni forward qilishni chekladi.\n"
            f"⚡️ <i>Ammo bot admin bo'lgani uchun, yangi tashlanadigan barcha kartalar real-vaqtda avto qo'shiladi!</i>"
        )
    else:
        summary_text = (
            f"ℹ️ <b>{target_name}</b>: {res.get('message', 'Yangi kartalar topilmadi.')}"
        )

    try:
        await progress_msg.delete()
    except Exception:
        pass

    kb = get_single_chat_manage_keyboard(chat_id, from_page=from_page)
    await callback.message.answer(summary_text, reply_markup=kb)


@dp.callback_query(F.data.startswith("chat_del_confirm:"))
async def chat_del_confirm_handler(callback: CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        await callback.answer("⛔️ Ruxsat yo'q!", show_alert=True)
        return

    parts = callback.data.split(":")
    chat_id = int(parts[1])
    from_page = int(parts[2]) if len(parts) > 2 else 0

    chat = database.get_connected_chat_by_id(chat_id)
    if not chat:
        await callback.answer("❌ Chat topilmadi!", show_alert=True)
        return

    text = (
        f"⚠️ <b>Chat ulanishini o'chirish</b>\n\n"
        f"👥 Nomi: <b>{chat['title']}</b>\n"
        f"🆔 Chat ID: <code>{chat['chat_id']}</code>\n\n"
        f"<i>O'chirilgach, bot ushbu chatdan yangi kartalarni qabul qilishni to'xtatadi.</i>"
    )
    confirm_kb = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="🗑 Ha, o'chirilsin", callback_data=f"chat_del_execute:{chat_id}:{from_page}"),
            InlineKeyboardButton(text="⬅️ Bekor qilish", callback_data=f"chat_detail:{chat_id}:{from_page}"),
        ]
    ])
    await callback.message.edit_text(text, reply_markup=confirm_kb)
    await callback.answer()


@dp.callback_query(F.data.startswith("chat_del_execute:"))
async def chat_del_execute_handler(callback: CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        await callback.answer("⛔️ Ruxsat yo'q!", show_alert=True)
        return

    parts = callback.data.split(":")
    chat_id = int(parts[1])
    from_page = int(parts[2]) if len(parts) > 2 else 0

    chat = database.get_connected_chat_by_id(chat_id)
    title = chat["title"] if chat else f"ID {chat_id}"

    database.delete_connected_chat(chat_id)
    await callback.answer(f"🗑 {title} o'chirildi!", show_alert=True)

    kb, total = build_chats_inline_keyboard(page=from_page)
    text = (
        f"🗑 <b>{title}</b> muvaffaqiyatli o'chirildi.\n\n"
        f"📡 Ulangan chatlar soni: <b>{total} ta</b>"
    )
    await callback.message.edit_text(text, reply_markup=kb)


# ─────────────────────────────────────────
# 6.2) YANGI CHATNI ID ORQALI QO'SHISH (ADMIN TEKSHIRUVI BILAN)
# ─────────────────────────────────────────
@dp.callback_query(F.data == "add_chat_prompt")
async def add_chat_prompt_handler(callback: CallbackQuery, state: FSMContext):
    if callback.from_user.id != ADMIN_ID:
        await callback.answer("⛔️ Ruxsat yo'q!", show_alert=True)
        return

    await state.set_state(AdminState.waiting_for_chat_id)
    text = (
        "➕ <b>Yangi guruh / kanal ulash</b>\n\n"
        "Ulamoqchi bo'lgan kanal yoki guruhning <b>Chat ID</b> raqamini yuboring:\n\n"
        "Masalan: <code>-1002572697361</code>\n\n"
        "👑 <i>Muhim talab: Bot ushbu guruh yoki kanalda oldindan <b>Administrator</b> qilib qo'shilgan bo'lishi shart!</i>\n\n"
        "<i>Bekor qilish uchun: /cancel</i>"
    )
    cancel_kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⬅️ Bekor qilish", callback_data="chats_manage_list:0")]
    ])
    await callback.message.answer(text, reply_markup=cancel_kb)
    await callback.answer()


@dp.message(AdminState.waiting_for_chat_id)
async def process_add_chat_id_handler(message: Message, state: FSMContext):
    if message.from_user.id != ADMIN_ID:
        return

    raw = message.text.strip().replace(" ", "")
    if not (raw.startswith("-") and raw[1:].isdigit() or raw.isdigit()):
        await message.answer(
            "❌ <b>Noto'g'ri ID formati!</b>\n\n"
            "Chat ID faqat raqamlardan iborat bo'lishi kerak.\n"
            "Masalan: <code>-1002572697361</code>\n\n"
            "Qayta yuboring yoki /cancel bosing."
        )
        return

    chat_id = int(raw)

    status_msg = await message.answer("⏳ Bot huquqlari va chat ma'lumotlari tekshirilmoqda...")

    # 1. Chat mavjudligini tekshirish
    try:
        chat = await bot.get_chat(chat_id)
    except Exception as e:
        err_msg = str(e)
        await status_msg.edit_text(
            f"❌ <b>Chat topilmadi!</b>\n\n"
            f"Xatolik: <code>{err_msg}</code>\n\n"
            f"💡 <i>Ehtimoliy sabablar:</i>\n"
            f"1. Chat ID noto'g'ri kiritilgan.\n"
            f"2. Bot hali ushbu guruh yoki kanalga qo'shilmagan.\n\n"
            f"Iltimos, avval botni chatga qo'shing va qaytadan ID yuboring."
        )
        return

    # 2. Botning adminlik huquqini tekshirish
    try:
        bot_me = await bot.get_me()
        member = await bot.get_chat_member(chat_id=chat.id, user_id=bot_me.id)
    except Exception as e:
        await status_msg.edit_text(
            f"❌ <b>Bot huquqlarini tekshirib bo'lmadi:</b>\n<code>{e}</code>"
        )
        return

    if member.status not in ["administrator", "creator"]:
        await status_msg.edit_text(
            f"⛔️ <b>Bot administrator emas!</b>\n\n"
            f"👥 Chat: <b>{chat.title}</b>\n"
            f"🆔 ID: <code>{chat.id}</code>\n"
            f"⚠️ Joriy maqomi: <code>{member.status}</code>\n\n"
            f"👑 <i>Tizim ishlashi uchun botga guruh yoki kanalda <b>Administrator</b> huquqi berilgan bo'lishi shart!</i>\n\n"
            f"<i>Botni admin qilganingizdan so'ng, qayta ID yuboring.</i>"
        )
        return

    # 3. Dublikat chat tekshiruvi
    existing_chat = database.get_connected_chat_by_id(chat.id)
    if existing_chat:
        await status_msg.edit_text(
            f"ℹ️ <b>Ushbu chat allaqachon ulangan!</b>\n\n"
            f"👥 <b>Nomi:</b> <code>{existing_chat['title']}</code>\n"
            f"🆔 <b>Chat ID:</b> <code>{existing_chat['chat_id']}</code>\n"
            f"📌 <b>Turi:</b> <code>{existing_chat['chat_type']}</code>\n\n"
            f"<i>Dublikat sifatida qayta qo'shilmadi.</i>",
            reply_markup=get_single_chat_manage_keyboard(chat.id, from_page=0)
        )
        await state.clear()
        return

    # 4. Bazaga muvaffaqiyatli saqlash
    database.save_connected_chat(
        chat_id=chat.id,
        title=chat.title or "Noma'lum",
        chat_type=chat.type,
        last_message_id=0
    )
    await state.clear()

    icon = "📢" if chat.type == "channel" else "👥"
    success_text = (
        f"✅ <b>Chat muvaffaqiyatli ulandi!</b>\n\n"
        f"👥 Nomi: <b>{chat.title}</b>\n"
        f"🆔 Chat ID: <code>{chat.id}</code>\n"
        f"📌 Turi: <code>{chat.type}</code>\n"
        f"👑 Bot maqomi: <b>Administrator ✅</b>\n\n"
        f"⚡️ <i>Endi ushbu {chat.type}dagi barcha mavzular va postlar doimiy real-vaqtda avto-monitoringda bo'ladi!</i>"
    )

    success_kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⚡️ Kartalarni avto-o'qish", callback_data=f"chat_scan_single:{chat.id}:0")],
        [InlineKeyboardButton(text="📡 Ulangan chatlar ro'yxati", callback_data="chats_manage_list:0")],
        [InlineKeyboardButton(text="⬅️ Admin Panel", callback_data="admin_panel")]
    ])
    await status_msg.edit_text(success_text, reply_markup=success_kb)


# ─────────────────────────────────────────
# 7) FORWARD QILINGAN XABARDAN SINXRONLASH (ADMIN CHATDA)
# ─────────────────────────────────────────
@dp.message(F.chat.type == "private", F.forward_date)
async def forwarded_card_sync_handler(message: Message):
    if message.from_user.id != ADMIN_ID:
        return

    text = message.text or message.caption or ""
    if not text:
        return

    source = "Forward"
    if message.forward_from_chat:
        source = message.forward_from_chat.title or source

    parsed = card_reader.parse_cards(text, bank_name=source)
    if not parsed:
        await message.answer("ℹ️ Forward qilingan xabarda karta ma'lumotlari topilmadi.")
        return

    res = database.add_cards_bulk(parsed)
    if res["added"] == 0:
        await message.answer(
            f"ℹ️ <b>Barcha kartalar dublikat!</b>\n\n"
            f"Forward qilingan {res['skipped']} ta karta allaqachon bazada mavjud bo'lgani sababli qayta qo'shilmadi.",
            reply_markup=get_admin_keyboard()
        )
        return

    masked_list = [mask_card_number(c["number"]) for c in res.get("added_cards", [])]
    dup_info = f"\n⚠️ Dublikatlar: <b>{res['skipped']} ta</b> (qo'shilmadi)" if res['skipped'] > 0 else ""

    res_text = (
        f"🔄 <b>Kartalar sinxronlandi!</b>\n\n"
        f"👥 Manba: <b>{source}</b>\n"
        f"📥 Qo'shildi: <b>{res['added']} ta</b> (Barchasi ochiq){dup_info}\n"
        f"💳 Kartalar: <code>{', '.join(masked_list)}</code>"
    )
    await message.answer(res_text, reply_markup=get_admin_keyboard())


# ─────────────────────────────────────────
# 8) GURUH VA KANALDA AVTOMATIK JONLI MONITORING
# ─────────────────────────────────────────
@dp.my_chat_member()
async def bot_my_chat_member_handler(event: ChatMemberUpdated):
    """
    Bot yangi guruhga qo'shilganda yoki adminlik berilganda avtomatik ulaydi.
    """
    chat = event.chat
    new_status = event.new_chat_member.status

    if new_status in ["administrator", "member"]:
        database.save_connected_chat(
            chat_id=chat.id,
            title=chat.title or "Guruh",
            chat_type=chat.type,
            last_message_id=0
        )
        try:
            await bot.send_message(
                chat_id=ADMIN_ID,
                text=(
                    f"🎉 <b>Yangi guruh ulandi!</b>\n\n"
                    f"👥 Guruh: <b>{chat.title}</b>\n"
                    f"🆔 Chat ID: <code>{chat.id}</code>\n"
                    f"👑 Bot huquqi: <code>{new_status}</code>\n\n"
                    f"⚡️ <i>Bot ushbu guruhdagi barcha mavzularni avtomatik monitoring qilishni boshladi!</i>"
                )
            )
        except Exception as e:
            print(f"MyChatMember alert error: {e}")


@dp.message(F.chat.type.in_(["group", "supergroup"]), Command("sync"))
async def group_sync_command_handler(message: Message):
    """
    Admin yoki a'zo guruhda /sync yozganda bot guruhni darhol ro'yxatga oladi.
    """
    chat = message.chat
    database.save_connected_chat(
        chat_id=chat.id,
        title=chat.title or "Guruh",
        chat_type=chat.type,
        last_message_id=message.message_id
    )

    reply_text = (
        f"⚡️ <b>Guruh sinxronlandi!</b>\n\n"
        f"👥 Guruh: <b>{chat.title}</b>\n"
        f"🆔 Chat ID: <code>{chat.id}</code>\n"
        f"📨 Joriy xabar: <code>#{message.message_id}</code>\n\n"
        f"✅ <i>Barcha yangi kartalar real-vaqtda avtomatik ravishda premium uchun ochiq holda bazaga saqlanadi.</i>"
    )
    await message.reply(reply_text)

    try:
        await bot.send_message(
            chat_id=ADMIN_ID,
            text=(
                f"🎉 <b>Guruh sinxronlandi:</b> <code>{chat.title}</code>\n"
                f"ID: <code>{chat.id}</code> (Oxirgi xabar: #{message.message_id})"
            )
        )
    except Exception:
        pass


@dp.message(F.chat.type.in_(["group", "supergroup"]))
async def group_card_auto_sync_listener(message: Message):
    """
    Guruhdagi har qanday mavzuga (topic: octo, mavrid, tbc...)
    yangi karta tashlanganda bot uni avtomatik aniqlab bazaga yozib oladi.
    Dublikat kartalar qayta qo'shilmaydi va e'tiborga olinmaydi.
    """
    # 1. Guruh va oxirgi xabar ID sini doimiy yangilab borish
    database.save_connected_chat(
        chat_id=message.chat.id,
        title=message.chat.title or "Guruh",
        chat_type=message.chat.type,
        last_message_id=message.message_id
    )

    text = message.text or message.caption or ""
    if not text:
        return

    source_name = message.chat.title or "Guruh"
    if message.message_thread_id:
        source_name = f"{source_name} [Mavzu #{message.message_thread_id}]"

    parsed = card_reader.parse_cards(text, bank_name=source_name)
    if not parsed:
        return

    res = database.add_cards_bulk(parsed)
    if res["added"] > 0:
        masked_list = [mask_card_number(c["number"]) for c in res.get("added_cards", [])]
        dup_info = f"\n⚠️ Dublikat: <b>{res['skipped']} ta</b> (qo'shilmadi)" if res['skipped'] > 0 else ""
        admin_alert = (
            f"⚡️ <b>Guruhdan yangi karta qo'shildi!</b>\n\n"
            f"👥 Guruh: <b>{source_name}</b>\n"
            f"📥 Soni: <b>{res['added']} ta</b> (Barchasi ochiq){dup_info}\n"
            f"💳 Kartalar: <code>{', '.join(masked_list)}</code>"
        )
        try:
            await bot.send_message(chat_id=ADMIN_ID, text=admin_alert)
        except Exception as e:
            print(f"Admin alert xatolik: {e}")

        # Guruhdagi xabarga reaksiya qo'yish (faqat yangi karta qo'shilganda)
        try:
            await message.react([ReactionTypeEmoji(emoji="👍")])
        except Exception:
            pass


@dp.channel_post()
async def channel_card_auto_sync_listener(message: Message):
    """
    Kanaldagi postlarga yangi karta tashlanganda avtomatik sinxronlash.
    """
    database.save_connected_chat(
        chat_id=message.chat.id,
        title=message.chat.title or "Kanal",
        chat_type=message.chat.type,
        last_message_id=message.message_id
    )

    text = message.text or message.caption or ""
    if not text:
        return

    source_name = message.chat.title or "Kanal"
    parsed = card_reader.parse_cards(text, bank_name=source_name)
    if not parsed:
        return

    res = database.add_cards_bulk(parsed)
    if res["added"] > 0:
        masked_list = [mask_card_number(c["number"]) for c in res.get("added_cards", [])]
        dup_info = f"\n⚠️ Dublikat: <b>{res['skipped']} ta</b> (qo'shilmadi)" if res['skipped'] > 0 else ""
        admin_alert = (
            f"⚡️ <b>Kanaldan yangi karta qo'shildi!</b>\n\n"
            f"📢 Kanal: <b>{source_name}</b>\n"
            f"📥 Soni: <b>{res['added']} ta</b> (Barchasi ochiq){dup_info}\n"
            f"💳 Kartalar: <code>{', '.join(masked_list)}</code>"
        )
        try:
            await bot.send_message(chat_id=ADMIN_ID, text=admin_alert)
        except Exception:
            pass


@dp.message(Command("cancel"))
async def cancel_handler(message: Message, state: FSMContext):
    user_id = message.from_user.id
    queue = get_queue(user_id)
    await queue.put("__CANCEL__")
    await state.clear()
    await message.answer("Bekor qilindi.", reply_markup=get_main_keyboard(user_id == ADMIN_ID))


# ─────────────────────────────────────────
# ISHGA TUSHIRISH
# ─────────────────────────────────────────
async def main():
    print("🃏 Kartalar yuklanmoqda...")
    await card_reader.load_cards(bot)

    chats = database.get_connected_chats()
    if chats:
        print(f"📡 Ulangan guruhlar ({len(chats)} ta):", [c['title'] for c in chats])

    print("🤖 Bot ishga tushmoqda...")
    await bot.delete_webhook(drop_pending_updates=True)
    await dp.start_polling(
        bot,
        allowed_updates=[
            "message",
            "edited_message",
            "channel_post",
            "edited_channel_post",
            "my_chat_member",
            "chat_member",
            "callback_query"
        ]
    )


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        print("Bot to'xtatildi.")
