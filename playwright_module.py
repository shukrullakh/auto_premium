# playwright_module.py
import asyncio
import os
import re
from typing import Optional, Any
from playwright.async_api import async_playwright, Page, Browser, BrowserContext
from stat_logger import send_stat

# ─────────────────────────────────────────
# Queue manager (Foydalanuvchi xabarlarini navbatlash)
# ─────────────────────────────────────────
sms_queues: dict[int, asyncio.Queue] = {}


def get_queue(user_id: int) -> asyncio.Queue:
    if user_id not in sms_queues:
        sms_queues[user_id] = asyncio.Queue()
    return sms_queues[user_id]


def clear_queue(user_id: int):
    """Eski, o'qilmay qolgan xabarlardan navbatni tozalash"""
    if user_id in sms_queues:
        q = sms_queues[user_id]
        while not q.empty():
            try:
                q.get_nowait()
            except Exception:
                break


def remove_queue(user_id: int):
    if user_id in sms_queues:
        del sms_queues[user_id]


# ─────────────────────────────────────────
# 1-BOSQICH: Telefon raqamini yuborish
# ─────────────────────────────────────────
async def get_code_action(page: Page, phone_number: str):
    print(f"📲 Telefon yuborilmoqda: {phone_number}")

    try:
        await page.goto("https://web.telegram.org/a/", wait_until="domcontentloaded", timeout=30000)
        await page.wait_for_timeout(3000)
        print("✅ Telegram Web sahifasi yuklandi")
    except Exception as e:
        print(f"❌ goto xatolik: {e}")
        await page.screenshot(path="goto_error.png")
        raise Exception(f"Telegram Web sahifasini ochib bo'lmadi: {e}")

    # 1. Telefon raqami kiritish maydoni allaqachon ochiq bo'lsa
    phone_locator = page.locator("input[id='sign-in-phone-number'], input[name='phone-number'], input[type='tel']").first
    phone_ready = False
    try:
        if await phone_locator.is_visible(timeout=2000):
            phone_ready = True
            print("✅ Telefon kiritish maydoni darhol aniqlandi")
    except Exception:
        pass

    # 2. Agar telefon maydoni ochiq bo'lmasa, "Log in by phone number" tugmasini kutib bosamiz
    if not phone_ready:
        print("⏳ 'Log in by phone number' tugmasi kutilmoqda (QR yuklanishi)...")
        login_btn = page.locator(
            "button:has-text('Log in by phone number'), "
            "button:has-text('LOG IN BY PHONE NUMBER'), "
            "button:has-text('phone number'), "
            "button:has-text('Войти по номеру'), "
            ".btn-primary:has-text('phone'), "
            "div[role='button']:has-text('phone')"
        ).first
        try:
            await login_btn.wait_for(state="visible", timeout=25000)
            await login_btn.click(timeout=5000)
            print("✅ 'Log in by phone number' tugmasi bosildi")
            await page.wait_for_timeout(1500)
        except Exception as e:
            print(f"⚠️ Login tugmasini kutishda xatolik: {e}")

    # 3. Telefon raqami kiritish maydonini kutamiz
    print("⏳ Telefon kiritish maydoni kutilmoqda...")
    try:
        await phone_locator.wait_for(state="visible", timeout=20000)
    except Exception:
        await page.screenshot(path="phone_input_not_found.png")
        raise Exception("Telegram Web da telefon raqami kiritish maydoni yuklanmadi. Qaytadan urinib ko'ring.")

    await phone_locator.click()
    await page.keyboard.press("ControlOrMeta+A")
    await page.keyboard.press("Backspace")
    await phone_locator.fill(phone_number)
    await page.wait_for_timeout(800)

    # 4. Next / Submit tugmasini bosish
    submit_selectors = [
        "button[type='submit']",
        "button:has-text('Next')",
        "button:has-text('Далее')",
        ".btn-primary",
    ]
    for sel in submit_selectors:
        try:
            s_btn = page.locator(sel).first
            if await s_btn.is_visible(timeout=2000):
                await s_btn.click(timeout=5000)
                break
        except Exception:
            pass

    await page.wait_for_timeout(3000)

    # Telefon raqamida xatolik bormi (Invalid number, Flood wait va h.k.)?
    error_loc = page.locator(".input-message.error, .error, .form-error").first
    if await error_loc.is_visible(timeout=2000):
        err_text = (await error_loc.inner_text()).strip()
        await page.screenshot(path="phone_error.png")
        raise Exception(f"Telegram serveri telefon raqamini qabul qilmadi: {err_text}")

    print("📩 SMS kod yuborildi!")


# ─────────────────────────────────────────
# 2-BOSQICH: SMS kodni kiritish va tekshirish
# ─────────────────────────────────────────
async def login_action(page: Page, code: str) -> str:
    """
    Kiritilgan SMS kodni Telegram ga kiritadi va natijani tekshiradi.
    Qaytaradi:
      - 'SUCCESS': Login muvaffaqiyatli yakunlandi (2FA talab qilinmadi)
      - '2FA_REQUIRED': Hisobda 2FA paroli talab qilinmoqda
    Xatolik bo'lsa (kod xato/eskirgan) Exception ko'taradi.
    """
    print(f"🔑 SMS kod kiritilmoqda: {code}")

    code_selectors = [
        "input[id='sign-in-code']",
        "input[name='sign-in-code']",
        ".input-wrapper input[type='tel']",
        "input[type='tel']",
    ]
    code_input = None
    for sel in code_selectors:
        try:
            loc = page.locator(sel).first
            if await loc.is_visible(timeout=5000):
                code_input = loc
                break
        except Exception:
            pass

    if not code_input:
        await page.screenshot(path="code_input_not_found.png")
        raise Exception("SMS kod kiritish oynasi topilmadi yoki vaqti tugagan.")

    clean_code = "".join(filter(str.isdigit, code))
    if not clean_code:
        raise ValueError("SMS kod faqat raqamlardan iborat bo'lishi kerak!")

    await code_input.click()
    await page.keyboard.press("ControlOrMeta+A")
    await page.keyboard.press("Backspace")
    await code_input.fill(clean_code)
    print("✅ SMS kod kiritildi, javob kutilmoqda...")
    await page.wait_for_timeout(3500)

    # 1. Kod xatoligini tekshirish
    error_selectors = [
        ".input-message.error",
        ".error",
        "text=Invalid code",
        "text=PHONE_CODE_INVALID",
        "text=Code expired",
        "text=Неверный код",
    ]
    for e_sel in error_selectors:
        try:
            err = page.locator(e_sel).first
            if await err.is_visible(timeout=1000):
                err_text = (await err.inner_text()).strip() if await err.count() > 0 else "Kod noto'g'ri"
                await page.screenshot(path="code_error.png")
                raise ValueError(f"SMS kod noto'g'ri kiritildi yoki eskirgan ({err_text})!")
        except ValueError:
            raise
        except Exception:
            pass

    # 2. 2FA (ikki bosqichli parol) so'ralyaptimi?
    password_selectors = [
        "input[id='sign-in-password']",
        "input[type='password']",
        ".input-wrapper input[type='password']",
    ]
    for p_sel in password_selectors:
        try:
            p_input = page.locator(p_sel).first
            if await p_input.is_visible(timeout=2000):
                print("🔐 2FA parol talab qilinmoqda...")
                return "2FA_REQUIRED"
        except Exception:
            pass

    # 3. Asosiy ekranga o'tildimi?
    if await is_logged_in(page):
        print("✅ Login to'liq muvaffaqiyatli (2FA talab qilinmadi)!")
        return "SUCCESS"

    # Agar hali ham kod ekranida bo'lsa va xato matni chiqmagan bo'lsa:
    code_still_there = await code_input.is_visible(timeout=1000)
    if code_still_there:
        await page.screenshot(path="code_unaccepted.png")
        raise ValueError("Kiritilgan SMS kod qabul qilinmadi. Iltimos, to'g'ri kodni yuboring.")

    return "SUCCESS"


# ─────────────────────────────────────────
# 3-BOSQICH: 2FA parol kiritish
# ─────────────────────────────────────────
async def twofa_action(page: Page, password: str) -> bool:
    print("🔐 2FA parol kiritilmoqda...")

    password_selectors = [
        "input[id='sign-in-password']",
        "input[type='password']",
        ".input-wrapper input[type='password']",
    ]
    p_input = None
    for sel in password_selectors:
        try:
            loc = page.locator(sel).first
            if await loc.is_visible(timeout=3000):
                p_input = loc
                break
        except Exception:
            pass

    if not p_input:
        print("ℹ️ 2FA maydoni ko'rinmadi, tizimga kirilgan bo'lishi mumkin.")
        return await is_logged_in(page)

    await p_input.click()
    await p_input.fill(password)
    await page.wait_for_timeout(500)

    submit_btn = page.locator("button[type='submit'], button:has-text('Next')").first
    if await submit_btn.is_visible(timeout=2000):
        await submit_btn.click(timeout=5000)

    # Parol tekshiruvi: xatolik chiqishi yoki login bo'lishini kutamiz
    error_selectors = [
        ".input-message.error",
        ".error",
        "div.input-message",
        ":has-text('Invalid password')",
        ":has-text('Неверный пароль')",
    ]
    deadline = asyncio.get_running_loop().time() + 10
    while asyncio.get_running_loop().time() < deadline:
        if await is_logged_in(page):
            print("✅ 2FA kiritildi va qabul qilindi!")
            return True

        for e_sel in error_selectors:
            try:
                err = page.locator(e_sel).first
                if await err.is_visible(timeout=500):
                    err_txt = (await err.inner_text()).strip() if await err.count() > 0 else "Noto'g'ri parol"
                    if "invalid" in err_txt.lower() or "неверн" in err_txt.lower() or "error" in err_txt.lower():
                        await page.screenshot(path="2fa_error.png")
                        raise ValueError(f"Kiritilgan 2FA parol noto'g'ri ({err_txt})!")
            except ValueError:
                raise
            except Exception:
                pass

        await page.wait_for_timeout(800)

    print("ℹ️ 2FA tekshiruvi yakunlandi.")
    return await is_logged_in(page)


