# playwright_module.py
import asyncio
import re
from playwright.async_api import async_playwright, Page
from stat_logger import send_stat

# ─────────────────────────────────────────
# Queue manager
# ─────────────────────────────────────────
sms_queues: dict[int, asyncio.Queue] = {}

def get_queue(user_id: int) -> asyncio.Queue:
    if user_id not in sms_queues:
        sms_queues[user_id] = asyncio.Queue()
    return sms_queues[user_id]

def remove_queue(user_id: int):
    if user_id in sms_queues:
        del sms_queues[user_id]


# ─────────────────────────────────────────
# 1-AMAL: Telefon yuborish
# ─────────────────────────────────────────
async def get_code_action(page: Page, phone_number: str):
    print(f"📲 Telefon yuborilmoqda: {phone_number}")

    try:
        await page.goto("https://web.telegram.org/a/", wait_until="domcontentloaded", timeout=30000)
        print("✅ goto bajarildi")
        await page.wait_for_timeout(5000)
        await page.screenshot(path="step1_loaded.png")
        print("✅ Sahifa yuklandi")
    except Exception as e:
        print(f"❌ goto xatolik: {e}")
        await page.screenshot(path="step1_error.png")
        raise

    try:
        await page.click("text=Log in by phone number", timeout=10000)
        await page.wait_for_timeout(2000)
        await page.screenshot(path="step2_clicked.png")
        print("✅ Login tugmasi bosildi")
    except Exception as e:
        print(f"❌ click xatolik: {e}")
        await page.screenshot(path="step2_error.png")
        raise

    try:
        await page.wait_for_selector("input[id='sign-in-phone-number']", timeout=15000)
        await page.fill("input[id='sign-in-phone-number']", phone_number)
        await page.click("button[type='submit']")
        await page.wait_for_timeout(3000)
        await page.screenshot(path="step3_phone.png")
        print("📩 SMS kod yuborildi!")
    except Exception as e:
        print(f"❌ phone input xatolik: {e}")
        await page.screenshot(path="step3_error.png")
        raise


# ─────────────────────────────────────────
# 2-AMAL: SMS kodni kiritish
# ─────────────────────────────────────────
async def login_action(page: Page, code: str):
    print(f"🔑 SMS kod kiritilmoqda: {code}")
    try:
        await page.wait_for_selector("input[id='sign-in-code']", timeout=30000)
        await page.fill("input[id='sign-in-code']", code)
        await page.wait_for_timeout(2000)
        await page.screenshot(path="step4_code.png")
        print("✅ SMS kod kiritildi!")
    except Exception as e:
        print(f"❌ SMS kod xatolik: {e}")
        await page.screenshot(path="step4_error.png")
        raise


# ─────────────────────────────────────────
# 3-AMAL: 2FA parol kiritish
# ─────────────────────────────────────────
async def twofa_action(page: Page, password: str):
    print("🔐 2FA kiritilmoqda...")
    try:
        await page.wait_for_selector("input[id='sign-in-password']", timeout=10000)
        await page.fill("input[id='sign-in-password']", password)
        await page.click("button[type='submit']")
        await page.wait_for_timeout(3000)
        await page.screenshot(path="step5_2fa.png")
        print("✅ 2FA kiritildi!")
    except Exception:
        print("ℹ️ 2FA yo'q, o'tkazib yuborildi.")


