# db_manager.py
"""
Adminlar uchun CLI boshqaruv paneli.
Foydalanish:
    python db_manager.py stats
    python db_manager.py list [--status open|cooldown|stage1|stage2|disabled]
    python db_manager.py add-cards "8600123412341234 | 12/28 | 123" [--cycle-limit 2]
    python db_manager.py import-file cards.txt [--cycle-limit 3]
    python db_manager.py open <card_id>
    python db_manager.py close <card_id> [--days 3]
    python db_manager.py set-limit <card_id> <2|3>
    python db_manager.py delete <card_id>
"""

import sys
import argparse
from datetime import datetime
import database
from card_reader import parse_cards, mask_card_number


def cmd_stats(args):
    stats = database.get_card_stats()
    print("=" * 50)
    print("📊 KARTALAR BAZASI STATISTIKASI")
    print("=" * 50)
    print(f"Jami kartalar:                 {stats['total']}")
    print(f"Faol kartalar:                 {stats['active']}")
    print(f"🟢 Premium uchun ochiq:        {stats['open_for_premium']}")
    print(f"⏳ Jami limitda (cooldown):     {stats['in_cooldown']}")
    print(f"   ├─ 3 kunlik (1-bosqich):    {stats['cooldown_stage_1']}")
    print(f"   └─ 4 kunlik (2-bosqich):    {stats['cooldown_stage_2']}")
    print(f"🔴 Nofaol (bloklangan):        {stats['disabled']}")
    print(f"🎉 Jami muvaffaqiyatli premium:{stats['total_used']}")
    print("=" * 50)


def cmd_list(args):
    cards = database.list_cards(limit=args.limit, status_filter=args.status)
    if not cards:
        print("ℹ️ Kartalar topilmadi.")
        return

    print("=" * 105)
    print(f"{'ID':<4} | {'Karta raqami':<24} | {'Amal':<6} | {'CVV':<4} | {'Tsikl':<7} | {'Holat':<12} | {'Limit':<20} | {'Used'}")
    print("=" * 105)

    for c in cards:
        status_label = "🟢 Ochiq" if c["is_open_for_premium"] and c["is_active"] else ("⏳ Limitda" if c["is_active"] else "🔴 Nofaol")
        cooldown = c["cooldown_until"] or "-"
        num_masked = mask_card_number(c["card_number"])
        cycle_str = f"{c['current_cycle_uses']}/{c['max_uses_per_cycle']}"
        print(f"{c['id']:<4} | {num_masked:<24} | {c['expiry']:<6} | {c['cvv']:<4} | {cycle_str:<7} | {status_label:<12} | {cooldown:<20} | {c['used_count']}")
    print("=" * 105)


def cmd_add_cards(args):
    text = args.text
    cycle_limit = args.cycle_limit
    parsed = parse_cards(text, max_uses_per_cycle=cycle_limit)

    if not parsed:
        print("❌ Matndan birorta ham to'g'ri karta topilmadi.")
        print("Format: 8600123412341234 | 12/28 | 123")
        return

    res = database.add_cards_bulk(parsed, default_max_uses=cycle_limit)
    print(f"✅ Natija: {res['added']} ta karta qo'shildi (barchasi ochiq), {res['skipped']} ta dublikat o'tkazib yuborildi.")
    print(f"🔄 Belgilangan limit: {cycle_limit} ta premiumdan so'ng 3 kunlik cooldown.")


def cmd_import_file(args):
    try:
        with open(args.file, "r", encoding="utf-8") as f:
            content = f.read()
    except Exception as e:
        print(f"❌ Faylni o'qishda xatolik: {e}")
        return

    parsed = parse_cards(content, max_uses_per_cycle=args.cycle_limit)
    if not parsed:
        print("❌ Faylda to'g'ri karta ma'lumotlari topilmadi.")
        return

    res = database.add_cards_bulk(parsed, default_max_uses=args.cycle_limit)
    print(f"✅ Fayldan import: {res['added']} ta karta qo'shildi (barchasi ochiq), {res['skipped']} ta dublikat o'tkazib yuborildi.")
    print(f"🔄 Tsikl limiti: {args.cycle_limit} ta premium.")


def print_card_details(card_id: int):
    card = database.get_card_by_id(card_id)
    if not card:
        print(f"❌ ID {card_id} bo'lgan karta topilmadi.")
        return

    status = "🟢 Ochiq" if card["is_open_for_premium"] and card["is_active"] else ("⏳ Limitda" if card["is_active"] else "🔴 Nofaol")
    cd_info = card.get("cooldown_until") or "Yo'q (Ochiq)"
    stage = f"{card.get('cooldown_stage', 0)}-bosqich ({card.get('cooldown_days', 3)} kun)" if card.get("cooldown_until") else "Oddiy"

    print("=" * 45)
    print(f"💳 Karta ma'lumotlari (ID: {card['id']})")
    print("=" * 45)
    print(f"Raqam:        {mask_card_number(card['card_number'])}")
    print(f"Amal muddati: {card['expiry']}")
    print(f"CVV:          {card['cvv']}")
    print(f"Holati:       {status}")
    print(f"Limit:        {cd_info} [{stage}]")
    print(f"Tsikl:        {card['current_cycle_uses']}/{card['max_uses_per_cycle']} ta premium")
    print(f"Jami ishlat:  {card['used_count']} marta")
    print(f"Xatolar:      {card['failed_count']} marta")
    if card.get("last_error"):
        print(f"Oxirgi xato:  {card['last_error']}")
    print("=" * 45)