async def is_logged_in(page: Page) -> bool:
    """Foydalanuvchi Telegram Web ga kirganligini tekshiradi"""
    chat_selectors = [
        "#MiddleColumn",
        "#telegram-search-input",
        ".chat-list",
        ".chatlist",
        ".LeftMain",
        "#middle-column",
        "input.search-input",
    ]
    for sel in chat_selectors:
        try:
            if await page.locator(sel).first.is_visible(timeout=1500):
                return True
        except Exception:
            pass
    return False


# ─────────────────────────────────────────
# 4-BOSQICH: PremiumBot ni ochish (Ishonchli va Tez)
# ─────────────────────────────────────────
async def is_premium_chat_open(page: Page) -> bool:
    """PremiumBot chati ochilganligini tekshirish"""
    try:
        if "premiumbot" in page.url.lower() and await page.locator("#MiddleColumn, .middle-column, .messages-container, .bubbles").first.is_visible(timeout=1500):
            return True
    except Exception:
        pass

    title_selectors = [
        "#MiddleColumn:has-text('Premium Bot')",
        ".middle-column:has-text('Premium Bot')",
        ".chat-info:has-text('Premium Bot')",
        ".ChatInfo:has-text('Premium Bot')",
        "header:has-text('Premium Bot')",
        "div.ChatInfo:has-text('Premium')",
        "header:has-text('Premium')",
        ".chat-info:has-text('Premium')",
    ]
    for sel in title_selectors:
        try:
            if await page.locator(sel).first.is_visible(timeout=1500):
                return True
        except Exception:
            pass
    return False


async def open_premium_bot(page: Page):
    print("🔍 PremiumBot qidirilmoqda va ochilmoqda...")

    # Allaqachon ochilganmi?
    if await is_premium_chat_open(page):
        print("✅ PremiumBot allaqachon ochiq")
        return

    # 1-usul: Chatlar ro'yxatida (LeftColumn) Premium Bot bormi?
    chat_selectors = [
        ".chat-list .ListItem:has-text('Premium Bot')",
        ".chatlist .ListItem:has-text('Premium Bot')",
        ".chat-item:has-text('Premium Bot')",
        "#LeftColumn .ListItem:has-text('Premium Bot')",
        "div[role='button']:has-text('Premium Bot')",
    ]
    for sel in chat_selectors:
        try:
            loc = page.locator(sel).first
            if await loc.is_visible(timeout=1500):
                await loc.click(timeout=3000)
                await page.wait_for_timeout(2000)
                if await is_premium_chat_open(page):
                    print(f"✅ PremiumBot chatlar ro'yxatidan ochildi: {sel}")
                    return
        except Exception:
            pass

    # 2-usul: t.me/premiumbot ichki linki orqali ochish (Telegram Web ichki routeri darhol taniyadi)
    try:
        await page.evaluate("""
            () => {
                let link = document.getElementById('bot-auto-open-link');
                if (!link) {
                    link = document.createElement('a');
                    link.id = 'bot-auto-open-link';
                    link.href = 'https://t.me/premiumbot';
                    link.style.display = 'none';
                    document.body.appendChild(link);
                }
                link.click();
            }
        """)
        await page.wait_for_timeout(3000)
        if await is_premium_chat_open(page):
            print("✅ PremiumBot ichki link orqali ochildi")
            return
    except Exception as e:
        print(f"Ichki link orqali ochish: {e}")

    # 3-usul: URL Hash orqali to'g'ridan ochish
    try:
        current = page.url
        if "web.telegram.org/a" in current:
            await page.evaluate("window.location.hash = '#@premiumbot'")
            await page.wait_for_timeout(2500)
            if await is_premium_chat_open(page):
                print("✅ PremiumBot hash orqali ochildi")
                return
    except Exception as e:
        print(f"Hash navigatsiya: {e}")

    # 4-usul: Qidiruv paneli orqali real klaviatura bilan qidirish
    try:
        search_loc = page.locator(
            "#telegram-search-input, input[placeholder*='Search'], input[placeholder*='Поиск'], input.search-input, .input-search input"
        ).first
        if await search_loc.is_visible(timeout=2000):
            await search_loc.click(timeout=3000)
            await page.wait_for_timeout(500)

        # Klaviaturadan tozalab, haqiqiy harflarni yozamiz
        await page.keyboard.press("ControlOrMeta+A")
        await page.keyboard.press("Backspace")
        await page.wait_for_timeout(300)
        await page.keyboard.type("PremiumBot", delay=100)
        await page.wait_for_timeout(2500)

        # Qidiruv natijalaridan birinchisini (Premium Bot) bosish
        result_selectors = [
            ".search-result-contact:has-text('Premium Bot')",
            ".ListItem:has-text('Premium Bot')",
            "div[role='button']:has-text('Premium Bot')",
            "div.ListItem-button:has-text('Premium Bot')",
            ":has-text('Premium Bot')",
        ]
        for r_sel in result_selectors:
            try:
                r_loc = page.locator(r_sel).first
                if await r_loc.is_visible(timeout=2000):
                    await r_loc.click(timeout=5000)
                    await page.wait_for_timeout(2500)
                    if await is_premium_chat_open(page):
                        print(f"✅ PremiumBot qidiruv natijasidan ochildi: {r_sel}")
                        return
            except Exception:
                pass
    except Exception as e:
        print(f"Qidiruvda xatolik: {e}")

    # Escape bosib qidiruvni yopib, qayta tekshirish
    await page.keyboard.press("Escape")
    await page.wait_for_timeout(1000)

    if not await is_premium_chat_open(page):
        await page.screenshot(path="premiumbot_open_failed.png")
        raise Exception("Telegram Web orqali PremiumBot ochilmadi. Iltimos, qayta urinib ko'ring.")

    print("✅ PremiumBot muvaffaqiyatli ochildi!")


# ─────────────────────────────────────────
# 5-BOSQICH: PremiumBot ga /start yuborish
# ─────────────────────────────────────────
async def start_premium_bot(page: Page):
    print("▶️ PremiumBot ga /start yuborilmoqda...")

    # 1. Start tugmasi ko'rinib turgan bo'lsa
    start_selectors = [
        "button:has-text('START')",
        "button:has-text('Start')",
        "button:has-text('Boshlash')",
        "button:has-text('Начать')",
        ".start-bot-button",
        "button.bot-start",
        ".Button:has-text('START')",
        ".Button:has-text('Start')",
        "div[role='button']:has-text('START')",
        "div[role='button']:has-text('Start')",
    ]
    for sel in start_selectors:
        try:
            btn = page.locator(sel).first
            if await btn.is_visible(timeout=1500):
                await btn.click(timeout=5000)
                await page.wait_for_timeout(2500)
                print(f"✅ Start tugmasi bosildi: {sel}")
                return
        except Exception:
            pass

    # 2. Xabar qutisi orqali /start yozish
    msg_inputs = [
        "div.input-message-input",
        "div[contenteditable='true']",
        "div[role='textbox']",
        ".input-message-input",
    ]
    for inp_sel in msg_inputs:
        try:
            inp = page.locator(inp_sel).last
            if await inp.is_visible(timeout=2000):
                await inp.click(timeout=3000)
                await page.keyboard.press("ControlOrMeta+A")
                await page.keyboard.type("/start")
                await page.keyboard.press("Enter")
                await page.wait_for_timeout(3000)
                print("✅ /start yozib yuborildi")
                return
        except Exception:
            pass


# ─────────────────────────────────────────
# 6-BOSQICH: Obuna / To'lov tugmasini topish
# ─────────────────────────────────────────
async def wait_for_pay_button(page: Page):
    print("🔍 Pay / Obuna tugmasi qidirilmoqda...")

    deadline = asyncio.get_running_loop().time() + 25
    while asyncio.get_running_loop().time() < deadline:
        # Hisobda allaqachon Premium bormi?
        body_text = (await page.inner_text("body")).lower()
        if "already have telegram premium" in body_text or "allaqachon telegram premium" in body_text or "у вас уже оформлена подписка" in body_text:
            raise Exception("Hisobingizda allaqachon faol Telegram Premium mavjud!")

        direct_selectors = [
            ".Invoice button",
            "button.Invoice",
            ".invoice button",
            "button.invoice-button",
            ".media-invoice button",
            "button:has-text('Pay')",
            "button:has-text('UZS')",
            "button:has-text('USD')",
            "button:has-text('EUR')",
            "button:has-text('RUB')",
            "button:has-text('Оплатить')",
            ".reply-markup button",
            ".reply-markup-button",
            "button.is-inline",
            ".inline-button",
            "div[role='button']:has-text('Pay')",
            "div[role='button']:has-text('UZS')",
        ]

        for sel in direct_selectors:
            try:
                btns = await page.locator(sel).all()
                for btn in reversed(btns):
                    if not await btn.is_visible(timeout=300):
                        continue
                    text = (await btn.inner_text()).strip()
                    currencies = ["UZS", "USD", "EUR", "RUB", "₽", "$", "€", "₹"]
                    keywords = ["pay", "subscribe", "obuna", "oy", "month", "год", "оформить", "оплатить"]
                    if any(c in text for c in currencies) or any(k in text.lower() for k in keywords):
                        print(f"📋 To'lov tugmasi topildi: '{text}' ({sel})")
                        return btn
            except Exception:
                pass

        await page.wait_for_timeout(1000)

    await page.screenshot(path="pay_btn_not_found.png")
    raise Exception("PremiumBot to'lov tugmasini yubormadi yoki obuna mavjud emas.")


