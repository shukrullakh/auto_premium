# database.py
from __future__ import annotations
import os
import sqlite3
from datetime import datetime, timedelta
from typing import Optional
from dotenv import load_dotenv

load_dotenv()

DEFAULT_MAX_USES = int(os.getenv("MAX_USES_PER_CYCLE", "3"))
DEFAULT_FIRST_COOLDOWN = int(os.getenv("FIRST_COOLDOWN_DAYS", "3"))
DEFAULT_SECOND_COOLDOWN = int(os.getenv("SECOND_COOLDOWN_DAYS", "4"))


def get_db_path(db_path: Optional[str] = None) -> str:
    return db_path or os.getenv("DB_PATH", "bot_database.db")


def get_connection(db_path: Optional[str] = None) -> sqlite3.Connection:
    conn = sqlite3.connect(get_db_path(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA synchronous = NORMAL")
    return conn


def init_db(db_path: Optional[str] = None):
    """
    Ma'lumotlar bazasini va all_cards jadvalini yaratadi hamda yangi ustunlarni tekshiradi.
    """
    path = get_db_path(db_path)
    with get_connection(path) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS all_cards (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                card_number TEXT NOT NULL UNIQUE,
                expiry TEXT NOT NULL,
                cvv TEXT NOT NULL,
                is_active INTEGER NOT NULL DEFAULT 1,
                is_open_for_premium INTEGER NOT NULL DEFAULT 1,
                current_cycle_uses INTEGER NOT NULL DEFAULT 0,
                max_uses_per_cycle INTEGER NOT NULL DEFAULT 3,
                cooldown_stage INTEGER NOT NULL DEFAULT 0,
                cooldown_days INTEGER NOT NULL DEFAULT 3,
                cooldown_until DATETIME DEFAULT NULL,
                used_count INTEGER NOT NULL DEFAULT 0,
                last_used_at DATETIME DEFAULT NULL,
                failed_count INTEGER NOT NULL DEFAULT 0,
                last_failed_at DATETIME DEFAULT NULL,
                last_error TEXT DEFAULT NULL,
                note TEXT DEFAULT NULL,
                created_at DATETIME NOT NULL DEFAULT (datetime('now', 'localtime')),
                updated_at DATETIME NOT NULL DEFAULT (datetime('now', 'localtime'))
            );
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS connected_chats (
                chat_id INTEGER PRIMARY KEY,
                title TEXT NOT NULL,
                chat_type TEXT NOT NULL,
                last_message_id INTEGER NOT NULL DEFAULT 0,
                is_active INTEGER NOT NULL DEFAULT 1,
                created_at DATETIME NOT NULL DEFAULT (datetime('now', 'localtime')),
                updated_at DATETIME NOT NULL DEFAULT (datetime('now', 'localtime'))
            );
        """)

        # Migratsiya: agar jadval avval yaratilgan bo'lsa yangi ustunlarni qo'shish
        cursor = conn.execute("PRAGMA table_info(all_cards)")
        existing_cols = {row[1] for row in cursor.fetchall()}

        if "current_cycle_uses" not in existing_cols:
            conn.execute("ALTER TABLE all_cards ADD COLUMN current_cycle_uses INTEGER NOT NULL DEFAULT 0")
        if "max_uses_per_cycle" not in existing_cols:
            conn.execute("ALTER TABLE all_cards ADD COLUMN max_uses_per_cycle INTEGER NOT NULL DEFAULT 3")
        if "cooldown_stage" not in existing_cols:
            conn.execute("ALTER TABLE all_cards ADD COLUMN cooldown_stage INTEGER NOT NULL DEFAULT 0")

        # Mavjud kartalarni 3 ta premium limitiga o'tkazish
        conn.execute("UPDATE all_cards SET max_uses_per_cycle = 3 WHERE max_uses_per_cycle = 2")

        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_all_cards_availability
            ON all_cards (is_active, is_open_for_premium, cooldown_until);
        """)
        conn.commit()


def refresh_cooldowns(db_path: Optional[str] = None) -> int:
    """
    Vaqti o'tgan cooldown (limit) lardagi kartalarni
    avtomatik tarzda qayta premium uchun ochiq (is_open_for_premium = 1) holatiga o'tkazadi.
    Eslatma: cooldown_stage saqlanib qoladi, toki keyingi sinovda karta ishlasa 0 bo'ladi,
    agar ishlamasa (chiqmagan bo'lsa) keyingi 4 kunlik cooldown ga tushadi.
    """
    path = get_db_path(db_path)
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with get_connection(path) as conn:
        cursor = conn.execute("""
            UPDATE all_cards
            SET is_open_for_premium = 1,
                cooldown_until = NULL,
                updated_at = ?
            WHERE is_active = 1
              AND is_open_for_premium = 0
              AND cooldown_until IS NOT NULL
              AND cooldown_until <= ?
        """, (now_str, now_str))
        conn.commit()
        return cursor.rowcount


def card_exists(card_number: str, db_path: Optional[str] = None) -> bool:
    """
    Karta raqami ma'lumotlar bazasida mavjudligini tekshiradi (dublikatdan qat'iy himoya).
    """
    digits = "".join(filter(str.isdigit, str(card_number)))
    if len(digits) < 16:
        return False
    path = get_db_path(db_path)
    with get_connection(path) as conn:
        row = conn.execute("SELECT id FROM all_cards WHERE card_number = ?", (digits,)).fetchone()
        return row is not None


def add_card(
    card_number: str,
    expiry: str,
    cvv: str,
    max_uses_per_cycle: int = DEFAULT_MAX_USES,
    note: Optional[str] = None,
    db_path: Optional[str] = None
) -> bool:
    """
    Yangi kartani bazaga qo'shish.
    Barcha yangi qo'shilgan kartalar avval boshdan premium uchun OCHIQ bo'ladi:
    is_open_for_premium = 1, current_cycle_uses = 0, cooldown_stage = 0.
    Agar karta allaqachon mavjud bo'lsa (dublikat), QO'SHILMAYDI (False qaytaradi).
    """
    path = get_db_path(db_path)
    card_number = "".join(filter(str.isdigit, card_number))
    cvv = "".join(filter(str.isdigit, cvv))
    expiry = expiry.strip()

    if len(card_number) < 16 or len(cvv) < 3:
        return False

    if card_exists(card_number, db_path=path):
        return False

    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with get_connection(path) as conn:
        try:
            conn.execute("""
                INSERT INTO all_cards (
                    card_number, expiry, cvv, is_active, is_open_for_premium,
                    current_cycle_uses, max_uses_per_cycle, cooldown_stage,
                    cooldown_days, created_at, updated_at, note
                ) VALUES (?, ?, ?, 1, 1, 0, ?, 0, 3, ?, ?, ?)
            """, (card_number, expiry, cvv, max_uses_per_cycle, now_str, now_str, note))
            conn.commit()
            return True
        except sqlite3.IntegrityError:
            return False


def add_cards_bulk(
    cards: list[dict],
    default_max_uses: int = DEFAULT_MAX_USES,
    db_path: Optional[str] = None
) -> dict:
    """
    Ko'plab kartalarni bir vaqtda qo'shish (dublikatlarni qat'iy tekshiradi).
    Barcha yangi kartalar avtomatik ravishda premium uchun ochiq qilib qo'shiladi.
    Dublikat kartalar aslo qayta qo'shilmaydi.
    """
    path = get_db_path(db_path)
    added = 0
    skipped = 0
    added_cards = []
    skipped_cards = []
    seen_in_batch = set()

    for card in cards:
        num = "".join(filter(str.isdigit, card.get("number") or card.get("card_number") or ""))
        exp = (card.get("expiry") or "").strip()
        cvv = "".join(filter(str.isdigit, card.get("cvv") or ""))
        max_uses = card.get("max_uses_per_cycle", default_max_uses)
        note = card.get("note")

        if not num or len(num) < 16 or len(cvv) < 3:
            skipped += 1
            skipped_cards.append(card)
            continue

        # Dublikat tekshiruvi: ham joriy partiyada, ham bazada mavjud bo'lsa qo'shilmaydi
        if num in seen_in_batch or card_exists(num, db_path=path):
            skipped += 1
            skipped_cards.append(card)
            continue

        seen_in_batch.add(num)
        if add_card(num, exp, cvv, max_uses_per_cycle=max_uses, note=note, db_path=path):
            added += 1
            added_cards.append(card)
        else:
            skipped += 1
            skipped_cards.append(card)

    return {
        "added": added,
        "skipped": skipped,
        "total": len(cards),
        "added_cards": added_cards,
        "skipped_cards": skipped_cards
    }


def get_available_cards(db_path: Optional[str] = None) -> list[dict]:
    """
    Premium olish uchun ochiq bo'lgan barcha faol kartalarni olish.
    Avval cooldown muddati tugagan kartalarni ochadi.
    Navbat saralash:
      1) Tsikli boshlangan kartalar (1/2 yoki 2/3 ishlatilgan) tsiklini yakunlash uchun birinchi olinadi.
      2) Yangi yoki eng avval ishlatilgan kartalar.
    """
    path = get_db_path(db_path)
    refresh_cooldowns(path)
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    with get_connection(path) as conn:
        cursor = conn.execute("""
            SELECT * FROM all_cards
            WHERE is_active = 1
              AND is_open_for_premium = 1
              AND (cooldown_until IS NULL OR cooldown_until <= ?)
            ORDER BY 
              current_cycle_uses DESC,
              CASE WHEN last_used_at IS NULL THEN 0 ELSE 1 END,
              last_used_at ASC,
              id ASC
        """, (now_str,))
        rows = cursor.fetchall()
        return [dict(row) for row in rows]


def get_next_available_card(exclude_ids: Optional[set] = None, db_path: Optional[str] = None) -> Optional[dict]:
    """
    Navbatdagi premium uchun ochiq kartani qaytaradi.
    exclude_ids: joriy sessiyada allaqachon tekshirilgan karta ID lari.
    """
    path = get_db_path(db_path)
    cards = get_available_cards(path)
    if exclude_ids:
        cards = [c for c in cards if c["id"] not in exclude_ids]
    return cards[0] if cards else None


def mark_card_used(
    card_identifier: int | str | dict,
    db_path: Optional[str] = None
) -> Optional[dict]:
    """
    Karta orqali muvaffaqiyatli Premium olinganda chaqiriladi.
    Mantiq:
      1) Agar karta cooldowndan endi chiqqan bo'lsa (cooldown_stage > 0), muvaffaqiyatli o'tgani sababli
         cooldown_stage = 0 ga tiklanadi.
      2) current_cycle_uses +1 oshiriladi.
      3) Agar current_cycle_uses >= max_uses_per_cycle (masalan 2 yoki 3 ta premium) bo'lsa:
         - Karta 3 kunlik cooldown ga tushadi:
           is_open_for_premium = 0
           cooldown_stage = 1
           cooldown_days = 3
           cooldown_until = now + 3 kun
           current_cycle_uses = 0
      4) Agar hali limitga yetmagan bo'lsa:
         - is_open_for_premium = 1 holatida OCHIQ qoladi (cooldown_until = NULL).
    """
    path = get_db_path(db_path)
    now = datetime.now()
    now_str = now.strftime("%Y-%m-%d %H:%M:%S")

    card_id = None
    card_num = None

    if isinstance(card_identifier, dict):
        card_id = card_identifier.get("id")
        card_num = card_identifier.get("number") or card_identifier.get("card_number")
    elif isinstance(card_identifier, int):
        card_id = card_identifier
    else:
        card_num = str(card_identifier)

    with get_connection(path) as conn:
        select_col = "id" if card_id else "card_number"
        select_val = card_id if card_id else card_num
        row = conn.execute(f"SELECT * FROM all_cards WHERE {select_col} = ?", (select_val,)).fetchone()
        if not row:
            return None

        current_uses = row["current_cycle_uses"] + 1
        max_uses = row["max_uses_per_cycle"] or DEFAULT_MAX_USES

        if current_uses >= max_uses:
            # 2 yoki 3 ta premium olindi -> 3 kunlik cooldown (1-bosqich)
            days = DEFAULT_FIRST_COOLDOWN  # 3 kun
            cooldown_until = (now + timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
            is_open = 0
            cooldown_stage = 1
            next_cycle_uses = 0
        else:
            # Hali yana premium olishi mumkin -> Karta ochiq qoladi!
            cooldown_until = None
            days = 3
            is_open = 1
            cooldown_stage = 0
            next_cycle_uses = current_uses

        conn.execute(f"""
            UPDATE all_cards
            SET is_open_for_premium = ?,
                current_cycle_uses = ?,
                cooldown_stage = ?,
                cooldown_days = ?,
                cooldown_until = ?,
                used_count = used_count + 1,
                last_used_at = ?,
                failed_count = 0,
                updated_at = ?
            WHERE {select_col} = ?
        """, (is_open, next_cycle_uses, cooldown_stage, days, cooldown_until, now_str, now_str, select_val))
        conn.commit()

        updated_row = conn.execute(f"SELECT * FROM all_cards WHERE {select_col} = ?", (select_val,)).fetchone()
        return dict(updated_row) if updated_row else None


def mark_card_failed(
    card_identifier: int | str | dict,
    error_message: Optional[str] = None,
    db_path: Optional[str] = None
) -> Optional[dict]:
    """
    Karta to'lovda xato berganda chaqiriladi.
    Mantiq:
      - Agar karta 3 kunlik cooldowndan chiqqandan so'ng sinab ko'rilganda xatolik bersa (cooldown_stage == 1):
        "3-kunlik cooldowndan chiqmadi" deb hisoblanadi va YANA 4 KUNLIK COOLDOWN (jami 7 kun) ga tushadi!
        cooldown_stage = 2
        cooldown_days = 4
        cooldown_until = now + 4 kun
        is_open_for_premium = 0
    """
    path = get_db_path(db_path)
    now = datetime.now()
    now_str = now.strftime("%Y-%m-%d %H:%M:%S")

    card_id = None
    card_num = None

    if isinstance(card_identifier, dict):
        card_id = card_identifier.get("id")
        card_num = card_identifier.get("number") or card_identifier.get("card_number")
    elif isinstance(card_identifier, int):
        card_id = card_identifier
    else:
        card_num = str(card_identifier)

    with get_connection(path) as conn:
        select_col = "id" if card_id else "card_number"
        select_val = card_id if card_id else card_num
        row = conn.execute(f"SELECT * FROM all_cards WHERE {select_col} = ?", (select_val,)).fetchone()
        if not row:
            return None

        # Agar karta 3 kunlik cooldowndan keyin sinab ko'rilib chiqa olmagan bo'lsa
        if row["cooldown_stage"] == 1:
            days = DEFAULT_SECOND_COOLDOWN  # 4 kun
            cooldown_until = (now + timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
            is_open = 0
            cooldown_stage = 2
            note_err = f"{error_message or 'Xatolik'} (3 kunlik limitdan chiqmadi, yana 4 kunga qo'yildi)"

            conn.execute(f"""
                UPDATE all_cards
                SET is_open_for_premium = ?,
                    cooldown_stage = ?,
                    cooldown_days = ?,
                    cooldown_until = ?,
                    failed_count = failed_count + 1,
                    last_failed_at = ?,
                    last_error = ?,
                    updated_at = ?
                WHERE {select_col} = ?
            """, (is_open, cooldown_stage, days, cooldown_until, now_str, note_err, now_str, select_val))
        else:
            conn.execute(f"""
                UPDATE all_cards
                SET failed_count = failed_count + 1,
                    last_failed_at = ?,
                    last_error = ?,
                    updated_at = ?
                WHERE {select_col} = ?
            """, (now_str, error_message, now_str, select_val))

        conn.commit()
        updated_row = conn.execute(f"SELECT * FROM all_cards WHERE {select_col} = ?", (select_val,)).fetchone()
        return dict(updated_row) if updated_row else None


def set_card_premium_status(
    card_id: int,
    is_open: bool,
    cooldown_days: Optional[int] = None,
    db_path: Optional[str] = None
) -> bool:
    """
    Admin tomonidan kartaning holatini qo'lda boshqarish.
    """
    path = get_db_path(db_path)
    now = datetime.now()
    now_str = now.strftime("%Y-%m-%d %H:%M:%S")

    cooldown_until = None
    stage = 0
    if not is_open:
        days = cooldown_days or 3
        cooldown_until = (now + timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
        stage = 1 if days <= 3 else 2

    with get_connection(path) as conn:
        cursor = conn.execute("""
            UPDATE all_cards
            SET is_open_for_premium = ?,
                cooldown_stage = ?,
                cooldown_until = ?,
                updated_at = ?
            WHERE id = ?
        """, (1 if is_open else 0, stage, cooldown_until, now_str, card_id))
        conn.commit()
        return cursor.rowcount > 0


def set_card_cycle_limit(card_id: int, max_uses: int, db_path: Optional[str] = None) -> bool:
    """
    Kartaning tsikl limitini o'zgartirish (masalan 2 yoki 3 ta premium).
    """
    path = get_db_path(db_path)
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with get_connection(path) as conn:
        cursor = conn.execute("""
            UPDATE all_cards
            SET max_uses_per_cycle = ?,
                updated_at = ?
            WHERE id = ?
        """, (max_uses, now_str, card_id))
        conn.commit()
        return cursor.rowcount > 0


def set_card_active(card_id: int, is_active: bool, db_path: Optional[str] = None) -> bool:
    """
    Kartani butunlay yoqish yoki o'chirish (bloklash).
    """
    path = get_db_path(db_path)
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with get_connection(path) as conn:
        cursor = conn.execute("""
            UPDATE all_cards
            SET is_active = ?,
                updated_at = ?
            WHERE id = ?
        """, (1 if is_active else 0, now_str, card_id))
        conn.commit()
        return cursor.rowcount > 0


def get_card_by_id(card_id: int, db_path: Optional[str] = None) -> Optional[dict]:
    """
    ID bo'yicha kartani olish.
    """
    path = get_db_path(db_path)
    refresh_cooldowns(path)
    with get_connection(path) as conn:
        row = conn.execute("SELECT * FROM all_cards WHERE id = ?", (card_id,)).fetchone()
        return dict(row) if row else None


def delete_card(card_id: int, db_path: Optional[str] = None) -> bool:
    """
    Kartani bazadan butunlay o'chirish.
    """
    path = get_db_path(db_path)
    with get_connection(path) as conn:
        cursor = conn.execute("DELETE FROM all_cards WHERE id = ?", (card_id,))
        conn.commit()
        return cursor.rowcount > 0


def get_card_stats(db_path: Optional[str] = None) -> dict:
    """
    Admin paneli uchun kartalar statistikasi.
    """
    path = get_db_path(db_path)
    refresh_cooldowns(path)
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    with get_connection(path) as conn:
        total = conn.execute("SELECT COUNT(*) FROM all_cards").fetchone()[0]
        active = conn.execute("SELECT COUNT(*) FROM all_cards WHERE is_active = 1").fetchone()[0]
        open_for_premium = conn.execute("""
            SELECT COUNT(*) FROM all_cards 
            WHERE is_active = 1 
              AND is_open_for_premium = 1 
              AND (cooldown_until IS NULL OR cooldown_until <= ?)
        """, (now_str,)).fetchone()[0]

        in_cooldown = conn.execute("""
            SELECT COUNT(*) FROM all_cards 
            WHERE is_active = 1 
              AND (is_open_for_premium = 0 OR cooldown_until > ?)
        """, (now_str,)).fetchone()[0]

        cooldown_stage_1 = conn.execute("""
            SELECT COUNT(*) FROM all_cards 
            WHERE is_active = 1 
              AND (is_open_for_premium = 0 OR cooldown_until > ?)
              AND cooldown_stage = 1
        """, (now_str,)).fetchone()[0]

        cooldown_stage_2 = conn.execute("""
            SELECT COUNT(*) FROM all_cards 
            WHERE is_active = 1 
              AND (is_open_for_premium = 0 OR cooldown_until > ?)
              AND cooldown_stage = 2
        """, (now_str,)).fetchone()[0]

        disabled = conn.execute("SELECT COUNT(*) FROM all_cards WHERE is_active = 0").fetchone()[0]
        total_used = conn.execute("SELECT COALESCE(SUM(used_count), 0) FROM all_cards").fetchone()[0]

        return {
            "total": total,
            "active": active,
            "open_for_premium": open_for_premium,
            "in_cooldown": in_cooldown,
            "cooldown_stage_1": cooldown_stage_1,
            "cooldown_stage_2": cooldown_stage_2,
            "disabled": disabled,
            "total_used": total_used
        }


def list_cards(
    limit: int = 50,
    offset: int = 0,
    status_filter: Optional[str] = None,
    db_path: Optional[str] = None
) -> list[dict]:
    """
    Kartalar ro'yxatini olish.
    status_filter: 'open' | 'cooldown' | 'stage1' | 'stage2' | 'disabled' | None
    """
    path = get_db_path(db_path)
    refresh_cooldowns(path)
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    query = "SELECT * FROM all_cards"
    params = []

    if status_filter == "open":
        query += " WHERE is_active = 1 AND is_open_for_premium = 1 AND (cooldown_until IS NULL OR cooldown_until <= ?)"
        params.append(now_str)
    elif status_filter == "cooldown":
        query += " WHERE is_active = 1 AND (is_open_for_premium = 0 OR cooldown_until > ?)"
        params.append(now_str)
    elif status_filter == "stage1":
        query += " WHERE is_active = 1 AND cooldown_stage = 1"
    elif status_filter == "stage2":
        query += " WHERE is_active = 1 AND cooldown_stage = 2"
    elif status_filter == "disabled":
        query += " WHERE is_active = 0"

    query += " ORDER BY id DESC LIMIT ? OFFSET ?"
    params.extend([limit, offset])

    with get_connection(path) as conn:
        cursor = conn.execute(query, params)
        return [dict(row) for row in cursor.fetchall()]


def save_connected_chat(
    chat_id: int,
    title: str,
    chat_type: str,
    last_message_id: int = 0,
    db_path: Optional[str] = None
) -> bool:
    """
    Guruh yoki kanalni ulangan chatlar ro'yxatiga qo'shish yoki yangilash.
    """
    path = get_db_path(db_path)
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with get_connection(path) as conn:
        conn.execute("""
            INSERT INTO connected_chats (chat_id, title, chat_type, last_message_id, is_active, created_at, updated_at)
            VALUES (?, ?, ?, ?, 1, ?, ?)
            ON CONFLICT(chat_id) DO UPDATE SET
                title = excluded.title,
                chat_type = excluded.chat_type,
                last_message_id = MAX(connected_chats.last_message_id, excluded.last_message_id),
                is_active = 1,
                updated_at = excluded.updated_at
        """, (chat_id, title, chat_type, last_message_id, now_str, now_str))
        conn.commit()
        return True


def update_last_message_id(chat_id: int, message_id: int, db_path: Optional[str] = None) -> bool:
    """
    Guruhdagi eng oxirgi xabar ID sini yangilash.
    """
    path = get_db_path(db_path)
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with get_connection(path) as conn:
        cursor = conn.execute("""
            UPDATE connected_chats
            SET last_message_id = MAX(last_message_id, ?),
                updated_at = ?
            WHERE chat_id = ?
        """, (message_id, now_str, chat_id))
        conn.commit()
        return cursor.rowcount > 0


def get_connected_chats(db_path: Optional[str] = None) -> list[dict]:
    """
    Ulangan barcha faol guruh va kanallar ro'yxatini olish.
    """
    path = get_db_path(db_path)
    with get_connection(path) as conn:
        rows = conn.execute("""
            SELECT * FROM connected_chats
            WHERE is_active = 1
            ORDER BY updated_at DESC
        """).fetchall()
        return [dict(r) for r in rows]


def get_latest_connected_chat(db_path: Optional[str] = None) -> Optional[dict]:
    """
    Eng oxirgi faol bo'lgan ulangan guruhni olish.
    """
    chats = get_connected_chats(db_path)
    return chats[0] if chats else None


def get_connected_chat_by_id(chat_id: int, db_path: Optional[str] = None) -> Optional[dict]:
    """
    Chat ID bo'yicha ulangan guruh/kanal ma'lumotlarini olish.
    """
    path = get_db_path(db_path)
    with get_connection(path) as conn:
        row = conn.execute("SELECT * FROM connected_chats WHERE chat_id = ?", (chat_id,)).fetchone()
        return dict(row) if row else None


def remove_connected_chat(chat_id: int, db_path: Optional[str] = None) -> bool:
    """
    Ulangan chatni o'chirish / nofaol qilish.
    """
    path = get_db_path(db_path)
    with get_connection(path) as conn:
        cursor = conn.execute("UPDATE connected_chats SET is_active = 0 WHERE chat_id = ?", (chat_id,))
        conn.commit()
        return cursor.rowcount > 0


def delete_connected_chat(chat_id: int, db_path: Optional[str] = None) -> bool:
    """
    Ulangan chatni bazadan butunlay o'chirish.
    """
    path = get_db_path(db_path)
    with get_connection(path) as conn:
        cursor = conn.execute("DELETE FROM connected_chats WHERE chat_id = ?", (chat_id,))
        conn.commit()
        return cursor.rowcount > 0


init_db()

