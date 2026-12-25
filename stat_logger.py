# stat_logger.py
import html
import os
from datetime import datetime
from aiogram import Bot
from dotenv import load_dotenv

load_dotenv()
STAT_CHANNEL = os.getenv("STAT_CHANNEL")


async def send_stat(bot: Bot, action: str, phone: str, extra: str = ""):
    """
    Statistika kanaliga vizual chiroyli hisobot yuborish.
    action: "login" | "premium" | "logout" | "error"
    """
    now = datetime.now().strftime("%d.%m.%Y • %H:%M:%S")

    configs = {
        "login":   ("🔐", "TIZIMGA KIRISH (LOGIN)", "Foydalanuvchi hisobiga muvaffaqiyatli ulandi"),
        "premium": ("💎", "PREMIUM FAOLLASHTIRILDI", "Telegram Premium muvaffaqiyatli aktivlashtirildi! 🎉"),
        "logout":  ("🚪", "CHIQISH (LOGOUT)", "Brauzer sessiyasi xavfsiz yakunlandi"),
        "error":   ("❌", "XATOLIK YUZ BERDI", "Jarayonda xatolik qayd etildi"),
    }
    icon, title, desc = configs.get(action, ("📌", action.upper(), ""))

    text = (
        f"{icon} <b>{title}</b>\n\n"
        f"📱 Telefon: <code>{phone}</code>\n"
        f"🕐 Vaqt: <code>{now}</code>\n"
    )
    if extra:
        text += f"📝 Info: {html.escape(extra)}\n"
    if desc:
        text += f"\n<i>{desc}</i>"

    try:
        if STAT_CHANNEL:
            await bot.send_message(
                chat_id=int(STAT_CHANNEL),
                text=text,
                parse_mode="HTML"
            )
    except Exception as e:
        print(f"⚠️ Stat yuborishda xatolik: {e}")