async def check_is_premium(page: Page, timeout: float = 180.0, notify_func = None) -> bool:
    """
    Hisobda Telegram Premium faollashtirilganligini 1 dan 3 daqiqagacha davriy tekshiradi:
    Ba'zida to'lov o'tgach, Telegram Premium statusi bir zumda emas, 1-3 daqiqa ichida faollashadi.
    1. @PremiumBot chatidagi tasdiq xabarlari (Thank you, All set, Premium active, Paid)
    2. /start yuborilganda 'You already have a Telegram Premium subscription' javobi
    3. Telegram Web interfeysidagi Premium yulduzcha (badge)
    4. Telegram Web ichki holati (JavaScript / Redux)
    """
    print(f"⏳ Telegram Premium faolligi tekshirilmoqda (kutilishi mumkin bo'lgan maksimal vaqt: {int(timeout)} soniya)...")
    if notify_func and timeout > 30.0:
        await notify_func("⏳ <b>To'lov qabul qilindi!</b>\nTelegram Premium hisobga biriktirilishi kutilmoqda (bu 1 daqiqadan 3 daqiqagacha vaqt olishi mumkin)...")

    start_time = asyncio.get_running_loop().time()
    deadline = start_time + timeout
    last_notify_time = start_time
    last_start_sent_time = 0.0

    while asyncio.get_running_loop().time() < deadline:
        now = asyncio.get_running_loop().time()
        elapsed = int(now - start_time)

        # 1. Chatdagi so'nggi xabarlar va invoice tugmasi
        try:
            chat_text = (await page.locator(".messages-container, .bubbles, .chat-list, body").first.inner_text()).lower()
            success_phrases = [
                "thank you for subscribing",
                "you're all set",
                "premium is now active",
                "subscription is active",
                "спасибо за подписку",
                "подписка оформлена",
                "подписка активирована",
                "already have telegram premium",
                "у вас уже оформлена подписка",
                "allaqachon telegram premium",
                "muvaffaqiyatli faollashtirildi",
            ]
            if any(ph in chat_text for ph in success_phrases):
                print(f"⭐️ Telegram Premium chatdagi tasdiq xabari orqali aniqlandi ({elapsed}s)! 🎉")
                return True

            # Invoice tugmasi 'Paid' bo'lib o'zgarganmi
            paid_btn = page.locator("button:has-text('Paid'), button:has-text('Оплачено'), button:has-text('To\\'langan')").first
            if await paid_btn.is_visible(timeout=200):
                print(f"⭐️ Telegram Premium 'Paid' invoice tugmasi orqali tasdiqlandi ({elapsed}s)!")
                return True
        except Exception:
            pass

        # 2. Telegram Web interfeysida Premium yulduzchasi (badge / icon)
        try:
            badges = page.locator(
                ".icon-premium, .premium-badge, .badge-premium, "
                "svg.premium-star, i.icon-star-premium, [data-premium]"
            )
            if await badges.first.is_visible(timeout=200):
                print(f"⭐️ Telegram Premium profil yulduzchasi orqali aniqlandi ({elapsed}s)!")
                return True
        except Exception:
            pass

        # 3. Telegram Web JavaScript global state tekshiruvi
        try:
            is_prem_js = await page.evaluate("""
                () => {
                    try {
                        if (window.Telegram?.isPremium) return true;
                        if (window.__GLOBAL_STATE__) {
                            const s = window.__GLOBAL_STATE__;
                            const uid = s.currentUserId;
                            if (uid && s.users?.byId?.[uid]?.isPremium) return true;
                        }
                    } catch(e) {}
                    try {
                        if (document.querySelector('.own .icon-premium, .sidebar-header .icon-premium, [data-peer-id].is-premium')) {
                            return true;
                        }
                    } catch(e) {}
                    return false;
                }
            """)
            if is_prem_js:
                print(f"⭐️ Telegram Web JavaScript state orqali Premium tasdiqlandi ({elapsed}s)!")
                return True
        except Exception:
            pass

        # 4. Har 30 soniyada @PremiumBot ga /start yuborib tekshirish
        if now - last_start_sent_time > 30.0:
            last_start_sent_time = now
            try:
                await start_premium_bot(page)
                await page.wait_for_timeout(2000)
                bot_response = (await page.locator(".messages-container, .bubbles, body").last.inner_text()).lower()
                if (
                    "already have telegram premium" in bot_response or
                    "у вас уже оформлена подписка" in bot_response or
                    "allaqachon telegram premium" in bot_response or
                    "thank you for subscribing" in bot_response or
                    "all set" in bot_response
                ):
                    print(f"⭐️ @PremiumBot orqali Premium tasdiqlandi ({elapsed}s): 'Already have Telegram Premium'!")
                    return True
            except Exception:
                pass

        # Har 40 soniyada foydalanuvchiga yangilanish yuborish
        if notify_func and (now - last_notify_time > 40.0):
            last_notify_time = now
            print(f"⏳ Premium faollashishi kutilmoqda ({elapsed}s / {int(timeout)}s)...")
            try:
                await notify_func(f"⏳ Telegram Premium faollashtirilishi kutilmoqda ({elapsed} soniya o'tdi)...")
            except Exception:
                pass

        if timeout <= 5.0:
            break

        await page.wait_for_timeout(3000)

    print(f"⚠️ {int(timeout)} soniya ichida Telegram Premium faolligi tasdiqlanmadi.")
    return False


# ─────────────────────────────────────────
# 7-BOSQICH: Checkout PAY tugmasini bosish
# ─────────────────────────────────────────
async def click_checkout_pay(page: Page) -> bool:
    print("💳 Checkout PAY bosilmoqda...")

    deadline = asyncio.get_running_loop().time() + 25.0
    while asyncio.get_running_loop().time() < deadline:
        # 1. Complete Payment allaqachon ochilganmi?
        if await page.locator(":has-text('Complete Payment'), h3:has-text('Complete Payment')").first.is_visible(timeout=500):
            print("✅ 'Complete Payment' modali allaqachon ochiq!")
            return True

        # 2. Checkout oynasidagi checkbox (Terms of Service)
        try:
            # React native property setter
            await page.evaluate("""
                () => {
                    const cb = document.querySelector('.modal-container input[type="checkbox"], div[role="dialog"] input[type="checkbox"], input[type="checkbox"]');
                    if (cb && !cb.checked) {
                        const proto = window.HTMLInputElement.prototype;
                        const setter = Object.getOwnPropertyDescriptor(proto, 'checked')?.set;
                        if (setter) setter.call(cb, true);
                        cb.dispatchEvent(new Event('click', { bubbles: true }));
                        cb.dispatchEvent(new Event('input', { bubbles: true }));
                        cb.dispatchEvent(new Event('change', { bubbles: true }));
                    }
                }
            """)
            # Playwright orqali ham checkboxni bosish
            cb_loc = page.locator(".modal-container input[type='checkbox'], div[role='dialog'] input[type='checkbox']").first
            if await cb_loc.is_visible(timeout=300):
                if not await cb_loc.is_checked():
                    await cb_loc.click(force=True)
            else:
                label_loc = page.locator(".modal-container .Checkbox, .modal-container label").first
                if await label_loc.is_visible(timeout=300):
                    await label_loc.click(force=True)
            await page.wait_for_timeout(300)
        except Exception:
            pass

        # 3. Checkout modalidagi PAY tugmasi
        pay_btn = page.locator(
            ".modal-container button:has-text('PAY UZS'), "
            ".modal-container button:has-text('PAY USD'), "
            ".modal-container button:has-text('PAY EUR'), "
            ".modal-container button:has-text('PAY RUB'), "
            "div[role='dialog'] button:has-text('PAY UZS'), "
            "div[role='dialog'] button:has-text('PAY USD'), "
            ".modal-container button:has-text('PAY'), "
            "div[role='dialog'] button:has-text('PAY')"
        ).last

        try:
            if await pay_btn.is_visible(timeout=500):
                # Disabled bo'lsa olib tashlash
                await page.evaluate("""(b) => { if (b) b.removeAttribute('disabled'); }""", await pay_btn.element_handle())
                await pay_btn.click(timeout=5000, force=True)
                print("✅ Checkout PAY bosildi: .modal-container button:has-text('PAY UZS')")

                # Complete Payment ga o'tishini 6 soniya kutish
                for _ in range(6):
                    await page.wait_for_timeout(1000)
                    if await page.locator(":has-text('Complete Payment'), h3:has-text('Complete Payment')").first.is_visible(timeout=500):
                        print("✅ 'Complete Payment' sahifasiga o'tildi!")
                        return True
        except Exception:
            pass

        await page.wait_for_timeout(1000)

    # Yakuniy tekshiruv
    if await page.locator(":has-text('Complete Payment'), h3:has-text('Complete Payment')").first.is_visible(timeout=2000):
        return True

    print("⚠️ 'Complete Payment' modali ochilmadi")
    return False