# ─────────────────────────────────────────
# PremiumBot ochish — Search orqali
# ─────────────────────────────────────────
async def open_premium_bot(page: Page):
    print("🔍 PremiumBot qidirilmoqda...")

    async def is_join_channel_page() -> bool:
        join_selectors = [
            "button:has-text('JOIN CHANNEL'):visible",
            "button:has-text('Join Channel'):visible",
            "button:has-text('ПРИСОЕДИНИТЬСЯ'):visible",
            "button:has-text('Подписаться'):visible",
            ".Button:has-text('JOIN CHANNEL'):visible",
            ".Button:has-text('Join Channel'):visible",
        ]
        for selector in join_selectors:
            try:
                if await page.locator(selector).first.is_visible(timeout=500):
                    return True
            except Exception:
                pass
        return False

    async def premium_chat_is_open() -> bool:
        if await is_join_channel_page():
            return False

        title_selectors = [
            "#MiddleColumn:has-text('Premium Bot')",
            ".middle-column:has-text('Premium Bot')",
            ".chat-info:has-text('Premium Bot')",
            ".ChatInfo:has-text('Premium Bot')",
            "header:has-text('Premium Bot')",
        ]
        action_selectors = [
            "button:has-text('START'):visible",
            "button:has-text('Start'):visible",
            "button:has-text('Boshlash'):visible",
            "button:has-text('Начать'):visible",
            "div[role='button']:has-text('START'):visible",
            "div[role='button']:has-text('Start'):visible",
            ".Button:has-text('START'):visible",
            ".Button:has-text('Start'):visible",
            "div.input-message-input:visible",
            ".input-message-input:visible",
            "[contenteditable='true']:visible",
            "div[role='textbox']:visible",
        ]

        title_found = False
        for selector in title_selectors:
            try:
                if await page.locator(selector).first.is_visible(timeout=1000):
                    title_found = True
                    break
            except Exception:
                pass

        if not title_found:
            return False

        for selector in action_selectors:
            try:
                if await page.locator(selector).first.is_visible(timeout=1000):
                    return True
            except Exception:
                pass

        # Oldin bot ishlatilgan bo'lsa Start tugmasi ko'rinmasligi mumkin.
        # Title ochilgan bo'lsa, keyingi bosqichda input/pay tugmalarini alohida tekshiramiz.
        return title_found

    async def wait_until_premium_chat_open(timeout_ms: int = 20000) -> bool:
        deadline = asyncio.get_running_loop().time() + timeout_ms / 1000
        while asyncio.get_running_loop().time() < deadline:
            if await premium_chat_is_open():
                return True
            await page.wait_for_timeout(1000)
        return False

    # Telegram Web A can open public usernames directly. This avoids search
    # getting stuck on the left-panel spinner.
    try:
        await page.goto("https://web.telegram.org/a/#@premiumbot", wait_until="domcontentloaded", timeout=30000)
        await wait_until_premium_chat_open()
        await page.screenshot(path="premiumbot_direct.png")
        if await premium_chat_is_open():
            print("✅ PremiumBot URL orqali ochildi")
            return
    except Exception as e:
        print(f"⚠️ PremiumBot URL orqali ochilmadi: {e}")

    await page.goto("https://web.telegram.org/a/", wait_until="domcontentloaded", timeout=30000)
    await page.wait_for_timeout(3000)

    # Search qutisini ochamiz
    search = page.locator("input.search-input, input[placeholder*='Search'], input[placeholder*='Поиск']")
    await search.wait_for(state="visible", timeout=15000)
    await search.click(timeout=10000)
    await page.wait_for_timeout(1000)
    await search.fill("Premium Bot")
    await page.keyboard.press("Enter")
    await page.wait_for_timeout(8000)

    # Kutamiz: search natijalari yuklansin
    await page.wait_for_selector(
        "div.ListItem-button:has-text('Premium Bot'):visible, div[role='button']:has-text('Premium Bot'):visible",
        timeout=30000,
    )
    await page.wait_for_timeout(1500)
    await page.screenshot(path="premiumbot_search.png")

    # Search natijalarini aniqlaymiz va bosamiz
    selectors = [
        "div.ListItem-button:has-text('Premium Bot')",
        "div[role='button']:has-text('Premium Bot')",
        ".search-result-contact:has-text('Premium Bot')",
        ".chatlist-chat:has-text('Premium Bot')",
    ]

    result = None
    for selector in selectors:
        locator = page.locator(selector).first
        if await locator.count() > 0 and await locator.is_visible():
            result = locator
            break

    # If still not found, search h3 headers containing the exact bot title and
    # click their clickable ancestor. Avoid "PremiumBot" channels.
    if result is None:
        hdrs = page.locator("h3:has-text('Premium Bot')")
        hdr_count = await hdrs.count()
        for i in range(hdr_count):
            hdr = hdrs.nth(i)
            parent = hdr.locator("xpath=ancestor::div[contains(@class,'ListItem-button') or @role='button'][1]")
            if await parent.count() > 0 and await parent.is_visible():
                result = parent
                break

    if result is None:
        # Save screenshot for debugging before failing
        await page.screenshot(path="premiumbot_search_debug.png")
        raise Exception("Premium Bot rasmiy bot qidiruvi natijasi topilmadi")

    await result.click(timeout=10000)
    await page.wait_for_timeout(3000)
    await page.screenshot(path="premiumbot_opened.png")

    if await is_join_channel_page():
        await page.screenshot(path="premiumbot_wrong_channel.png")
        raise Exception("PremiumBot kanal ochildi, rasmiy Premium Bot emas")

    if not await premium_chat_is_open():
        await page.screenshot(path="premiumbot_open_failed.png")
        raise Exception("Premium Bot topildi, lekin chat/start ochilmadi")

    print("✅ PremiumBot ochildi")


