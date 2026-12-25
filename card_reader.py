# card_reader.py
from __future__ import annotations
import os
import re
from typing import Optional
from aiogram import Bot
from dotenv import load_dotenv

import database

load_dotenv()

_session_attempted_card_ids: set[int] = set()


def mask_card_number(card_number: str) -> str:
    """
    Kartaning o'rtadagi 4 raqamini yashiradi (* bilan).
    Masalan: 8600123456789012 -> 8600 12** **78 9012
    """
    digits = "".join(filter(str.isdigit, str(card_number)))
    if len(digits) >= 16:
        p1 = digits[:4]
        p2 = digits[4:6] + "**"
        p3 = "**" + digits[10:12]
        p4 = digits[12:16]
        return f"{p1} {p2} {p3} {p4}"
    elif len(digits) >= 12:
        return f"{digits[:4]} **** {digits[-4:]}"
    return digits


def parse_cards(text: str, max_uses_per_cycle: int = 3, bank_name: Optional[str] = None) -> list[dict]:
    """
    Matndan karta ma'lumotlarini ajratib oladi.
    Quyidagi barcha formatlarni avtomatik taniydi:
      1) 3 qatorda (Screenshotdagi format: Raqam, keyingi qatorda Amal, keyingi qatorda CVV):
         5174 2500 2119 3164
         07/28
         014
      2) 1 qatorda bo'shliq bilan:
         4222440001389842 08/31 874 yoki 5174 2500 2119 3164 07/28 014
      3) Pipe bilan ajratilgan:
         8600123412341234 | 12/28 | 123
    """
    cards = []
    seen_numbers = set()
    lines = [l.strip() for l in text.strip().splitlines() if l.strip()]

    i = 0
    while i < len(lines):
        line = lines[i]

        # 1-format: 3 qatorda (Raqam, Expiry, CVV)
        digits_only = re.sub(r'\D', '', line)
        if len(digits_only) == 16:
            if i + 1 < len(lines):
                exp_match = re.search(r'(0[1-9]|1[0-2])[\/\-]([2-3][0-9]|[2-9][0-9]{3})', lines[i + 1])
                if exp_match and i + 2 < len(lines):
                    cvv_match = re.search(r'\b\d{3,4}\b', lines[i + 2])
                    if cvv_match:
                        if digits_only not in seen_numbers:
                            seen_numbers.add(digits_only)
                            cards.append({
                                "number": digits_only,
                                "card_number": digits_only,
                                "expiry": exp_match.group(0),
                                "cvv": cvv_match.group(0),
                                "raw": f"{line} | {lines[i + 1]} | {lines[i + 2]}",
                                "used": False,
                                "failed": False,
                                "max_uses_per_cycle": max_uses_per_cycle,
                                "note": bank_name
                            })
                        i += 3
                        continue

        # 2-format: Bir qatorda (bo'shliqlar bilan)
        exp_m = re.search(r'(0[1-9]|1[0-2])[\/\-]([2-3][0-9]|[2-9][0-9]{3})', line)
        if exp_m:
            exp_str = exp_m.group(0)
            before_exp = line[:exp_m.start()]
            after_exp = line[exp_m.end():]
            card_num = re.sub(r'\D', '', before_exp)
            cvv_m = re.search(r'\b\d{3,4}\b', after_exp)
            if len(card_num) == 16 and cvv_m:
                if card_num not in seen_numbers:
                    seen_numbers.add(card_num)
                    cards.append({
                        "number": card_num,
                        "card_number": card_num,
                        "expiry": exp_str,
                        "cvv": cvv_m.group(0),
                        "raw": line,
                        "used": False,
                        "failed": False,
                        "max_uses_per_cycle": max_uses_per_cycle,
                        "note": bank_name
                    })
                i += 1
                continue

        # 3-format: Pipe | yoki 2+ bo'shliq bilan ajratilgan
        parts = re.split(r'\s*\|\s*|\s{2,}', line)
        parts = [p.strip() for p in parts if p.strip()]
        if len(parts) >= 3:
            number = re.sub(r'\D', '', parts[0])
            expiry = parts[1].strip()
            cvv = re.sub(r'\D', '', parts[2])
            if len(number) == 16 and len(cvv) >= 3:
                if number not in seen_numbers:
                    seen_numbers.add(number)
                    cards.append({
                        "number": number,
                        "card_number": number,
                        "expiry": expiry,
                        "cvv": cvv,
                        "raw": line,
                        "used": False,
                        "failed": False,
                        "max_uses_per_cycle": max_uses_per_cycle,
                        "note": bank_name
                    })
                i += 1
                continue

        i += 1

    return cards