# ─────────────────────────────────────────
# ─────────────────────────────────────────
# 8-BOSQICH: Karta formasi tayyorligini kutish va to'ldirish
# ─────────────────────────────────────────
async def wait_for_card_form_ready(page: Page, timeout: float = 25.0) -> tuple[Any, Any]:
    """
    Complete Payment modali ichidagi karta raqami maydoni (yoki uning iframe'i)
    to'liq yuklanib ko'ringuncha kutadi.
    Topilsa (card_scope, card_number_loc) qaytaradi.
    """
    print("⏳ Karta formasi (iframe) yuklanishi kutilmoqda...")
    card_sel = (
        "input[placeholder*='1234'], input[autocomplete='cc-number'], "
        "input[name='cardNumber'], input[name='card-number'], input[id='cardNumber'], "
        "input[placeholder*='0000'], input[placeholder*='Card'], input[type='tel']"
    )

    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        # 1. Iframe larni tekshirish (SmartGlocal)
        for frame in page.frames:
            if frame == page.main_frame:
                continue
            try:
                loc = frame.locator(card_sel).first
                if await loc.is_visible(timeout=250):
                    print(f"✅ Karta maydoni iframe ichida topildi ({frame.url[:60]})")
                    return frame, loc
            except Exception:
                pass

        # 2. Asosiy modal konteynerini tekshirish
        try:
            loc = page.locator(f".modal-container {card_sel}, div[role='dialog'] {card_sel}").first
            if await loc.is_visible(timeout=250):
                print("✅ Karta maydoni sahifada topildi")
                return page, loc
        except Exception:
            pass

        # 3. Har qanday frame tekshirish
        for frame in page.frames:
            try:
                loc = frame.locator(card_sel).first
                if await loc.is_visible(timeout=200):
                    print("✅ Karta maydoni topildi")
                    return frame, loc
            except Exception:
                pass

        await page.wait_for_timeout(400)

    print("⚠️ Karta formasi belgilangan vaqt ichida yuklanmadi!")
    return None, None


async def fill_card_form(card_scope: Any, page: Page, card: dict) -> bool:
    """
    Karta ma'lumotlarini (Raqam, Amal qilish muddati, CVC va Ism) to'ldiradi.
    """
    print("💳 Karta ma'lumotlari kiritilmoqda...")

    card_sel = (
        "input[placeholder*='1234'], input[autocomplete='cc-number'], "
        "input[name='cardNumber'], input[name='card-number'], input[id='cardNumber'], "
        "input[placeholder*='0000'], input[placeholder*='Card'], input[type='tel']"
    )
    exp_sel = (
        "input[placeholder*='MM'], input[placeholder*='ММ'], input[placeholder*='YY'], "
        "input[aria-label*='MM/YY'], input[aria-label*='Expiration'], input[name='cardExp'], "
        "input[name='card_expiry'], input[name='exp-date'], input[autocomplete='cc-exp'], #cardExp"
    )
    # E'TIBOR: input[placeholder*='123'] aslo ishlatilmaydi! Chunki u '1234 5678 ...' karta raqamini ham moslashtirib yuboradi!
    cvc_sel = (
        "input[placeholder*='CVC'], input[placeholder*='CVV'], "
        "input[aria-label*='CVC'], input[aria-label*='CVV'], input[aria-label*='Security code'], "
        "input[name='cardCvc'], input[name='cvc'], input[name='cvv'], input[autocomplete='cc-csc'], #cardCvc"
    )
    name_sel = (
        ".modal-container input[placeholder*='Full name'], .modal-container input[placeholder*='name'], "
        "input[placeholder*='Full name'], input[placeholder*='name'], input[name='name'], "
        "input[name='cardholder'], input[name='fullName']"
    )

    # 1. Karta raqami maydoni
    card_input = None
    if card_scope:
        try:
            loc = card_scope.locator(card_sel).first
            if await loc.is_visible(timeout=400):
                card_input = loc
        except Exception:
            pass

    if not card_input:
        for f in page.frames:
            try:
                loc = f.locator(card_sel).first
                if await loc.is_visible(timeout=250):
                    card_input = loc
                    card_scope = f
                    break
            except Exception:
                pass

    if not card_input:
        try:
            loc = page.locator(card_sel).first
            if await loc.is_visible(timeout=300):
                card_input = loc
                card_scope = page
        except Exception:
            pass

    if not card_input:
        print("⚠️ Card number maydoni aniqlanmadi!")
        return False

    # Karta raqamini kiritish (fill va type)
    try:
        await card_input.click()
        await card_input.fill("")
        await card_input.fill(card["number"])
        print("✅ Card number fill bilan kiritildi")
    except Exception as e:
        print(f"⚠️ Card number fill xato: {e}")
        try:
            await card_input.type(card["number"], delay=15)
            print("✅ Card number type bilan kiritildi")
        except Exception:
            return False

    # 2. Amal qilish muddati (MM/YY)
    exp_input = None
    if card_scope:
        try:
            loc = card_scope.locator(exp_sel).first
            if await loc.is_visible(timeout=400):
                exp_input = loc
        except Exception:
            pass

    if not exp_input:
        for f in page.frames:
            try:
                loc = f.locator(exp_sel).first
                if await loc.is_visible(timeout=250):
                    exp_input = loc
                    break
            except Exception:
                pass

    if not exp_input:
        try:
            loc = page.locator(exp_sel).first
            if await loc.is_visible(timeout=300):
                exp_input = loc
        except Exception:
            pass

    if exp_input:
        try:
            await exp_input.click()
            await exp_input.fill("")
            await exp_input.fill(card["expiry"])
            print(f"✅ Expiry fill bilan kiritildi: {card['expiry']}")
        except Exception:
            try:
                await exp_input.type(card["expiry"], delay=15)
                print(f"✅ Expiry type bilan kiritildi: {card['expiry']}")
            except Exception:
                pass
    else:
        print("⚠️ Expiry maydoni aniqlanmadi!")

    # 3. CVC / CVV (Faqat haqiqiy CVC maydoni)
    cvc_input = None
    if card_scope:
        try:
            loc = card_scope.locator(cvc_sel).first
            if await loc.is_visible(timeout=400):
                cvc_input = loc
        except Exception:
            pass

    if not cvc_input:
        for f in page.frames:
            try:
                loc = f.locator(cvc_sel).first
                if await loc.is_visible(timeout=250):
                    cvc_input = loc
                    break
            except Exception:
                pass

    if not cvc_input:
        try:
            loc = page.locator(cvc_sel).first
            if await loc.is_visible(timeout=300):
                cvc_input = loc
        except Exception:
            pass

    if cvc_input:
        try:
            await cvc_input.click()
            await cvc_input.fill("")
            await cvc_input.fill(card["cvv"])
            print("✅ CVC fill bilan kiritildi")
        except Exception:
            try:
                await cvc_input.type(card["cvv"], delay=15)
                print("✅ CVC type bilan kiritildi")
            except Exception:
                pass
    else:
        print("⚠️ CVC maydoni aniqlanmadi!")

    # Karta maydonlari qiymatlarini qayta tekshirish (Verification)
    try:
        val_card = await card_input.input_value()
        val_exp = await exp_input.input_value() if exp_input else ""
        val_cvc = await cvc_input.input_value() if cvc_input else ""
        digits_card = "".join(filter(str.isdigit, val_card))
        print(f"📋 Formadagi qiymatlar -> Card: {val_card[:4]}... (raqamlar soni: {len(digits_card)}), Exp: {val_exp}, CVC: {'*' * len(val_cvc)}")

        # Agar karta raqami to'liq tushmagan bo'lsa (masalan 12 tadan kam bo'lsa)
        if len(digits_card) < 12:
            print("⚠️ Karta raqami to'liq emas, qayta kiritilmoqda...")
            await card_input.click()
            await page.keyboard.press("ControlOrMeta+A")
            await page.keyboard.press("Backspace")
            await page.keyboard.type(card["number"], delay=20)
            val_card = await card_input.input_value()
            print(f"📋 Qayta kiritildi -> Card: {val_card[:4]}... (raqamlar soni: {len(''.join(filter(str.isdigit, val_card)))})")
    except Exception as e:
        print(f"ℹ️ Input qiymatini tekshirish: {e}")

    # 4. Full name (CUSTOMER INFO) - 2 xil to'lov formasi mavjud:
    # 1-toifa: Faqat Card number, MM/YY, CVC (Full name talab qilinmaydi)
    # 2-toifa: Karta kiritilgach, 'CUSTOMER INFO' -> 'Full name' maydoni dinamik paydo bo'ladi
    print("⏳ 'CUSTOMER INFO' / 'Full name' maydoni tekshirilmoqda...")
    await page.wait_for_timeout(1000)

    name_input = None
    name_selectors = [
        "input[placeholder*='Full name' i]",
        "input[placeholder*='name' i]",
        "input[placeholder*='имя' i]",
        "input[placeholder*='ism' i]",
        "input[name*='fullName' i]",
        "input[name*='cardholder' i]",
        "input[name*='name' i]",
        "input[id*='fullName' i]",
        "input[id*='cardholder' i]",
        "input[id*='name' i]",
        "input[autocomplete*='name' i]",
        "#fullName",
        "#cardholderName",
        "#cardholder",
        "#name",
    ]

    # Avvalo card_scope (iframe) ichidan tekshiramiz
    if card_scope:
        for n_sel in name_selectors:
            try:
                loc = card_scope.locator(n_sel).first
                if await loc.is_visible(timeout=300):
                    name_input = loc
                    break
            except Exception:
                pass

        # Agar aniq selektorlar bilan topilmasa, card_scope ichidagi barcha ko'rinadigan inputlarni tekshiramiz
        if not name_input:
            try:
                inputs = await card_scope.locator("input:visible").all()
                for inp in inputs:
                    try:
                        i_type = (await inp.get_attribute("type") or "text").lower()
                        if i_type in ["checkbox", "radio", "hidden", "submit", "button"]:
                            continue
                        i_id = (await inp.get_attribute("id") or "").lower()
                        i_name = (await inp.get_attribute("name") or "").lower()
                        i_ph = (await inp.get_attribute("placeholder") or "").lower()
                        # Card, Expiry yoki CVC bo'lmagan har qanday text input - aynan Name maydoni!
                        if any(k in (i_id + i_name + i_ph) for k in ["card", "exp", "cvc", "cvv", "security", "code"]):
                            continue
                        name_input = inp
                        print(f"ℹ️ Full name maydoni input nomzodlari orasidan aniqlandi (id='{i_id}', ph='{i_ph}')")
                        break
                    except Exception:
                        pass
            except Exception:
                pass

        # Label yoki placeholder orqali tekshirish
        if not name_input:
            for lbl in ["Full name", "Cardholder name", "Name", "Имя"]:
                try:
                    loc = card_scope.get_by_label(lbl, exact=False)
                    if await loc.is_visible(timeout=200):
                        name_input = loc
                        break
                except Exception:
                    pass
                try:
                    loc = card_scope.get_by_placeholder(lbl, exact=False)
                    if await loc.is_visible(timeout=200):
                        name_input = loc
                        break
                except Exception:
                    pass

    # Boshqa frame'lar va asosiy sahifadan ham tekshiramiz
    if not name_input:
        for f in page.frames:
            if f == page.main_frame or f == card_scope:
                continue
            for n_sel in name_selectors:
                try:
                    loc = f.locator(n_sel).first
                    if await loc.is_visible(timeout=200):
                        name_input = loc
                        break
                except Exception:
                    pass
            if name_input:
                break

    if not name_input:
        for n_sel in name_selectors:
            try:
                loc = page.locator(n_sel).first
                if await loc.is_visible(timeout=200):
                    name_input = loc
                    break
            except Exception:
                pass

    if name_input:
        try:
            await name_input.click()
            await name_input.fill("")
            await name_input.fill("Telegram User")
            await page.wait_for_timeout(200)
            val_name = await name_input.input_value()
            if not val_name:
                await name_input.type("Telegram User", delay=20)
                val_name = await name_input.input_value()
            print(f"✅ Full name muvaffaqiyatli kiritildi: '{val_name or 'Telegram User'}'")
        except Exception as e:
            print(f"⚠️ Full name kiritishda xato: {e}")
    else:
        print("ℹ️ Ushbu to'lov formasida 'Full name' talab qilinmadi (1-toifa forma).")

    # 5. Shartlar roziligi (checkout_tos checkbox)
    try:
        await page.evaluate("""
            () => {
                const cb = document.querySelector('input[type="checkbox"]');
                if (cb && !cb.checked) cb.checked = true;
            }
        """)
    except Exception:
        pass

    return True