# ─────────────────────────────────────────
# PremiumBot ga /start yuborish
# ─────────────────────────────────────────
async def start_premium_bot(page: Page):
    print("▶️ PremiumBot ga /start yuborilmoqda...")

    start_selectors = [
        "button.bot-start",
        ".start-bot-button",
        "button:has-text('START')",
        "button:has-text('Start')",
        "button:has-text('Boshlash')",
        "button:has-text('Начать')",
        ".Button:has-text('START')",
        ".Button:has-text('Start')",
        "div[role='button']:has-text('START')",
        "div[role='button']:has-text('Start')",
        "div[role='button']:has-text('Boshlash')",
        "div[role='button']:has-text('Начать')",
    ]

    for selector in start_selectors:
        try:
            start_btn = page.locator(selector).first
            if await start_btn.is_visible(timeout=1500):
                await start_btn.click(timeout=5000)
                await page.wait_for_timeout(3000)
                await page.screenshot(path="premiumbot_start_btn.png")
                print(f"✅ Start tugmasi bosildi: {selector}")
                return
        except Exception:
            pass

    try:
        start_text = page.get_by_text(re.compile(r"^(start|boshlash|начать)$", re.I)).first
        if await start_text.is_visible(timeout=1500):
            await start_text.click(timeout=5000)
            await page.wait_for_timeout(2000)
            await page.screenshot(path="premiumbot_start_btn.png")
            print("✅ Start matni bosildi")
            return
    except Exception:
        pass

    try:
        await send_chat_command(page, "/start")
        print("✅ /start yuborildi")
    except Exception as e:
        print(f"❌ /start yuborishda xatolik: {e}")
        raise


async def get_message_input(page: Page):
    input_selectors = [
        "div.input-message-input:visible",
        ".input-message-input:visible",
        "[contenteditable='true'][role='textbox']:visible",
        "[contenteditable='true'][data-placeholder]:visible",
        "[contenteditable='true']:visible",
        "div[role='textbox']:visible",
        "textarea:visible",
    ]

    for selector in input_selectors:
        try:
            msg_input = page.locator(selector).last
            if await msg_input.is_visible(timeout=1500):
                return msg_input
        except Exception:
            pass

    await page.screenshot(path="premiumbot_input_not_found.png")
    raise Exception("Premium Bot message input topilmadi")


async def send_chat_command(page: Page, command: str):
    msg_input = await get_message_input(page)
    await msg_input.click(timeout=7000)
    await page.keyboard.press("ControlOrMeta+A")
    await page.keyboard.type(command)
    await page.keyboard.press("Enter")
    await page.wait_for_timeout(3000)
    await page.screenshot(path="premiumbot_start_sent.png")