async def load_cards(bot: Optional[Bot] = None) -> list[dict]:
    """
    Ma'lumotlar bazasidan premium uchun ochiq bo'lgan kartalarni yuklaydi.
    Barcha yangi qo'shilgan kartalar avval boshdan ochiq bo'ladi.
    """
    global _session_attempted_card_ids
    _session_attempted_card_ids.clear()

    database.init_db()
    database.refresh_cooldowns()

    db_cards = database.get_available_cards()

    # Agar bazada kartalar hali bo'lmasa va kanaldan olish parametrlari bo'lsa
    if not db_cards and bot is not None:
        target_channel = os.getenv("TARGET_CHANNEL")
        post_id = os.getenv("POST_ID")
        admin_id = os.getenv("ADMIN_ID")

        if target_channel and post_id and admin_id:
            try:
                print("🔄 Bazada kartalar yo'q, kanaldan yuklab olinmoqda...")
                message = await bot.forward_message(
                    chat_id=int(admin_id),
                    from_chat_id=int(target_channel),
                    message_id=int(post_id),
                )
                text = message.text or message.caption or ""
                parsed = parse_cards(text)
                if parsed:
                    res = database.add_cards_bulk(parsed)
                    print(f"📥 Kanaldan bazaga {res['added']} ta karta muvaffaqiyatli import qilindi.")
                    db_cards = database.get_available_cards()
            except Exception as e:
                print(f"⚠️ Kanaldan import qilishda xatolik: {e}")

    cards_formatted = []
    for c in db_cards:
        cards_formatted.append({
            "id": c["id"],
            "number": c["card_number"],
            "card_number": c["card_number"],
            "expiry": c["expiry"],
            "cvv": c["cvv"],
            "current_cycle_uses": c.get("current_cycle_uses", 0),
            "max_uses_per_cycle": c.get("max_uses_per_cycle", 3),
            "cooldown_stage": c.get("cooldown_stage", 0),
            "is_open_for_premium": c.get("is_open_for_premium", 1),
            "cooldown_until": c.get("cooldown_until"),
            "used": False,
            "failed": False,
        })

    print(f"✅ Ma'lumotlar bazasidan {len(cards_formatted)} ta premium uchun ochiq karta yuklandi.")
    return cards_formatted


async def sync_from_channel(bot: Bot, channel_id: int | str, post_id: int, admin_id: Optional[int] = None) -> dict:
    """
    Kanal yoki guruhdagi ma'lum xabardan kartalarni o'qib olib bazaga sinxronlaydi.
    """
    admin_id = admin_id or int(os.getenv("ADMIN_ID", "0"))
    try:
        message = await bot.forward_message(
            chat_id=int(admin_id),
            from_chat_id=int(channel_id),
            message_id=int(post_id)
        )
        text = message.text or message.caption or ""
        source = message.chat.title if message.chat else None
        parsed = parse_cards(text, bank_name=source)
        if not parsed:
            return {"added": 0, "skipped": 0, "total": 0, "message": "Xabarda karta topilmadi"}
        res = database.add_cards_bulk(parsed)
        return res
    except Exception as e:
        return {"error": str(e)}


async def scan_chat_messages(
    bot: Bot,
    chat_id: int | str,
    admin_id: Optional[int] = None,
    scan_depth: int = 150
) -> dict:
    """
    Guruh yoki kanaldagi xabarlarni avtomatik skanerlaydi (Post ID so'ramaydi).
    Oxirgi xabar ID sini avtomatik aniqlaydi va barcha xabarlarni o'qib,
    kartalarni bazaga OCHIQ holatda qo'shadi.
    """
    admin_id = admin_id or int(os.getenv("ADMIN_ID", "0"))

    # 1. Guruhdagi oxirgi xabar ID sini aniqlash
    latest_id = 0
    connected = database.get_connected_chats()
    for c in connected:
        if str(c["chat_id"]) == str(chat_id):
            latest_id = c.get("last_message_id", 0)
            break

    if latest_id <= 0:
        try:
            temp = await bot.send_message(chat_id=chat_id, text="🔍 Avto-sinxronlash tekshiruvi...")
            latest_id = temp.message_id
            database.update_last_message_id(chat_id=int(chat_id), message_id=latest_id)
            await bot.delete_message(chat_id=chat_id, message_id=latest_id)
        except Exception:
            latest_id = 150

    start_id = max(1, latest_id - scan_depth)
    end_id = latest_id + 5

    scanned_count = 0
    found_cards = []
    seen_in_scan = set()
    forward_blocked = False

    for msg_id in range(start_id, end_id + 1):
        try:
            fwd = await bot.forward_message(
                chat_id=admin_id,
                from_chat_id=chat_id,
                message_id=msg_id
            )
            scanned_count += 1
            text = fwd.text or fwd.caption or ""
            source = fwd.chat.title if fwd.chat else "Guruh"

            # Admin chatini to'ldirib yubormaslik uchun vaqtinchalik xabarni darhol o'chirish
            try:
                await bot.delete_message(chat_id=admin_id, message_id=fwd.message_id)
            except Exception:
                pass

            if text:
                cards = parse_cards(text, bank_name=source)
                for c in cards:
                    c_num = "".join(filter(str.isdigit, c.get("number", "")))
                    if c_num and c_num not in seen_in_scan:
                        seen_in_scan.add(c_num)
                        found_cards.append(c)
        except Exception as e:
            err = str(e).lower()
            if "message can't be forwarded" in err or "protected" in err:
                forward_blocked = True
            continue

    if found_cards:
        res = database.add_cards_bulk(found_cards)
        return {
            "status": "success",
            "added": res["added"],
            "skipped": res["skipped"],
            "total": len(found_cards),
            "scanned": scanned_count,
            "forward_blocked": forward_blocked
        }

    if forward_blocked:
        return {
            "status": "protected",
            "added": 0,
            "skipped": 0,
            "total": 0,
            "scanned": scanned_count,
            "message": "Guruhda 'Restrict saving content' (forward taqiqlangan) bo'lishi mumkin. Lekin guruhda bot admin bo'lgani sababli, yangi yozilgan har qanday karta real-vaqtda AVTO qo'shiladi!"
        }

    return {
        "status": "empty",
        "added": 0,
        "skipped": 0,
        "total": 0,
        "scanned": scanned_count,
        "message": f"{scanned_count} ta xabar tekshirildi, lekin ularda karta topilmadi."
    }


