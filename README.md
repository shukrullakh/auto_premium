# auto_premium

Playwright va SQLite asosida ishlaydigan avtomatlashtirish loyihasi.

## Tarkibi
- `main.py` — asosiy ishga tushirish fayli
- `playwright_module.py` — brauzer avtomatizatsiyasi
- `card_reader.py` — karta/ma'lumot o'qish moduli
- `database.py` / `db_manager.py` — baza bilan ishlash
- `stat_logger.py` — statistika va loglar
- `test_browser.py` — brauzer testi
- `requirements.txt` — kutubxonalar ro'yxati

## Ishga tushirish
```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
python main.py