async def get_pay_button(page: Page):
    pay_selectors = [
        ".reply-markup-button:has-text('Pay')",
        "button:has-text('Pay')",
        ".Button:has-text('Pay')",
        "div[role='button']:has-text('Pay')",
        ".reply-markup-button:has-text('₽')",
        ".reply-markup-button:has-text('$')",
        ".reply-markup-button:has-text('€')",
        ".reply-markup-button:has-text('₹')",
        ".reply-markup-button:has-text('₪')",
        ".reply-markup-button:has-text('¥')",
        ".reply-markup-button:has-text('TRY')",
        ".reply-markup-button:has-text('USD')",
        ".reply-markup-button:has-text('EUR')",
        ".reply-markup-button:has-text('RUB')",
        ".reply-markup-button:has-text('INR')",
        ".reply-markup-button:has-text('ILS')",
        ".reply-markup-button:has-text('CNY')",
        ".reply-markup-button:has-text('UZS')",
    ]

    for selector in pay_selectors:
        try:
            pay_btn = page.locator(selector).first
            if await pay_btn.is_visible(timeout=1500):
                return pay_btn
        except Exception:
            pass

    return None


async def wait_for_premium_buttons(page: Page):
    deadline = asyncio.get_running_loop().time() + 20
    while asyncio.get_running_loop().time() < deadline:
        pay_btn = await get_pay_button(page)
        if pay_btn is not None:
            break
        await page.wait_for_timeout(1000)
    else:
        await page.screenshot(path="premiumbot_buttons_not_found.png")
        raise Exception("PremiumBot Pay tugmasi chiqmadi")

    try:
        text = await pay_btn.inner_text()
        print(f"📋 Pay tugma topildi: '{text}'")
    except Exception:
        print("📋 Pay tugma topildi")

    return pay_btn


async def complete_telegram_checkout(page: Page):
    try:
        await page.wait_for_selector("text=Checkout", timeout=10000)
        await page.screenshot(path="premium_checkout.png")
    except Exception:
        return

    accept_selectors = [
        "label:has-text('I accept')",
        "text=I accept",
        "input[type='checkbox']",
        ".Checkbox",
        "[role='checkbox']",
    ]

    for selector in accept_selectors:
        try:
            accept = page.locator(selector).first
            if await accept.is_visible(timeout=1500):
                await accept.click(timeout=5000)
                break
        except Exception:
            pass

    pay_selectors = [
        "button:has-text('PAY')",
        ".Button:has-text('PAY')",
        "div[role='button']:has-text('PAY')",
        "button:has-text('Pay')",
        ".Button:has-text('Pay')",
        "div[role='button']:has-text('Pay')",
    ]

    for selector in pay_selectors:
        try:
            pay = page.locator(selector).last
            if await pay.is_visible(timeout=1500):
                await pay.click(timeout=7000)
                await page.wait_for_timeout(5000)
                await page.screenshot(path="premium_checkout_paid.png")
                print("✅ Checkout tasdiqlandi")
                return
        except Exception:
            pass

    await page.screenshot(path="premium_checkout_pay_not_found.png")
    raise Exception("Checkout PAY tugmasi bosilmadi")


async def open_payment_info_for_manual_completion(page: Page):
    await open_premium_bot(page)
    await start_premium_bot(page)
    await page.wait_for_timeout(2000)
    pay_btn = await wait_for_premium_buttons(page)

    await page.screenshot(path="premium_manual_before_pay.png")
    await pay_btn.click(timeout=10000)
    await page.wait_for_timeout(3000)
    await page.screenshot(path="premium_manual_checkout.png")
    print("✅ Pay tugmasi bosildi")

    await complete_telegram_checkout(page)

    try:
        await page.wait_for_selector("text=Payment info", timeout=15000)
        await page.screenshot(path="premium_manual_payment_info.png")
        print("✅ Payment info oynasi ochildi")
    except Exception:
        await page.screenshot(path="premium_manual_payment_info_wait.png")
        print("ℹ️ Payment info title ko'rinmadi, lekin checkoutdan keyingi oynada qoldirildi")

    return True


async def fill_first_visible(context, selectors: list[str], value: str, label: str):
    for selector in selectors:
        try:
            field = context.locator(selector).first
            if await field.is_visible(timeout=1000):
                await field.click(timeout=5000)
                await field.fill(value)
                return True
        except Exception:
            pass

    name = getattr(context, "url", "main page")
    print(f"⚠️ {label} maydoni topilmadi: {name}")
    return False