def get_next_card() -> dict | None:
    """
    Bazadan navbatdagi premium uchun ochiq kartani oladi.
    Joriy sessiyada sinab ko'rilgan (xato bergan yoki ishlatilgan) kartalar istisno qilinadi.
    """
    global _session_attempted_card_ids
    raw_card = database.get_next_available_card(exclude_ids=_session_attempted_card_ids)
    if not raw_card:
        return None

    card = {
        "id": raw_card["id"],
        "number": raw_card["card_number"],
        "card_number": raw_card["card_number"],
        "expiry": raw_card["expiry"],
        "cvv": raw_card["cvv"],
        "current_cycle_uses": raw_card.get("current_cycle_uses", 0),
        "max_uses_per_cycle": raw_card.get("max_uses_per_cycle", 3),
        "cooldown_stage": raw_card.get("cooldown_stage", 0),
        "is_open_for_premium": raw_card.get("is_open_for_premium", 1),
        "cooldown_until": raw_card.get("cooldown_until"),
        "used": False,
        "failed": False,
    }
    return card


def mark_card_used(card: dict):
    """
    Karta bilan to'lov muvaffaqiyatli yakunlanganda chaqiriladi.
    Mantiq:
      - 2 ta yoki 3 ta premium olingandan so'ng 3 kunlik cooldown ga tushadi.
      - Agar limitga yetmagan bo'lsa (masalan 1/2), karta OCHIQ qoladi.
    """
    global _session_attempted_card_ids
    card["used"] = True
    card_id = card.get("id")
    if card_id:
        _session_attempted_card_ids.add(card_id)

    res = database.mark_card_used(card)
    if res:
        card["is_open_for_premium"] = res.get("is_open_for_premium", 0)
        card["cooldown_until"] = res.get("cooldown_until")
        card["current_cycle_uses"] = res.get("current_cycle_uses", 0)
        card["cooldown_stage"] = res.get("cooldown_stage", 0)

        tail = card["number"][-4:]
        if res.get("is_open_for_premium") == 0:
            print(f"🔒 Karta **** {tail} tsikl limitiga yetdi. 3 kunlik cooldown ga tushirildi! (Qayta ochilish: {card['cooldown_until']})")
        else:
            print(f"🟢 Karta **** {tail} muvaffaqiyatli ishlatildi ({res.get('current_cycle_uses')}/{res.get('max_uses_per_cycle', 2)}). Karta hali ham ochiq!")


def mark_card_failed(card: dict, error_message: Optional[str] = None):
    """
    Karta to'lovda xatolik berganda chaqiriladi.
    Mantiq:
      - Agar karta 3 kunlik cooldowndan chiqqandan keyin sinab ko'rilib yana xato bersa
        (3-kunlik cooldowndan chiqmasa), yana 4 kunlik cooldown ga tushadi (jami 7 kun).
    """
    global _session_attempted_card_ids
    card["failed"] = True
    card_id = card.get("id")
    if card_id:
        _session_attempted_card_ids.add(card_id)

    res = database.mark_card_failed(card, error_message=error_message)
    tail = card["number"][-4:]

    if res and res.get("cooldown_stage") == 2:
        card["cooldown_until"] = res.get("cooldown_until")
        card["is_open_for_premium"] = 0
        print(f"⏳ Karta **** {tail} 3-kunlik cooldowndan chiqmadi! Yana 4 kunlik limitga (jami 7 kun) tushirildi! (Qayta ochilish: {card['cooldown_until']})")
    else:
        print(f"⚠️ Karta **** {tail} xatolik berdi va joriy oqimdan chetlashtirildi.")


def reset_session_cache():
    """
    Yangi foydalanuvchi yoki oqim boshlanganda keshni tozalash.
    """
    global _session_attempted_card_ids
    _session_attempted_card_ids.clear()


def cards_remaining() -> int:
    """
    Bazadagi hozir premium olish uchun ochiq bo'lgan kartalar soni.
    """
    stats = database.get_card_stats()
    return stats.get("open_for_premium", 0)