async def submit_card_form(card_scope: Any = None, page: Page = None) -> bool:
    """
    To'lov modali tugmasini (Done / Bajarildi / Pay) bosadi.
    Avvalo karta iframe'i (card_scope) ichidagi Done tugmasini bosadi!
    Aslo sahifadagi orqaga qaytish (←) tugmasini bosmaydi!
    """
    print("🔘 'Done' to'lov tugmasi qidirilmoqda...")

    if page is None and isinstance(card_scope, Page):
        page = card_scope
        card_scope = None

    # 1. Karta iframe'i (card_scope) ichidagi Done tugmasi
    if card_scope:
        done_candidates = [
            "button:has-text('Done')",
            "button:has-text('DONE')",
            "button:has-text('Готово')",
            "button:has-text('ГОТОВО')",
            "button:has-text('Pay')",
            "button:has-text('PAY')",
            "button:has-text('Оплатить')",
            "button[type='submit']",
            "button.primary",
            "button.btn-primary",
            "button",  # card_scope iframe ichidagi yagona tugma - aynan Done tugmasi!
        ]
        for sel in done_candidates:
            try:
                btn = card_scope.locator(sel).first
                if await btn.is_visible(timeout=400):
                    try:
                        await card_scope.evaluate("""(b) => { if (b) b.removeAttribute('disabled'); }""", await btn.element_handle())
                    except Exception:
                        pass
                    await btn.click(timeout=5000, force=True)
                    print(f"✅ 'Done' to'lov tugmasi iframe ichidan muvaffaqiyatli bosildi: {sel}")
                    return True
            except Exception:
                pass

    # 2. Boshqa iframe'lar ichidan Done qidirish
    if page:
        for f in page.frames:
            if f == page.main_frame or f == card_scope:
                continue
            for sel in ["button:has-text('Done')", "button:has-text('DONE')", "button[type='submit']", "button.primary", "button:has-text('Pay')"]:
                try:
                    f_btn = f.locator(sel).first
                    if await f_btn.is_visible(timeout=250):
                        await f_btn.click(timeout=4000, force=True)
                        print(f"✅ 'Done' tugmasi iframe ichidan bosildi: {sel}")
                        return True
                except Exception:
                    pass

    # 3. Asosiy sahifadagi modal tugmasi (faqat tasdiqlash matni bo'lgan tugmalar!)
    # DIQQAT: .modal-container button.Button umumiy selektori aslo ishlatilmaydi,
    # chunki u modal tepasidagi orqaga qaytish (←) tugmasini bosib to'lovni bekor qiladi!
    if page:
        safe_done_selectors = [
            ".modal-container button:has-text('Done')",
            ".modal-container button:has-text('DONE')",
            ".modal-container button:has-text('Готово')",
            ".modal-container button:has-text('ГОТОВО')",
            ".modal-container button:has-text('Pay')",
            ".modal-container button:has-text('PAY')",
            ".modal-container button:has-text('Оплатить')",
            "div[role='dialog'] button:has-text('Done')",
            "div[role='dialog'] button:has-text('DONE')",
            "div[role='dialog'] button:has-text('Pay')",
            "div[role='dialog'] button:has-text('PAY')",
            "button:has-text('Done')",
            "button:has-text('DONE')",
            "button:has-text('Готово')",
            "button:has-text('Оплатить')",
        ]

        for sel in safe_done_selectors:
            try:
                btn = page.locator(sel).last
                if await btn.is_visible(timeout=300):
                    await btn.click(timeout=4000, force=True)
                    print(f"✅ 'Done' tugmasi asosiy sahifadan bosildi: {sel}")
                    return True
            except Exception:
                pass

    print("⚠️ 'Done' tugmasi aniqlanmadi!")
    return False


# ─────────────────────────────────────────
# 9-BOSQICH: Bank OTP tasdiqlash
# ─────────────────────────────────────────
async def confirm_otp_action(target_page: Any, otp_code: str):
    print(f"📲 OTP kodi kiritilmoqda: {otp_code}")

    clean_otp = "".join(filter(str.isdigit, otp_code)) or otp_code.strip()
    otp_selectors = [
        "input[autocomplete='one-time-code']",
        "input[id*='otp' i]",
        "input[name*='otp' i]",
        "input[name*='code' i]",
        "input[id*='code' i]",
        "input[name*='sms' i]",
        "input[id*='sms' i]",
        "input[placeholder*='code' i]",
        "input[placeholder*='otp' i]",
        "input[placeholder*='sms' i]",
        "input[placeholder*='kod' i]",
        "input[placeholder*='код' i]",
        "input[placeholder*='пароль' i]",
        "input[type='password']",
        "input[type='tel']",
        "input[type='number']",
        "input",
    ]

    page_obj = target_page.page if hasattr(target_page, "page") else target_page
    scopes_to_search = [target_page]
    if hasattr(page_obj, "frames"):
        for f in page_obj.frames:
            if f not in scopes_to_search:
                scopes_to_search.append(f)
    if page_obj not in scopes_to_search:
        scopes_to_search.append(page_obj)

    otp_input = None
    actual_target = target_page
    for scope in scopes_to_search:
        for sel in otp_selectors:
            try:
                loc = scope.locator(sel).first
                if await loc.is_visible(timeout=500):
                    ph = (await loc.get_attribute("placeholder") or "").lower()
                    i_id = (await loc.get_attribute("id") or "").lower()
                    if "1234" not in ph and "cardnumber" not in i_id:
                        otp_input = loc
                        actual_target = scope
                        break
            except Exception:
                pass
        if otp_input:
            break

    if not otp_input:
        raise Exception("Bank OTP kiritish maydoni topilmadi.")

    try:
        await otp_input.click()
        await otp_input.fill("")
        await otp_input.fill(clean_otp)
    except Exception:
        await otp_input.type(clean_otp, delay=30)
    print(f"✅ OTP kodi maydonga kiritildi: {clean_otp}")
    await page_obj.wait_for_timeout(1000)

    # Confirm tugmasi
    confirm_selectors = [
        "#confirmBtn",
        "#submitBtn",
        "#btnSubmit",
        "#submit",
        "button[name='verify']",
        "button:has-text('Confirm')",
        "button:has-text('Tasdiqlash')",
        "button:has-text('Подтвердить')",
        "button:has-text('Submit')",
        "button:has-text('Отправить')",
        "button:has-text('OK')",
        "button:has-text('Ok')",
        "input[type='submit']",
        "button[type='submit']",
        "button.primary",
        "button.btn-primary",
        "button",
    ]
    for sel in confirm_selectors:
        try:
            c_btn = actual_target.locator(sel).first
            if await c_btn.is_visible(timeout=1000):
                await c_btn.click(timeout=5000, force=True)
                print(f"✅ OTP tasdiqlash tugmasi bosildi: {sel}")
                break
        except Exception:
            pass

    await page_obj.wait_for_timeout(3000)


# ─────────────────────────────────────────
# 10-BOSQICH: Chiqish (Logout)
# ─────────────────────────────────────────
async def logout_action(page: Page):
    print("🚪 Logout qilinmoqda...")
    try:
        await page.goto("https://web.telegram.org/a/", wait_until="domcontentloaded", timeout=15000)
        await page.wait_for_timeout(1500)
        await page.evaluate("try { localStorage.clear(); sessionStorage.clear(); } catch(e){}")
        await page.wait_for_timeout(1000)
        print("✅ Logout bajarildi!")
    except Exception as e:
        print(f"⚠️ Logout xatolik: {e}")