async def fill_card_form(page: Page, card: dict):
    print("💳 Karta formasi to'ldirilmoqda...")

    # Card Number — aria-label orqali
    card_input = page.locator("input[aria-label='Card Number']").first
    await card_input.wait_for(state="visible", timeout=15000)
    await card_input.click()
    await card_input.fill(card["number"])
    print(f"✅ Card number kiritildi: **** {card['number'][-4:]}")

    # MM/YY
    expiry_input = page.locator("input[aria-label='MM/YY']").first
    await expiry_input.click()
    await expiry_input.fill(card["expiry"])
    print(f"✅ Expiry kiritildi: {card['expiry']}")

    # CVC
    cvc_input = page.locator("input[aria-label='CVC']").first
    await cvc_input.click()
    await cvc_input.fill(card["cvv"])
    print(f"✅ CVC kiritildi")

    await page.screenshot(path="card_form_filled.png")
    print("✅ Karta ma'lumotlari kiritildi!")
    return page


async def submit_card_form(context):
    # "Proceed to checkout" tugmasi — disabled bo'lishi mumkin, JS bilan yoqamiz
    submit_btn = context.locator("button[type='submit']").first

    # Disabled ni olib tashlaymiz
    await context.evaluate("""
        () => {
            const btn = document.querySelector('button[type="submit"]');
            if (btn) btn.removeAttribute('disabled');
        }
    """)
    await context.wait_for_timeout(500)

    await submit_btn.click(timeout=10000)
    print("✅ Proceed to checkout bosildi")
    await context.wait_for_timeout(3000)
    await context.screenshot(path="card_form_submitted.png")

async def submit_card_form(context):
    submit_selectors = [
        "button:has-text('PROCEED TO CHECKOUT')",
        "button:has-text('Proceed to Checkout')",
        "button:has-text('proceed')",
        "button[type='submit']",
        "button:has-text('Pay')",
        "button:has-text('PAY')",
        "button:has-text('Continue')",
        "button:has-text('Submit')",
    ]

    for selector in submit_selectors:
        try:
            button = context.locator(selector).first
            if await button.is_visible(timeout=1500):
                await button.click(timeout=10000)
                print(f"✅ Submit bosildi: {selector}")
                return
        except Exception:
            pass

    raise Exception("Submit tugmasi topilmadi")

async def submit_card_form(context):
    submit_selectors = [
        "button[type='submit']",
        "button:has-text('Pay')",
        "button:has-text('PAY')",
        "button:has-text('Continue')",
        "button:has-text('Submit')",
        "button:has-text('Оплатить')",
        "button:has-text('Продолжить')",
        ".Button:has-text('Pay')",
        ".Button:has-text('PAY')",
    ]

    for selector in submit_selectors:
        try:
            button = context.locator(selector).first
            if await button.is_visible(timeout=1500):
                await button.click(timeout=10000)
                return
        except Exception:
            pass

    raise Exception("Karta submit/pay tugmasi topilmadi")