def cmd_open(args):
    success = database.set_card_premium_status(args.id, is_open=True)
    if success:
        print(f"✅ ID {args.id} bo'lgan karta premium uchun ochildi (cooldown olib tashlandi).")
    else:
        print(f"❌ ID {args.id} bo'lgan karta topilmadi.")


def cmd_close(args):
    days = args.days
    success = database.set_card_premium_status(args.id, is_open=False, cooldown_days=days)
    if success:
        print(f"🔒 ID {args.id} bo'lgan karta {days} kunlik limitga (cooldown) tushirildi.")
    else:
        print(f"❌ ID {args.id} bo'lgan karta topilmadi.")


def cmd_set_limit(args):
    success = database.set_card_cycle_limit(args.id, args.limit)
    if success:
        print(f"✅ ID {args.id} bo'lgan kartaning tsikl limiti {args.limit} ta premium qilib belgilandi.")
    else:
        print(f"❌ ID {args.id} bo'lgan karta topilmadi.")


def cmd_delete(args):
    success = database.delete_card(args.id)
    if success:
        print(f"🗑 ID {args.id} bo'lgan karta bazadan o'chirildi.")
    else:
        print(f"❌ ID {args.id} bo'lgan karta topilmadi.")


def main():
    parser = argparse.ArgumentParser(description="AutoBot kartalar bazasini boshqarish")
    subparsers = parser.add_subparsers(dest="command", required=True)

    # stats
    p_stats = subparsers.add_parser("stats", help="Kartalar statistikasini ko'rish")
    p_stats.set_defaults(func=cmd_stats)

    # list
    p_list = subparsers.add_parser("list", help="Kartalar ro'yxatini ko'rish")
    p_list.add_argument("--status", choices=["open", "cooldown", "stage1", "stage2", "disabled"], default=None, help="Filtrlash")
    p_list.add_argument("--limit", type=int, default=50, help="Nechta karta ko'rsatilsin")
    p_list.set_defaults(func=cmd_list)

    # add-cards
    p_add = subparsers.add_parser("add-cards", help="Matndan kartalar qo'shish")
    p_add.add_argument("text", type=str, help="Karta matni (masalan: '8600... | 12/28 | 123')")
    p_add.add_argument("--cycle-limit", type=int, default=2, choices=[2, 3], help="Nechta premiumdan keyin cooldown (2 yoki 3)")
    p_add.set_defaults(func=cmd_add_cards)

    # import-file
    p_import = subparsers.add_parser("import-file", help="Fayldan kartalarni import qilish")
    p_import.add_argument("file", type=str, help="Fayl yo'li (masalan: cards.txt)")
    p_import.add_argument("--cycle-limit", type=int, default=2, choices=[2, 3], help="Nechta premiumdan keyin cooldown (2 yoki 3)")
    p_import.set_defaults(func=cmd_import_file)

    # open
    p_open = subparsers.add_parser("open", help="Kartani premium uchun ochish")
    p_open.add_argument("id", type=int, help="Karta ID si")
    p_open.set_defaults(func=cmd_open)

    # close
    p_close = subparsers.add_parser("close", help="Kartani limitga (cooldown) tushirish")
    p_close.add_argument("id", type=int, help="Karta ID si")
    p_close.add_argument("--days", type=int, default=3, help="Limit muddati (kun)")
    p_close.set_defaults(func=cmd_close)

    # set-limit
    p_limit = subparsers.add_parser("set-limit", help="Kartaning tsikl limitini belgilash")
    p_limit.add_argument("id", type=int, help="Karta ID si")
    p_limit.add_argument("limit", type=int, choices=[2, 3], help="Tsikl limiti (2 yoki 3)")
    p_limit.set_defaults(func=cmd_set_limit)

    # show
    p_show = subparsers.add_parser("show", help="Karta haqida to'liq ma'lumot")
    p_show.add_argument("id", type=int, help="Karta ID si")
    p_show.set_defaults(func=lambda args: print_card_details(args.id))

    # delete
    p_delete = subparsers.add_parser("delete", help="Kartani o'chirish")
    p_delete.add_argument("id", type=int, help="Karta ID si")
    p_delete.set_defaults(func=cmd_delete)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