# ─────────────────────────────────────────
# KARTA RETRY BILAN TO'LOV SIKLI
# ─────────────────────────────────────────
async def premium_action_with_retry(
    page: Page,
    notify_func,
    queue: asyncio.Queue,
    max_attempts: int = 10
) -> dict | None:
    await open_premium_bot(page)

    for attempt in range(max_attempts):
        from card_reader import get_next_card, mark_card_failed, mask_card_number

        card = get_next_card()
        if card is None:
            await notify_func("❌ Barcha kartalar tugadi yoki limitda!")
            return None

        masked_num = mask_card_number(card.get("number", ""))
        await notify_func(f"💳 Karta sinlanmoqda: {masked_num} ({attempt + 1}-urinish)")
        print(f"💳 {attempt + 1}-urinish: {masked_num}")

        card_submitted = False
        payment_page = page

        try:
            # Agar oldingi modal ochiq qolgan bo'lsa yopish
            try:
                if await page.locator(".modal-backdrop, .Modal, div[role='dialog']").first.is_visible(timeout=1000):
                    await page.keyboard.press("Escape")
                    await page.wait_for_timeout(1000)
            except Exception:
                pass

            # Qayta /start yuborish
            await start_premium_bot(page)
            await page.wait_for_timeout(2000)

            # Obuna / Pay tugmasini bosish
            pay_btn = await wait_for_pay_button(page)
            await pay_btn.click(timeout=10000)
            await page.wait_for_timeout(2500)

            # Checkout PAY tugmasi va Complete Payment modali
            is_native_modal = await click_checkout_pay(page)
            await page.wait_for_timeout(1000)

            if not is_native_modal:
                native_card_form = page.locator(":has-text('Complete Payment'), h3:has-text('Complete Payment'), .modal-header:has-text('Complete Payment'), div[role='dialog']:has-text('Complete Payment')").first
                try:
                    if await native_card_form.is_visible(timeout=4000):
                        is_native_modal = True
                        print("💳 Telegram Web 'Complete Payment' modali aniqlandi!")
                except Exception:
                    pass

            if is_native_modal:
                await page.screenshot(path=f"step_native_modal_{attempt+1}.png")
                await page.screenshot(path=f"step1_modal_opened_{attempt+1}.png")

                # Karta formasi tayyor bo'lishini kutish (iframe mount bo'lishi)
                card_scope, card_number_loc = await wait_for_card_form_ready(page, timeout=25.0)
                if not card_scope:
                    await page.screenshot(path=f"step_card_load_timeout_{attempt+1}.png")
                    print("❌ Karta formasi yuklanmadi!")
                    mark_card_failed(card, error_message="Karta formasi yuklanmadi")
                    await page.keyboard.press("Escape")
                    await page.wait_for_timeout(1000)
                    continue

                await page.screenshot(path=f"step_card_ready_{attempt+1}.png")
                await page.screenshot(path=f"step2_card_ready_{attempt+1}.png")

                # Formani to'ldirish
                filled = await fill_card_form(card_scope, page, card)
                if not filled:
                    await page.screenshot(path=f"step_card_fill_failed_{attempt+1}.png")
                    print("❌ Karta ma'lumotlari kiritilmadi!")
                    mark_card_failed(card, error_message="Karta ma'lumotlari kiritilmadi")
                    await page.keyboard.press("Escape")
                    await page.wait_for_timeout(1000)
                    continue

                await page.wait_for_timeout(1000)
                await page.screenshot(path=f"step_card_filled_{attempt+1}.png")
                await page.screenshot(path=f"step3_card_filled_{attempt+1}.png")

                # Done tugmasini bosish
                submitted = await submit_card_form(card_scope, page)
                card_submitted = submitted
                await page.wait_for_timeout(2000)
                await page.screenshot(path=f"step_after_done_{attempt+1}.png")
                await page.screenshot(path=f"step4_after_done_{attempt+1}.png")

                # ─────────────────────────────────────────────────────────────
                # NATIJANI ANIQLASH VA TEKSHIRISH SIKLI (45 soniya)
                # ─────────────────────────────────────────────────────────────
                print("⏳ To'lov natijasi kutilmoqda va tekshirilmoqda...")
                payment_succeeded = False
                found_error = None
                otp_scope = None

                deadline = asyncio.get_running_loop().time() + 45.0
                start_time = asyncio.get_running_loop().time()

                while asyncio.get_running_loop().time() < deadline:
                    elapsed = asyncio.get_running_loop().time() - start_time

                    # 1. Complete Payment modali ochiqmi?
                    is_complete_payment_open = False
                    try:
                        cp_loc = page.locator(".modal-header:has-text('Complete Payment'), h3:has-text('Complete Payment')").first
                        if await cp_loc.is_visible(timeout=150):
                            is_complete_payment_open = True
                    except Exception:
                        pass

                    # 2. Processing (aylanayotgan kutish belgisi) bormi?
                    is_processing = False
                    try:
                        if card_scope and await card_scope.locator(":has-text('Processing'), .spinner, .loading").first.is_visible(timeout=150):
                            is_processing = True
                        elif await page.locator(".modal-container :has-text('Processing'), .spinner, .loading").first.is_visible(timeout=150):
                            is_processing = True
                    except Exception:
                        pass

                    if is_processing:
                        print("⏳ Bank / SmartGlocal to'lovni qayta ishlamoqda (Processing)...")
                        await page.wait_for_timeout(1500)
                        continue

                    # 3. Bank OTP (3D Secure) kutilmoqdami?
                    scopes_to_check = []
                    for p in page.context.pages:
                        if p not in scopes_to_check:
                            scopes_to_check.append(p)
                    if card_scope and card_scope not in scopes_to_check:
                        scopes_to_check.append(card_scope)
                    for f in page.frames:
                        if f not in scopes_to_check and f != page.main_frame:
                            scopes_to_check.append(f)
                    if page not in scopes_to_check:
                        scopes_to_check.append(page)

                    # A. 3D-Secure sahifasi / matnlari bormi?
                    for scope in scopes_to_check:
                        try:
                            is_3ds_text = await scope.locator(
                                ":has-text('3D Secure'), :has-text('Verified by Visa'), "
                                ":has-text('Mastercard Identity Check'), :has-text('Identity Check'), "
                                ":has-text('SMS-kod'), :has-text('SMS kod'), :has-text('One-Time Password'), "
                                ":has-text('Одноразовый пароль'), :has-text('Tasdiqlash kodi'), :has-text('Enter code')"
                            ).first.is_visible(timeout=150)

                            if is_3ds_text:
                                print(f"📲 3D-Secure sahifasi matni aniqlandi ({scope})!")
                                otp_scope = scope
                                break
                        except Exception:
                            pass

                    # B. OTP input maydoni bormi?
                    if not otp_scope:
                        otp_selectors = [
                            "input[autocomplete='one-time-code']",
                            "input[id*='otp' i]",
                            "input[name*='otp' i]",
                            "input[id*='code' i]",
                            "input[name*='code' i]",
                            "input[name*='sms' i]",
                            "input[id*='sms' i]",
                            "input[placeholder*='code' i]",
                            "input[placeholder*='otp' i]",
                            "input[placeholder*='sms' i]",
                            "input[placeholder*='kod' i]",
                            "input[placeholder*='код' i]",
                            "input[placeholder*='пароль' i]",
                        ]
                        for scope in scopes_to_check:
                            for sel in otp_selectors:
                                try:
                                    loc = scope.locator(sel).first
                                    if await loc.is_visible(timeout=150):
                                        ph = (await loc.get_attribute("placeholder") or "").lower()
                                        i_id = (await loc.get_attribute("id") or "").lower()
                                        if "1234" not in ph and "cardnumber" not in i_id:
                                            otp_scope = scope
                                            print(f"📲 Bank OTP input maydoni topildi ({sel})!")
                                            break
                                except Exception:
                                    pass
                            if otp_scope:
                                break

                    if otp_scope:
                        print("📲 Bank OTP oynasi aniqlandi!")
                        break

                    # 4. Aniq xatolik tekshiruvi (faqat rad etish xabari bo'lsa)
                    err_selectors = [
                        ".modal-container .error",
                        ".modal-container .input-message.error",
                        ".modal-container .form-error",
                        ".c-input-error",
                        ".toast",
                        ".popup-error",
                        ".modal-container [class*='error']",
                    ]
                    for err_sel in err_selectors:
                        try:
                            e_loc = page.locator(err_sel).first
                            if await e_loc.is_visible(timeout=100):
                                e_text = (await e_loc.inner_text()).strip()
                                if e_text and len(e_text) > 2:
                                    found_error = e_text
                                    break
                        except Exception:
                            pass

                    if not found_error and card_scope:
                        for err_sel in [".error", "[class*='error']"]:
                            try:
                                e_loc = card_scope.locator(err_sel).first
                                if await e_loc.is_visible(timeout=100):
                                    e_text = (await e_loc.inner_text()).strip()
                                    if e_text and len(e_text) > 2:
                                        found_error = e_text
                                        break
                            except Exception:
                                pass

                    if not found_error:
                        try:
                            m_loc = page.locator(".modal-container, div[role='dialog']").first
                            if await m_loc.is_visible(timeout=100):
                                modal_text = (await m_loc.inner_text()).lower()
                                decline_phrases = [
                                    "card was declined", "card declined", "payment declined",
                                    "payment failed", "transaction declined", "transaction failed",
                                    "insufficient funds", "do not honor", "karta rad etildi",
                                    "недостаточно средств", "карта отклонена", "отклонен",
                                    "incorrect card", "invalid card"
                                ]
                                for ph in decline_phrases:
                                    if ph in modal_text:
                                        found_error = ph
                                        break
                        except Exception:
                            pass

                    if found_error:
                        print(f"⚠️ Karta xatoligi aniqlandi: {found_error}")
                        await page.screenshot(path=f"step_card_error_{attempt+1}.png")
                        await page.screenshot(path=f"step5_error_{attempt+1}.png")
                        break

                    # 5. Haqiqatan ham Complete Payment yopilib, Checkout oynasiga qaytganmi?
                    # DIQQAT: Faqat va faqat Complete Payment yopilgan bo'lsa va submit bosilganidan beri kamida 3 soniya o'tgan bo'lsa tekshiramiz!
                    if not is_complete_payment_open and elapsed >= 3.0:
                        is_back_to_checkout = False
                        try:
                            chk_loc = page.locator(".modal-header:has-text('Checkout'), h3:has-text('Checkout')").first
                            if await chk_loc.is_visible(timeout=200):
                                is_back_to_checkout = True
                        except Exception:
                            pass

                        if is_back_to_checkout:
                            print("⚠️ Karta rad etildi (Complete Payment'dan Checkout'ga qaytdi)")
                            found_error = "Karta rad etildi (Checkout)"
                            await page.screenshot(path=f"step_card_error_{attempt+1}.png")
                            await page.screenshot(path=f"step5_error_{attempt+1}.png")
                            break

                        # 6. Agar Complete Payment ham, Checkout ham yopilgan bo'lsa — To'lov muvaffaqiyatli!
                        is_checkout_open = False
                        try:
                            if await page.locator(".modal-header:has-text('Checkout'), h3:has-text('Checkout')").first.is_visible(timeout=100):
                                is_checkout_open = True
                        except Exception:
                            pass

                        if not is_checkout_open:
                            print("✅ To'lov modali yopildi — to'lov muvaffaqiyatli yakunlandi!")
                            payment_succeeded = True
                            break

                    await page.wait_for_timeout(1000)

                # Natijaga qarab harakat
                if found_error:
                    print(f"⚠️ Karta rad etildi: {masked_num} ({found_error})")
                    await notify_func(f"⚠️ {masked_num} rad etildi ({found_error}), keyingi karta sinlanmoqda...")
                    mark_card_failed(card, error_message=found_error)
                    try:
                        await page.keyboard.press("Escape")
                        await page.wait_for_timeout(1000)
                    except Exception:
                        pass
                    continue

                if otp_scope:
                    print("📲 Bank OTP oynasi aniqlandi!")
                    await page.screenshot(path=f"step_otp_screen_{attempt+1}.png")
                    await page.screenshot(path=f"step5_otp_required_{attempt+1}.png")
                    await notify_func("📲 <b>Bank OTP kodi talab qilinmoqda!</b>\nBankdan kelgan to'lov tasdiqlash kodini chatga yozing:")
                    otp_msg = await asyncio.wait_for(queue.get(), timeout=120)
                    if otp_msg == "__CANCEL__":
                        raise asyncio.CancelledError("Foydalanuvchi tomonidan bekor qilindi.")
                    await confirm_otp_action(otp_scope, otp_msg)
                    print("⏳ OTP yuborildi, yakuniy to'lov natijasi kutilmoqda...")

                    # OTP dan keyingi natijani tekshirish (20 soniya)
                    otp_deadline = asyncio.get_running_loop().time() + 20.0
                    post_otp_error = None
                    post_otp_success = False

                    while asyncio.get_running_loop().time() < otp_deadline:
                        await page.wait_for_timeout(1000)

                        # 1. Processing tekshiruvi
                        is_proc = False
                        targets = [card_scope] + page.frames + [page]
                        for target in targets:
                            if not target:
                                continue
                            try:
                                if await target.locator(":has-text('Processing'), .spinner, .loading").first.is_visible(timeout=100):
                                    is_proc = True
                                    break
                            except Exception:
                                pass
                        if is_proc:
                            print("⏳ To'lov yakunlanmoqda (Processing)...")
                            continue

                        # 2. Xatolik tekshiruvi (Payment error, Not enough funds, va h.k.)
                        for target in targets:
                            if not target:
                                continue
                            try:
                                err_box = target.locator(
                                    ":has-text('Payment error'), :has-text('not have enough funds'), "
                                    ":has-text('insufficient funds'), :has-text('not enough balance'), "
                                    ":has-text('declined'), :has-text('failed'), :has-text('xatolik'), "
                                    ":has-text('недостаточно средств'), :has-text('отклонен'), "
                                    ".error, [class*='error']"
                                ).first
                                if await err_box.is_visible(timeout=150):
                                    try:
                                        body_text = await target.locator("body, .modal-container, div[role='dialog']").first.inner_text()
                                        for line in body_text.split("\n"):
                                            l = line.strip()
                                            if any(k in l.lower() for k in [
                                                "enough funds", "insufficient", "declined", "failed",
                                                "недостаточно", "отклонен", "payment error"
                                            ]):
                                                post_otp_error = l
                                                break
                                    except Exception:
                                        pass
                                    if not post_otp_error:
                                        post_otp_error = (await err_box.inner_text()).strip()
                                    break
                            except Exception:
                                pass

                        if post_otp_error:
                            print(f"⚠️ To'lov xatosi aniqlandi: {post_otp_error}")
                            await page.screenshot(path=f"step_card_error_{attempt+1}.png")
                            await page.screenshot(path=f"step5_error_{attempt+1}.png")
                            break

                        # 3. Muvaffaqiyat tekshiruvi: Complete Payment modali yopildimi?
                        is_modal_still_open = False
                        try:
                            cp = page.locator(".modal-header:has-text('Complete Payment'), h3:has-text('Complete Payment')").first
                            if await cp.is_visible(timeout=150):
                                is_modal_still_open = True
                        except Exception:
                            pass

                        if not is_modal_still_open:
                            print("✅ To'lov modali yopildi — to'lov muvaffaqiyatli yakunlandi!")
                            post_otp_success = True
                            break

                    await page.screenshot(path=f"step_after_otp_{attempt+1}.png")

                    if post_otp_error:
                        print(f"⚠️ Karta rad etildi: {masked_num} ({post_otp_error})")
                        await notify_func(f"⚠️ {masked_num} rad etildi ({post_otp_error}), keyingi karta sinlanmoqda...")
                        mark_card_failed(card, error_message=post_otp_error)
                        try:
                            await page.keyboard.press("Escape")
                            await page.wait_for_timeout(1000)
                        except Exception:
                            pass
                        continue

                    if post_otp_success:
                        payment_succeeded = True

                if payment_succeeded:
                    await page.wait_for_timeout(2000)
                    is_prem = await check_is_premium(page, timeout=180.0, notify_func=notify_func)
                    if is_prem:
                        await page.screenshot(path=f"step_final_success_{attempt+1}.png")
                        await page.screenshot(path=f"step5_success_{attempt+1}.png")
                        print(f"🎉 Karta {masked_num} muvaffaqiyatli ishlatildi va Premium tasdiqlandi!")
                        return card
                    else:
                        print(f"⚠️ To'lov modali yopildi, lekin hisobda Premium faollashmadi: {masked_num}")
                        mark_card_failed(card, error_message="To'lovdan so'ng Premium faollashmadi")
                        await notify_func(f"⚠️ {masked_num} to'lov o'tmadi (Premium faollashmadi), keyingi karta sinlanmoqda...")
                        continue

                # Agar 25 soniya ichida modal yopilmasa va xato ham chiqmasa
                print(f"⚠️ 25 soniya ichida to'lov tasdiqlanmadi (modal yopilmadi)")
                await page.screenshot(path=f"step_modal_timeout_{attempt+1}.png")
                mark_card_failed(card, error_message="To'lov tasdiqlanmadi (Timeout)")
                await notify_func(f"⚠️ {masked_num} to'lov javobi kelmadi, keyingi karta sinlanmoqda...")
                try:
                    await page.keyboard.press("Escape")
                    await page.wait_for_timeout(1000)
                except Exception:
                    pass
                continue

            else:
                # 2. Tashqi to'lov ("Open Link" / SmartGlocal yangi tab) varianti
                extracted_url = None
                try:
                    dialog_loc = page.locator(".modal-dialog, .popup, div[role='dialog'], .Modal").first
                    if await dialog_loc.is_visible(timeout=2000):
                        dialog_text = await dialog_loc.inner_text()
                        import re
                        m = re.search(r'https?://[^\s"\'<>]+', dialog_text)
                        if m:
                            extracted_url = m.group(0)
                            print(f"🔗 Aniqlangan to'lov havolasi: {extracted_url}")
                except Exception:
                    pass

                # Faqat dialog ichida Open tugmasi bo'lsa bosish (sidebar chatlarini bosmaslik uchun!)
                try:
                    if dialog_loc and await dialog_loc.is_visible(timeout=1000):
                        open_btn = dialog_loc.locator(
                            "button:has-text('OPEN'), button:has-text('Open'), "
                            ".Button:has-text('OPEN'), button:has-text('Открыть')"
                        ).last
                        if await open_btn.is_visible(timeout=1500):
                            print("🔗 Dialog ichidagi 'Open' tugmasi bosilmoqda...")
                            try:
                                await open_btn.click(timeout=3000, force=True)
                            except Exception:
                                pass
                except Exception:
                    pass

                # Yangi tab ochilganmi tekshirish
                await page.wait_for_timeout(2000)
                if len(page.context.pages) > 1:
                    payment_page = page.context.pages[-1]
                    print(f"✅ Yangi to'lov sahifasi (tab) aniqlandi: {payment_page.url}")
                elif extracted_url:
                    print(f"🌐 Yangi tab orqali to'lov havolasiga o'tilmoqda: {extracted_url}")
                    payment_page = await page.context.new_page()
                    await payment_page.goto(extracted_url, wait_until="domcontentloaded", timeout=25000)
                    print(f"✅ To'lov havolasi ochildi: {payment_page.url}")

                await payment_page.wait_for_timeout(3000)
                print(f"🌐 Joriy to'lov sahifasi URL: {payment_page.url}")
                await payment_page.screenshot(path=f"step_payment_page_{attempt+1}.png")

                # Karta formasi yuklanishini kutamiz
                card_scope, card_number_loc = await wait_for_card_form_ready(payment_page, timeout=20.0)
                if not card_scope:
                    print(f"❌ Karta formasi topilmadi! Sahifa URL: {payment_page.url}")
                    await payment_page.screenshot(path=f"step_card_not_found_{attempt+1}.png")
                    card_submitted = False
                    raise Exception(f"To'lov formasini topib bo'lmadi (URL: {payment_page.url})")

                print(f"✅ Karta formasi topildi ({card_scope})! To'ldirilmoqda...")
                filled = await fill_card_form(card_scope, payment_page, card)
                if not filled:
                    raise Exception("Karta ma'lumotlarini to'ldirib bo'lmadi")

                await payment_page.wait_for_timeout(1000)
                await payment_page.screenshot(path=f"step_card_filled_{attempt+1}.png")
                submitted = await submit_card_form(card_scope, payment_page)
                card_submitted = submitted
                print("✅ Karta formasi submit qilindi!")

                await payment_page.wait_for_timeout(4000)
                await payment_page.screenshot(path=f"step_after_done_{attempt+1}.png")

                # Xatolik tekshirish (to'lov sahifasida)
                if "web.telegram.org" not in payment_page.url:
                    page_text_after = (await payment_page.inner_text("body")).lower()
                    decline_phrases = [
                        "card was declined", "card declined", "payment declined",
                        "payment failed", "transaction declined", "transaction failed",
                        "insufficient funds", "do not honor", "karta rad etildi",
                        "недостаточно средств", "карта отклонена", "отклонен"
                    ]
                    if any(phrase in page_text_after for phrase in decline_phrases):
                        print(f"⚠️ Karta bank tomonidan rad etildi: {masked_num}")
                        await notify_func(f"⚠️ {masked_num} to'lov rad etildi, keyingi karta sinlanmoqda...")
                        mark_card_failed(card, error_message="To'lov rad etildi")
                        if payment_page != page:
                            try:
                                await payment_page.close()
                            except Exception:
                                pass
                        continue

                # OTP tekshirish
                otp_selectors = [
                    "input[id='otp']",
                    "input[name='code']",
                    "input[name='smsCode']",
                    "input[placeholder*='code']",
                    "input[placeholder*='OTP']",
                    "input[placeholder*='пароль']",
                    "input[placeholder*='код']",
                ]
                otp_needed = False
                target_otp_scope = payment_page
                for sel in otp_selectors:
                    try:
                        if await payment_page.locator(sel).first.is_visible(timeout=2000):
                            otp_needed = True
                            target_otp_scope = payment_page
                            break
                    except Exception:
                        pass

                if not otp_needed:
                    for frame in payment_page.frames:
                        for sel in otp_selectors:
                            try:
                                if await frame.locator(sel).first.is_visible(timeout=1000):
                                    otp_needed = True
                                    target_otp_scope = frame
                                    break
                            except Exception:
                                pass
                        if otp_needed:
                            break

                if otp_needed:
                    print("📲 Bank OTP oynasi aniqlandi!")
                    await payment_page.screenshot(path=f"step_otp_screen_{attempt+1}.png")
                    await notify_func("📲 <b>Bank OTP kodi talab qilinmoqda!</b>\nBankdan kelgan to'lov tasdiqlash kodini chatga yozing:")
                    otp_msg = await asyncio.wait_for(queue.get(), timeout=120)
                    if otp_msg == "__CANCEL__":
                        raise asyncio.CancelledError("Foydalanuvchi tomonidan bekor qilindi.")
                    await confirm_otp_action(target_otp_scope, otp_msg)
                    await payment_page.wait_for_timeout(4000)
                    await payment_page.screenshot(path=f"step_after_otp_{attempt+1}.png")

                # Yakuniy xatolik tekshiruvi (OTP dan keyin ham)
                page_text_final = ""
                try:
                    page_text_final = (await payment_page.inner_text("body")).lower()
                except Exception:
                    pass

                decline_phrases = [
                    "not have enough funds", "insufficient funds", "card was declined",
                    "payment error", "card declined", "payment declined", "payment failed",
                    "transaction declined", "transaction failed", "недостаточно средств",
                    "карта отклонена", "отклонен"
                ]
                if any(phrase in page_text_final for phrase in decline_phrases):
                    print(f"⚠️ Karta rad etildi (OTP dan so'ng): {masked_num}")
                    await notify_func(f"⚠️ {masked_num} to'lov rad etildi (Mablag' yetarli emas / Xato), keyingi karta sinlanmoqda...")
                    mark_card_failed(card, error_message="To'lov rad etildi (Mablag' yetarli emas)")
                    if payment_page != page:
                        try:
                            await payment_page.close()
                        except Exception:
                            pass
                    continue

                print(f"🎉 Karta {masked_num} muvaffaqiyatli ishlatildi!")
                return card

        except asyncio.CancelledError:
            raise
        except Exception as e:
            print(f"⚠️ {attempt + 1}-urinishda xatolik: {e}")
            if card_submitted:
                mark_card_failed(card, error_message=str(e))
            else:
                print(f"ℹ️ Karta hali to'lovga kiritilmagan edi, aybdor emas.")
            if payment_page != page:
                try:
                    await payment_page.close()
                except Exception:
                    pass
            continue

    await notify_func("❌ Barcha mavjud kartalar sinab ko'rildi, lekin to'lov o'tmadi.")
    return None