# ─────────────────────────────────────────
# 4-AMAL: PremiumBot — karta bilan to'lov
# Har bir karta uchun qayta /start bosiladi
# ─────────────────────────────────────────
async def premium_action_with_retry(page: Page, notify_func, max_attempts: int = 10) -> dict | None:
    await open_premium_bot(page)

    for attempt in range(max_attempts):
        from card_reader import get_next_card, mark_card_failed, mark_card_used
        card = get_next_card()

        if card is None:
            await notify_func("❌ Barcha kartalar tugadi yoki ishlamadi!")
            return None

        await notify_func(f"💳 Karta sinlanmoqda: **** {card['number'][-4:]} ({attempt + 1}-urinish)")
        print(f"💳 {attempt + 1}-urinish: **** {card['number'][-4:]}")

        try:
            # Har bir karta uchun — avval modal backdrop yopilganligini tekshir
            try:
                backdrop = page.locator(".modal-backdrop")
                if await backdrop.is_visible(timeout=2000):
                    await page.keyboard.press("Escape")
                    await page.wait_for_timeout(1000)
                    print("✅ Modal yopildi")
            except Exception:
                pass

            # Qayta /start
            await start_premium_bot(page)
            await page.wait_for_timeout(2000)

            # Pay tugmasini kutib bosamiz
            pay_btn = await wait_for_premium_buttons(page)
            await pay_btn.click(timeout=10000)
            await page.wait_for_timeout(2000)
            await page.screenshot(path=f"premium_{attempt+1}_checkout.png")

            # Checkbox — JS orqali to'g'ridan belgilaymiz
            checked = await page.evaluate("""
                () => {
                    const checkbox = document.querySelector('input[type="checkbox"]');
                    if (checkbox) {
                        if (!checkbox.checked) {
                            checkbox.click();
                        }
                        return checkbox.checked;
                    }
                    return false;
                }
            """)
            print(f"✅ Checkbox JS orqali: {checked}")
            await page.wait_for_timeout(1500)
            await page.screenshot(path=f"premium_{attempt+1}_checkbox.png")

            # PAY tugmasi aktiv bo'lishini kutamiz
            pay_final = page.locator("button[type='submit']:not([disabled])").first
            try:
                await pay_final.wait_for(state="visible", timeout=8000)
            except Exception:
                print("⚠️ PAY hali disabled, JS bilan bosib ko'ramiz...")
                await page.evaluate("""
                    () => {
                        const btn = document.querySelector('button[type="submit"]');
                        if (btn) btn.removeAttribute('disabled');
                    }
                """)
                await page.wait_for_timeout(500)

            await pay_final.click(timeout=10000)
            await page.wait_for_timeout(2000)
            await page.screenshot(path=f"premium_{attempt+1}_pay_clicked.png")
            print("✅ PAY bosildi")

            # "Open Link" dialog — OPEN bosamiz
            try:
                open_btn = page.locator("button:has-text('OPEN'), button:has-text('Open')").first
                if await open_btn.is_visible(timeout=5000):
                    # Yangi tab ochilishini kutamiz
                    async with page.context.expect_page() as new_page_info:
                        await open_btn.click()
                    smartglocal_page = await new_page_info.value
                    await smartglocal_page.wait_for_load_state("domcontentloaded")
                    await smartglocal_page.screenshot(path=f"premium_{attempt+1}_smartglocal.png")
                    print(f"✅ Smartglocal ochildi: {smartglocal_page.url}")
                else:
                    smartglocal_page = page
            except Exception as e:
                print(f"⚠️ Open Link xatolik: {e}")
                smartglocal_page = page

            await smartglocal_page.wait_for_timeout(2000)
            await smartglocal_page.screenshot(path=f"premium_{attempt+1}_card_page.png")

            # Karta kiritish
            card_context = await fill_card_form(smartglocal_page, card)
            await smartglocal_page.wait_for_timeout(1000)
            await submit_card_form(card_context)
            await smartglocal_page.wait_for_timeout(3000)
            await smartglocal_page.screenshot(path=f"premium_{attempt+1}_after_submit.png")

            # Xatolik tekshirish
            page_text = (await smartglocal_page.inner_text("body")).lower()
            limit_keywords = ["limit", "failed", "declined", "error", "insufficient", "reject"]

            if any(word in page_text for word in limit_keywords):
                await notify_func(f"⚠️ **** {card['number'][-4:]} ishlamadi, keyingisiga o'tilmoqda...")
                mark_card_failed(card)
                if smartglocal_page != page:
                    await smartglocal_page.close()
                continue

            print(f"✅ Karta **** {card['number'][-4:]} muvaffaqiyatli!")
            return card

        except Exception as e:
            print(f"⚠️ {attempt + 1}-urinishda xatolik: {e}")
            await page.screenshot(path=f"premium_{attempt+1}_error.png")
            mark_card_failed(card)
            continue

    await notify_func("❌ Barcha urinishlar muvaffaqiyatsiz tugadi.")
    return None