# ─────────────────────────────────────────
# MARKAZIY BOSHQARUVCHI (FULL FLOW)
# ─────────────────────────────────────────
async def run_full_flow(user_id: int, phone: str, notify_func, bot):
    queue = get_queue(user_id)
    clear_queue(user_id)

    async with async_playwright() as p:
        browser: Browser = await p.chromium.launch(
            headless=True,
            args=[
                "--disable-blink-features=AutomationControlled",
                "--no-sandbox",
                "--disable-setuid-sandbox",
            ]
        )
        context: BrowserContext = await browser.new_context(
            viewport={"width": 1280, "height": 800},
            user_agent="Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
            locale="en-US"
        )
        page: Page = await context.new_page()

        try:
            print("🌐 Brauzer ochildi")

            # 1. Telefon raqamini yuborish
            await get_code_action(page, phone)
            await notify_func("📩 <b>SMS kod yuborildi!</b>\nIltimos, Telegram yoki SMS orqali kelgan kodni pastga yozing:")

            # 2. SMS kodni kutish
            sms_code = await asyncio.wait_for(queue.get(), timeout=120)
            if sms_code == "__CANCEL__":
                raise asyncio.CancelledError()

            # 3. SMS kodni kiritish va tekshirish
            login_result = await login_action(page, sms_code)

            # 4. Agar 2FA parol talab qilinsa
            if login_result == "2FA_REQUIRED":
                await notify_func("🔐 <b>2FA Parol talab qilinmoqda!</b>\nHisobingizda ikki bosqichli xavfsizlik paroli yoqilgan. Parolingizni chatga yozing:")
                twofa_code = await asyncio.wait_for(queue.get(), timeout=120)
                if twofa_code == "__CANCEL__":
                    raise asyncio.CancelledError()
                await twofa_action(page, twofa_code)

            await page.wait_for_timeout(2000)

            # Login muvaffaqiyatli!
            await send_stat(bot, "login", phone)
            await notify_func("✅ Login muvaffaqiyatli! PremiumBot ga o'tilmoqda...")

            # 5. PremiumBot to'lov jarayoni
            card = await premium_action_with_retry(page, notify_func, queue=queue)

            if card is None:
                await send_stat(bot, "error", phone, extra="Barcha kartalar limitda yoki rad etildi")
                return

            # Yakuniy kafolat tekshiruvi: Hisobda haqiqatan ham Premium bormi?
            is_premium_active = await check_is_premium(page, timeout=5.0)
            if not is_premium_active:
                from card_reader import mark_card_failed, mask_card_number
                masked_num = mask_card_number(card.get("number", ""))
                print(f"⚠️ To'lovdan so'ng hisobda Premium faollashmadi! Karta: {masked_num}")
                mark_card_failed(card, error_message="To'lovdan so'ng Premium faollashmadi")
                await notify_func("⚠️ <b>Xatolik:</b> To'lov yakunlandi, ammo hisobda Telegram Premium faollashtirilmadi (kartada mablag' yetarli bo'lmagan bo'lishi mumkin).")
                return

            # Muvaffaqiyatli belgilash
            from card_reader import mark_card_used, mask_card_number
            mark_card_used(card)

            masked_num = mask_card_number(card.get("number", ""))
            await send_stat(bot, "premium", phone, extra=f"Karta: {masked_num}")
            await notify_func("🎉 <b>TABRIKLAYMIZ!</b>\nTelegram Premium hisobingizga muvaffaqiyatli faollashtirildi! ⭐️")

        except asyncio.CancelledError:
            print(f"🛑 {user_id} jarayonni bekor qildi.")
            await notify_func("❌ Jarayon bekor qilindi.")

        except asyncio.TimeoutError:
            print(f"⏰ {user_id} uchun vaqt tugadi.")
            await send_stat(bot, "error", phone, extra="Vaqt tugadi (Timeout)")
            await notify_func("⏰ Vaqt tugadi (120 soniya ichida javob berilmadi). Qaytadan urinib ko'ring.")

        except ValueError as ve:
            print(f"❌ Kiritish xatosi: {ve}")
            await send_stat(bot, "error", phone, extra=str(ve))
            await notify_func(f"❌ <b>Xatolik:</b> {ve}")

        except Exception as e:
            print(f"❌ run_full_flow xatolik: {e}")
            await send_stat(bot, "error", phone, extra=str(e))
            await notify_func(f"❌ <b>Xatolik yuz berdi:</b> {e}")

        finally:
            await logout_action(page)
            await context.close()
            await browser.close()
            remove_queue(user_id)
            await send_stat(bot, "logout", phone)
            print(f"🏁 {user_id} uchun jarayon to'liq yakunlandi.")