# ─────────────────────────────────────────
# 5-AMAL: To'lov SMS kodini kiritish
# ─────────────────────────────────────────
async def confirm_payment_action(page: Page, sms_code: str):
    print(f"📲 To'lov SMS kodi kiritilmoqda: {sms_code}")
    try:
        await page.wait_for_selector(
            "input[name='smsCode'], input[placeholder*='code']",
            timeout=30000
        )
        await page.fill(
            "input[name='smsCode'], input[placeholder*='code']",
            sms_code
        )
        await page.click("button[type='submit']")
        await page.wait_for_timeout(3000)
        await page.screenshot(path="step_payment_done.png")
        print("✅ To'lov tasdiqlandi!")
    except Exception as e:
        print(f"⚠️ SMS tasdiqlashda xatolik: {e}")
        await page.screenshot(path="step_payment_error.png")


# ─────────────────────────────────────────
# 6-AMAL: Logout
# ─────────────────────────────────────────
async def logout_action(page: Page):
    print("🚪 Logout qilinmoqda...")
    try:
        await page.goto("https://web.telegram.org/a/", wait_until="domcontentloaded")
        await page.wait_for_timeout(2000)
        await page.evaluate("localStorage.clear(); sessionStorage.clear();")
        await page.wait_for_timeout(1000)
        print("✅ Logout bo'ldi!")
    except Exception as e:
        print(f"⚠️ Logout xatolik: {e}")


# ─────────────────────────────────────────
# MARKAZIY BOSHQARUVCHI
# ─────────────────────────────────────────
async def run_full_flow(user_id: int, phone: str, notify_func, bot):
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        page = await browser.new_page()
        queue = get_queue(user_id)

        try:
            print("🌐 Brauzer ochildi")

            # 1. Telefon yuborish
            await get_code_action(page, phone)
            await notify_func("📩 SMS kod yuborildi. Iltimos, kodni kiriting:")

            # 2. SMS kod
            sms_code = await asyncio.wait_for(queue.get(), timeout=120)
            await login_action(page, sms_code)

            # 3. 2FA
            await notify_func("🔐 2FA parolni kiriting (yo'q bo'lsa — 'skip' yozing):")
            twofa_code = await asyncio.wait_for(queue.get(), timeout=120)
            if twofa_code.lower() != "skip":
                await twofa_action(page, twofa_code)

            await page.wait_for_timeout(3000)

            # ✅ LOGIN stat
            await send_stat(bot, "login", phone)
            await notify_func("✅ Login muvaffaqiyatli! PremiumBot ga o'tilmoqda...")

            # 4. PremiumBot — to'liq avtomatik
            card = await premium_action_with_retry(page, notify_func)

            if card is None:
                await send_stat(bot, "error", phone, extra="Barcha kartalar ishlamadi")
                return

            await notify_func("📲 To'lov SMS kodini kiriting:")

            # 5. To'lov SMS
            payment_sms = await asyncio.wait_for(queue.get(), timeout=120)
            await confirm_payment_action(page, payment_sms)

            from card_reader import mark_card_used
            mark_card_used(card)

            # ✅ PREMIUM stat
            card_tail = card.get("number", "????")[-4:]
            await send_stat(bot, "premium", phone, extra=f"Karta: **** {card_tail}")
            await notify_func("🎉 Premium muvaffaqiyatli aktivlashdi!")

        except asyncio.TimeoutError:
            await send_stat(bot, "error", phone, extra="Timeout — vaqt tugadi")
            await notify_func("⏰ Vaqt tugadi. Qaytadan urinib ko'ring.")

        except Exception as e:
            print(f"❌ run_full_flow xatolik: {e}")
            await send_stat(bot, "error", phone, extra=str(e))
            await notify_func(f"❌ Xatolik: {e}")

        finally:
            await logout_action(page)
            await browser.close()
            remove_queue(user_id)
            await send_stat(bot, "logout", phone)
            print(f"🏁 {user_id} uchun jarayon tugadi.")