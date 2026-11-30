"""CLIC tizimi — foydalanuvchilarni ro'yxatdan o'tkazish (admin va user rollari)."""
import hashlib
import os
import re
import secrets
import smtplib
import sqlite3
from datetime import date, datetime, timedelta, timezone
from email.message import EmailMessage
from functools import wraps

from flask import (Flask, abort, flash, g, jsonify, redirect, render_template, request,
                   session, url_for)
from werkzeug.security import check_password_hash, generate_password_hash

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.environ.get("CLIC_DB", os.path.join(BASE_DIR, "clic.db"))

app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY") or secrets.token_hex(32)
# SMTP sozlanmagan bo'lsa, tiklash havolasi konsolga chiqadi va (debug rejimda) sahifada ko'rsatiladi
app.config["SHOW_RESET_LINK"] = os.environ.get("SHOW_RESET_LINK") == "1"

ROLES = ("admin", "user")
RESET_TOKEN_TTL = timedelta(minutes=30)
SAVED_MSG = "Ma'lumotlar muvaffaqiyatli saqlandi."

# Pul amallari chegaralari (so'm)
MIN_AMOUNT = 1_000
MAX_AMOUNT = 100_000_000          # bitta amal uchun
MAX_BALANCE = 1_000_000_000_000   # kartadagi eng katta summa
TX_TYPES = {"deposit": "Pul qo'shish", "withdraw": "Pul yechish"}

# ---------------------------------------------------------------- Ma'lumotlar bazasi

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    first_name  TEXT NOT NULL,
    last_name   TEXT NOT NULL,
    middle_name TEXT,
    birth_date  TEXT,
    address     TEXT,
    username    TEXT,
    card_number TEXT NOT NULL UNIQUE,
    phone       TEXT NOT NULL UNIQUE,
    email       TEXT NOT NULL UNIQUE,
    balance     REAL NOT NULL DEFAULT 0 CHECK (balance >= 0),
    password    TEXT NOT NULL,
    role        TEXT NOT NULL DEFAULT 'user' CHECK (role IN ('admin', 'user')),
    created_at  TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE TABLE IF NOT EXISTS password_resets (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    token_hash  TEXT NOT NULL UNIQUE,
    expires_at  TEXT NOT NULL,
    used        INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS transactions (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id       INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    type          TEXT NOT NULL CHECK (type IN ('deposit', 'withdraw')),
    amount        REAL NOT NULL CHECK (amount > 0),
    balance_after REAL NOT NULL CHECK (balance_after >= 0),
    note          TEXT,
    actor_id      INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at    TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE INDEX IF NOT EXISTS idx_tx_user ON transactions(user_id, id DESC);
CREATE TABLE IF NOT EXISTS api_keys (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    name         TEXT NOT NULL,
    key_prefix   TEXT NOT NULL,
    key_hash     TEXT NOT NULL UNIQUE,
    created_by   INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at   TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    last_used_at TEXT,
    revoked_at   TEXT
);
"""

# Tashqi tizimlar (API) orqali bajarilgan amallar uchun transactions'ga qo'shiladigan ustunlar
TX_NEW_COLUMNS = {"api_key_id": "INTEGER", "idempotency_key": "TEXT"}

# Eski bazaga qo'shiladigan yangi ustunlar
NEW_COLUMNS = {"middle_name": "TEXT", "birth_date": "TEXT", "address": "TEXT",
               "username": "TEXT"}


def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


@app.teardown_appcontext
def close_db(_exc):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db():
    """Jadvallarni yaratadi, eski bazani yangilaydi va admin bo'lmasa — standart admin qo'shadi."""
    db = sqlite3.connect(DB_PATH)
    db.executescript(SCHEMA)

    existing = {row[1] for row in db.execute("PRAGMA table_info(users)")}
    for col, col_type in NEW_COLUMNS.items():
        if col not in existing:
            db.execute(f"ALTER TABLE users ADD COLUMN {col} {col_type}")
    # Loginsiz eski yozuvlarga vaqtinchalik login beriladi
    for uid, role in db.execute("SELECT id, role FROM users "
                                "WHERE username IS NULL OR username = '' ORDER BY id").fetchall():
        taken = db.execute("SELECT 1 FROM users WHERE username='admin'").fetchone()
        name = "admin" if role == "admin" and not taken else f"user{uid}"
        db.execute("UPDATE users SET username=? WHERE id=?", (name, uid))
    db.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_users_username "
               "ON users(username COLLATE NOCASE)")

    tx_cols = {row[1] for row in db.execute("PRAGMA table_info(transactions)")}
    for col, col_type in TX_NEW_COLUMNS.items():
        if col not in tx_cols:
            db.execute(f"ALTER TABLE transactions ADD COLUMN {col} {col_type}")
    # Bitta kalit + bitta Idempotency-Key = faqat bitta amal (qayta yuborilsa pul ikki marta yechilmaydi)
    db.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_tx_idempotency "
               "ON transactions(api_key_id, idempotency_key) WHERE idempotency_key IS NOT NULL")

    if not db.execute("SELECT 1 FROM users WHERE role='admin'").fetchone():
        username = os.environ.get("ADMIN_USERNAME", "admin")
        email = os.environ.get("ADMIN_EMAIL", "admin@clic.uz")
        password = os.environ.get("ADMIN_PASSWORD", "admin123")
        db.execute(
            "INSERT INTO users (first_name, last_name, username, card_number, phone, email,"
            " balance, password, role) VALUES (?,?,?,?,?,?,?,?,?)",
            ("Admin", "CLIC", username, "0000000000000000", "+998000000000", email, 0,
             generate_password_hash(password), "admin"),
        )
        print(f"[CLIC] Standart admin yaratildi: login={username} parol={password}")
    db.commit()
    db.close()


# ---------------------------------------------------------------- Yordamchilar

def current_user():
    uid = session.get("user_id")
    if uid is None:
        return None
    if "user" not in g:
        g.user = get_db().execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
        if g.user is None:          # foydalanuvchi o'chirilgan bo'lsa
            session.clear()
    return g.user


@app.context_processor
def inject_globals():
    return {"me": current_user(), "csrf_token": get_csrf_token, "op_token": new_op_token,
            "TX_TYPES": TX_TYPES, "MIN_AMOUNT": MIN_AMOUNT, "MAX_AMOUNT": MAX_AMOUNT}


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if current_user() is None:
            flash("Avval tizimga kiring.", "error")
            return redirect(url_for("login"))
        return view(*args, **kwargs)
    return wrapped


def admin_required(view):
    @wraps(view)
    @login_required
    def wrapped(*args, **kwargs):
        if current_user()["role"] != "admin":
            abort(403)
        return view(*args, **kwargs)
    return wrapped


def get_csrf_token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_hex(16)
    return session["csrf"]


@app.before_request
def check_csrf():
    # API so'rovlari cookie emas, API kalit bilan tasdiqlanadi — CSRF ularga taalluqli emas
    if request.method == "POST" and not request.path.startswith("/api/"):
        if request.form.get("csrf") != session.get("csrf"):
            abort(400, "CSRF token noto'g'ri")


@app.template_filter("card")
def mask_card(number):
    """8600 **** **** 1234 ko'rinishida yashiradi."""
    n = str(number)
    return f"{n[:4]} **** **** {n[-4:]}" if len(n) == 16 else n


@app.template_filter("money")
def money(value):
    return f"{value:,.2f}".replace(",", " ") + " so'm"


# ---------------------------------------------------------------- Tekshiruv (validatsiya)
# Qoidalar static/form.js dagi brauzer tekshiruvi bilan bir xil.

NAME_RE = re.compile(r"^[A-Za-zА-Яа-яЁёЎўҚқҒғҲҳʻʼ'` -]{2,50}$")
USERNAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_.]{2,29}$")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$")
REQUIRED_MSG = "Bu maydon majburiy."


def luhn_ok(number):
    total = 0
    for i, d in enumerate(reversed(number)):
        d = int(d)
        if i % 2 == 1:
            d = d * 2 - 9 if d * 2 > 9 else d * 2
        total += d
    return total % 10 == 0


def password_error(pw):
    if len(pw) < 8:
        return "Parol kamida 8 ta belgidan iborat bo'lsin."
    if len(pw) > 128:
        return "Parol juda uzun (ko'pi bilan 128 belgi)."
    if not re.search(r"[A-Za-z]", pw) or not re.search(r"\d", pw):
        return "Parolda kamida bitta harf va bitta raqam bo'lsin."
    return None


def _name(v, label):
    return None if NAME_RE.match(v) else f"{label} 2–50 ta harfdan iborat bo'lishi kerak."


def _birth_date(v):
    try:
        d = date.fromisoformat(v)
    except ValueError:
        return "Sana noto'g'ri (YYYY-MM-DD)."
    today = date.today()
    if d > today:
        return "Tug'ilgan sana kelajakda bo'lishi mumkin emas."
    if d.year < 1900:
        return "Tug'ilgan sana noto'g'ri."
    age = today.year - d.year - ((today.month, today.day) < (d.month, d.day))
    if age < 16:
        return "Ro'yxatdan o'tish uchun yoshingiz kamida 16 bo'lishi kerak."
    return None


def _card(v):
    if len(v) != 16:
        return "Karta raqami 16 ta raqamdan iborat bo'lishi kerak."
    if not luhn_ok(v):
        return "Karta raqami noto'g'ri (nazorat raqami mos emas)."
    return None


def _balance(v):
    try:
        x = float(v)
    except ValueError:
        return "Karta summasini raqamda kiriting."
    if x < 0:
        return "Summa manfiy bo'lishi mumkin emas."
    if x > 1e12:
        return "Summa juda katta."
    if not re.fullmatch(r"\d+(\.\d{1,2})?", v):
        return "Summada ko'pi bilan 2 ta kasr raqam bo'lishi mumkin."
    return None


def _norm_phone(v):
    """"+998 (90) 123-45-67" → "+998901234567". Harf yoki boshqa belgi bo'lsa — o'zgartirmaydi
    (keyin tekshiruvdan o'tmaydi): maskani chetlab yuborilgan so'rovlar ham rad etiladi."""
    v = v.strip()
    if re.search(r"[^\d\s+()\-]", v):
        return v
    v = re.sub(r"[^\d+]", "", v)
    if re.fullmatch(r"\d{9}", v):          # faqat 9 xonali raqam (prefikssiz)
        return "+998" + v
    return "+" + v if v.startswith("998") else v


@app.template_filter("phone")
def format_phone(value):
    """+998901234567 → +998 (90) 123-45-67 (input maskasi bilan bir xil ko'rinish)."""
    m = re.fullmatch(r"\+998(\d{2})(\d{3})(\d{2})(\d{2})", str(value or ""))
    return f"+998 ({m[1]}) {m[2]}-{m[3]}-{m[4]}" if m else value


# maydon: (normallashtiruvchi, tekshiruvchi)
FIELDS = {
    "first_name":  (str.strip, lambda v: _name(v, "Ism")),
    "last_name":   (str.strip, lambda v: _name(v, "Familiya")),
    "middle_name": (str.strip, lambda v: _name(v, "Otasining ismi")),
    "birth_date":  (str.strip, _birth_date),
    "username":    (str.strip, lambda v: None if USERNAME_RE.match(v) else
                    "Login 3–30 belgi: lotin harfi bilan boshlanib, harf, raqam, _ yoki . bo'lsin."),
    "card_number": (lambda v: re.sub(r"\D", "", v), _card),
    "phone":       (_norm_phone, lambda v: None if re.fullmatch(r"\+998\d{9}", v) else
                    "Telefon raqami +998 dan keyin 9 ta raqamdan iborat bo'lishi kerak "
                    "(faqat raqamlar)."),
    "email":       (lambda v: v.strip().lower(), lambda v: None if EMAIL_RE.match(v) and len(v) <= 120
                    else "Elektron pochta manzili noto'g'ri."),
    "balance":     (lambda v: v.strip().replace(" ", "").replace(",", "."), _balance),
    "address":     (lambda v: " ".join(v.split()), lambda v: None if 5 <= len(v) <= 200 else
                    "Manzil 5–200 belgidan iborat bo'lsin."),
}

UNIQUE_FIELDS = {"username": "Bu login band.", "card_number": "Bu karta allaqachon ro'yxatdan o'tgan.",
                 "phone": "Bu telefon raqam allaqachon ro'yxatdan o'tgan.",
                 "email": "Bu pochta allaqachon ro'yxatdan o'tgan."}

REGISTER_REQUIRED = ["first_name", "last_name", "username", "card_number", "phone", "email",
                     "balance"]
REGISTER_OPTIONAL = ["middle_name", "birth_date", "address"]
PROFILE_REQUIRED = ["first_name", "last_name", "phone", "email"]
PROFILE_OPTIONAL = ["middle_name", "birth_date", "address"]


def validate(form, required, optional, exclude_id=None):
    """Majburiy va ixtiyoriy maydonlarni tekshiradi. (ma'lumot, xatolar) qaytaradi.
    Ixtiyoriy maydon bo'sh bo'lsa — None, to'ldirilgan bo'lsa — to'liq tekshiriladi."""
    data, errors = {}, {}
    for name in required + optional:
        normalize, check = FIELDS[name]
        value = normalize(form.get(name, ""))
        data[name] = value
        if not value:
            if name in required:
                errors[name] = REQUIRED_MSG
            else:
                data[name] = None
            continue
        err = check(value)
        if err:
            errors[name] = err

    db = get_db()
    for name, msg in UNIQUE_FIELDS.items():
        if name in data and name not in errors and data[name]:
            col = "username COLLATE NOCASE" if name == "username" else name
            row = db.execute(f"SELECT id FROM users WHERE {col}=?", (data[name],)).fetchone()
            if row and row["id"] != exclude_id:
                errors[name] = msg
    if "balance" in data and "balance" not in errors:
        data["balance"] = round(float(data["balance"]), 2)
    return data, errors


def validate_new_password(form, errors, field="password", confirm="password2", required=True):
    pw, pw2 = form.get(field, ""), form.get(confirm, "")
    if not pw and not pw2 and not required:
        return None
    if not pw:
        errors[field] = REQUIRED_MSG
    elif err := password_error(pw):
        errors[field] = err
    if not pw2:
        errors[confirm] = REQUIRED_MSG
    elif pw and pw != pw2:
        errors[confirm] = "Parollar mos emas."
    return pw


# ---------------------------------------------------------------- Parolni tiklash

def _hash_token(token):
    return hashlib.sha256(token.encode()).hexdigest()


def _now():
    return datetime.now(timezone.utc)


def create_reset_token(user_id):
    token = secrets.token_urlsafe(32)
    db = get_db()
    db.execute("UPDATE password_resets SET used=1 WHERE user_id=? AND used=0", (user_id,))
    db.execute("INSERT INTO password_resets (user_id, token_hash, expires_at) VALUES (?,?,?)",
               (user_id, _hash_token(token), (_now() + RESET_TOKEN_TTL).isoformat()))
    db.commit()
    return token


def find_reset(token):
    row = get_db().execute(
        "SELECT * FROM password_resets WHERE token_hash=? AND used=0",
        (_hash_token(token),)).fetchone()
    if row and datetime.fromisoformat(row["expires_at"]) > _now():
        return row
    return None


def send_reset_email(user, link):
    """SMTP_HOST sozlangan bo'lsa — xat yuboradi, aks holda havolani konsolga chiqaradi.
    Xat yuborilgan bo'lsa True qaytaradi."""
    host = os.environ.get("SMTP_HOST")
    if not host:
        print(f"[CLIC] Parolni tiklash havolasi ({user['email']}): {link}")
        return False
    msg = EmailMessage()
    msg["Subject"] = "CLIC — parolni tiklash"
    msg["From"] = os.environ.get("SMTP_FROM", os.environ.get("SMTP_USER", "noreply@clic.uz"))
    msg["To"] = user["email"]
    msg.set_content(
        f"Assalomu alaykum, {user['first_name']}!\n\n"
        f"Parolingizni tiklash uchun quyidagi havolaga o'ting (30 daqiqa amal qiladi):\n{link}\n\n"
        "Agar siz so'rov yubormagan bo'lsangiz, bu xatga e'tibor bermang.")
    with smtplib.SMTP(host, int(os.environ.get("SMTP_PORT", 587)), timeout=15) as smtp:
        smtp.starttls()
        if os.environ.get("SMTP_USER"):
            smtp.login(os.environ["SMTP_USER"], os.environ.get("SMTP_PASSWORD", ""))
        smtp.send_message(msg)
    return True


# ---------------------------------------------------------------- Pul amallari

def new_op_token():
    """Har bir pul amali formasi uchun bir martalik token — bitta amal ikki marta bajarilmasin
    (masalan, "Orqaga" bosib forma qayta yuborilsa)."""
    token = secrets.token_hex(8)
    session["ops"] = (session.get("ops", []) + [token])[-20:]
    return token


def consume_op_token(token):
    ops = session.get("ops", [])
    if token and token in ops:
        ops.remove(token)
        session["ops"] = ops
        return True
    return False


def check_amount(raw, tx_type, balance):
    """Summani tekshiradi (forma ham, API ham shu funksiyadan foydalanadi).
    (summa, xato_matni, xato_kodi) qaytaradi."""
    if not raw:
        return None, REQUIRED_MSG, "required"
    if not re.fullmatch(r"\d+(\.\d{1,2})?", raw):
        return None, "Summani musbat raqamda kiriting (ko'pi bilan 2 ta kasr).", "invalid_amount"
    amount = round(float(raw), 2)
    if amount < MIN_AMOUNT:
        return None, f"Eng kam summa — {money(MIN_AMOUNT)}.", "amount_too_small"
    if amount > MAX_AMOUNT:
        return None, f"Bitta amal uchun eng ko'p summa — {money(MAX_AMOUNT)}.", "amount_too_large"
    if tx_type == "withdraw" and amount > balance:
        return None, f"Kartada mablag' yetarli emas. Joriy balans: {money(balance)}.", \
            "insufficient_funds"
    if tx_type == "deposit" and balance + amount > MAX_BALANCE:
        return None, "Kartadagi summa ruxsat etilgan chegaradan oshib ketadi.", "balance_limit"
    return amount, None, None


def validate_transaction(form, owner, actor):
    """Pul amali formasini tekshiradi. (ma'lumot, xatolar) qaytaradi."""
    errors = {}
    tx_type = form.get("type", "")
    if tx_type not in TX_TYPES:
        errors["type"] = "Amal turini tanlang."

    raw = form.get("amount", "").strip().replace(" ", "").replace(",", ".")
    amount, err, _code = check_amount(raw, tx_type, owner["balance"])
    if err:
        errors["amount"] = err

    note = " ".join(form.get("note", "").split()) or None
    if note and len(note) > 200:
        errors["note"] = "Izoh ko'pi bilan 200 belgi bo'lsin."

    # Foydalanuvchi o'z kartasidan pul yechsa — parol bilan tasdiqlaydi (admin uchun shart emas)
    if tx_type == "withdraw" and actor["id"] == owner["id"]:
        pw = form.get("confirm_password", "")
        if not pw:
            errors["confirm_password"] = "Pul yechish uchun parolni kiriting."
        elif not check_password_hash(owner["password"], pw):
            errors["confirm_password"] = "Parol noto'g'ri."

    return {"type": tx_type, "amount": raw, "note": note or ""}, errors, amount


def apply_transaction(user_id, tx_type, amount, note, actor_id, api_key_id=None,
                      idempotency_key=None):
    """Balansni atomik o'zgartiradi va tarixga yozadi.
    (yangi_balans, amal_id) yoki balans yetmasa (None, None) qaytaradi.
    Idempotency-Key takrorlansa sqlite3.IntegrityError ko'tariladi (balans o'zgarmaydi)."""
    db = get_db()
    if db.in_transaction:
        db.commit()
    db.execute("BEGIN IMMEDIATE")   # parallel so'rovlar bir-birini kutadi
    try:
        result = apply_transaction_locked(db, user_id, tx_type, amount, note, actor_id,
                                          api_key_id, idempotency_key)
        if result[0] is None:
            db.rollback()
        else:
            db.commit()
        return result
    except Exception:
        db.rollback()
        raise


def apply_transaction_locked(db, user_id, tx_type, amount, note, actor_id, api_key_id=None,
                             idempotency_key=None):
    """Qulf ichida bajariladigan qism: chaqiruvchi BEGIN IMMEDIATE qilgan, commit/rollback ham
    uning zimmasida. (yangi_balans, amal_id) yoki balans yetmasa (None, None) qaytaradi."""
    if tx_type == "withdraw":
        cur = db.execute("UPDATE users SET balance = ROUND(balance - ?, 2) "
                         "WHERE id=? AND balance >= ?", (amount, user_id, amount))
    else:
        cur = db.execute("UPDATE users SET balance = ROUND(balance + ?, 2) "
                         "WHERE id=? AND balance + ? <= ?",
                         (amount, user_id, amount, MAX_BALANCE))
    if cur.rowcount != 1:       # shu orada balans o'zgargan bo'lsa
        return None, None
    new_balance = db.execute("SELECT balance FROM users WHERE id=?", (user_id,)).fetchone()[0]
    cur = db.execute(
        "INSERT INTO transactions (user_id, type, amount, balance_after, note, actor_id,"
        " api_key_id, idempotency_key) VALUES (?,?,?,?,?,?,?,?)",
        (user_id, tx_type, amount, new_balance, note, actor_id, api_key_id, idempotency_key))
    return new_balance, cur.lastrowid


def get_history(user_id, limit=50):
    return get_db().execute(
        "SELECT t.*, a.username AS actor_username, a.role AS actor_role, k.name AS api_key_name "
        "FROM transactions t LEFT JOIN users a ON a.id = t.actor_id "
        "LEFT JOIN api_keys k ON k.id = t.api_key_id "
        "WHERE t.user_id=? ORDER BY t.id DESC LIMIT ?",
        (user_id, limit)).fetchall()


def handle_transaction(owner, redirect_to, render):
    """Pul amali formasini qayta ishlaydi (user ham, admin ham shu funksiyadan foydalanadi)."""
    actor = current_user()
    if not consume_op_token(request.form.get("op")):
        flash("Bu amal allaqachon bajarilgan yoki forma eskirgan. Sahifani yangilab, qayta urining.",
              "error")
        return redirect(redirect_to)
    tx, errors, amount = validate_transaction(request.form, owner, actor)
    if errors:
        flash("Amal bajarilmadi. Belgilangan maydonlarni tekshiring.", "error")
        return render(tx, errors)
    new_balance, _tx_id = apply_transaction(owner["id"], tx["type"], amount, tx["note"] or None,
                                            actor["id"])
    if new_balance is None:
        flash("Amal bajarilmadi: balans o'zgargan. Qayta urinib ko'ring.", "error")
        return redirect(redirect_to)
    verb = "qo'shildi" if tx["type"] == "deposit" else "yechildi"
    flash(f"{SAVED_MSG} {money(amount)} {verb}. Joriy balans: {money(new_balance)}.", "success")
    return redirect(redirect_to)


# ---------------------------------------------------------------- Sahifalar

@app.route("/")
def index():
    user = current_user()
    if user is None:
        return redirect(url_for("login"))
    return redirect(url_for("admin_panel" if user["role"] == "admin" else "profile"))


@app.route("/register", methods=["GET", "POST"])
def register():
    data, errors = {}, {}
    if request.method == "POST":
        data, errors = validate(request.form, REGISTER_REQUIRED, REGISTER_OPTIONAL)
        password = validate_new_password(request.form, errors)
        if not errors:
            db = get_db()
            cur = db.execute(
                "INSERT INTO users (first_name, last_name, middle_name, birth_date, address,"
                " username, card_number, phone, email, balance, password, role)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?, 'user')",
                (data["first_name"], data["last_name"], data["middle_name"], data["birth_date"],
                 data["address"], data["username"], data["card_number"], data["phone"],
                 data["email"], data["balance"], generate_password_hash(password)),
            )
            if data["balance"] > 0:   # boshlang'ich summa tarixda ko'rinsin
                db.execute(
                    "INSERT INTO transactions (user_id, type, amount, balance_after, note, actor_id)"
                    " VALUES (?, 'deposit', ?, ?, ?, ?)",
                    (cur.lastrowid, data["balance"], data["balance"], "Boshlang'ich summa",
                     current_user()["id"] if current_user() else cur.lastrowid))
            db.commit()
            # Admin yangi foydalanuvchi qo'shsa — o'z sessiyasida qoladi
            if current_user() and current_user()["role"] == "admin":
                flash(SAVED_MSG, "success")
                return redirect(url_for("admin_panel"))
            session.clear()          # flash'dan OLDIN — aks holda xabar o'chib ketadi
            session["user_id"] = cur.lastrowid
            flash(SAVED_MSG, "success")
            return redirect(url_for("profile"))
        flash("Formada xatolar bor. Belgilangan maydonlarni tekshiring.", "error")
    return render_template("register.html", data=data, errors=errors)


@app.route("/login", methods=["GET", "POST"])
def login():
    errors, login_value = {}, ""
    if request.method == "POST":
        login_value = request.form.get("login", "").strip()
        password = request.form.get("password", "")
        if not login_value:
            errors["login"] = REQUIRED_MSG
        if not password:
            errors["password"] = REQUIRED_MSG
        if not errors:
            user = get_db().execute(
                "SELECT * FROM users WHERE username=? COLLATE NOCASE OR email=?",
                (login_value, login_value.lower())).fetchone()
            if user and check_password_hash(user["password"], password):
                session.clear()
                session["user_id"] = user["id"]
                return redirect(url_for("index"))
            flash("Login yoki parol noto'g'ri.", "error")
    return render_template("login.html", errors=errors, login_value=login_value)


@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.route("/forgot", methods=["GET", "POST"])
def forgot_password():
    errors, value = {}, ""
    if request.method == "POST":
        value = request.form.get("login", "").strip()
        if not value:
            errors["login"] = REQUIRED_MSG
        else:
            user = get_db().execute(
                "SELECT * FROM users WHERE username=? COLLATE NOCASE OR email=?",
                (value, value.lower())).fetchone()
            if user:
                link = url_for("reset_password", token=create_reset_token(user["id"]),
                               _external=True)
                try:
                    sent = send_reset_email(user, link)
                except (OSError, smtplib.SMTPException) as exc:
                    print(f"[CLIC] Xat yuborilmadi: {exc}")
                    sent = False
                if not sent and (app.debug or app.config["SHOW_RESET_LINK"]):
                    flash(f"(Test rejimi) Tiklash havolasi: {link}", "info")
            # Foydalanuvchi bor-yo'qligini oshkor qilmaslik uchun javob har doim bir xil
            flash("Agar bunday hisob mavjud bo'lsa, parolni tiklash havolasi pochtaga "
                  "yuborildi. Havola 30 daqiqa amal qiladi.", "success")
            return redirect(url_for("login"))
    return render_template("forgot.html", errors=errors, value=value)


@app.route("/reset/<token>", methods=["GET", "POST"])
def reset_password(token):
    reset = find_reset(token)
    if reset is None:
        flash("Havola yaroqsiz yoki muddati o'tgan. Qaytadan so'rov yuboring.", "error")
        return redirect(url_for("forgot_password"))
    errors = {}
    if request.method == "POST":
        password = validate_new_password(request.form, errors)
        if not errors:
            db = get_db()
            db.execute("UPDATE users SET password=? WHERE id=?",
                       (generate_password_hash(password), reset["user_id"]))
            db.execute("UPDATE password_resets SET used=1 WHERE user_id=?", (reset["user_id"],))
            db.commit()
            session.clear()
            flash("Parol yangilandi. " + SAVED_MSG + " Yangi parol bilan kiring.", "success")
            return redirect(url_for("login"))
    return render_template("reset.html", errors=errors, token=token)


@app.route("/profile")
@login_required
def profile():
    user = current_user()
    return render_template("profile.html", user=user, history=get_history(user["id"]),
                           tx={"type": request.args.get("type", "deposit")}, tx_errors={})


@app.route("/profile/transaction", methods=["POST"])
@login_required
def profile_transaction():
    user = current_user()
    return handle_transaction(
        user, url_for("profile"),
        lambda tx, errors: render_template("profile.html", user=user,
                                           history=get_history(user["id"]),
                                           tx=tx, tx_errors=errors))


@app.route("/admin/users/<int:uid>")
@admin_required
def admin_user(uid):
    user = get_db().execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    if user is None:
        abort(404)
    return render_template("admin_user.html", user=user, history=get_history(uid),
                           tx={"type": request.args.get("type", "deposit")}, tx_errors={})


@app.route("/admin/users/<int:uid>/transaction", methods=["POST"])
@admin_required
def admin_transaction(uid):
    user = get_db().execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    if user is None:
        abort(404)
    return handle_transaction(
        user, url_for("admin_user", uid=uid),
        lambda tx, errors: render_template("admin_user.html", user=user, history=get_history(uid),
                                           tx=tx, tx_errors=errors))


@app.route("/profile/edit", methods=["GET", "POST"])
@login_required
def profile_edit():
    user = current_user()
    data, errors = dict(user), {}
    if request.method == "POST":
        data, errors = validate(request.form, PROFILE_REQUIRED, PROFILE_OPTIONAL,
                                exclude_id=user["id"])
        new_pw = validate_new_password(request.form, errors, "new_password", "new_password2",
                                       required=False)
        if new_pw:
            current = request.form.get("current_password", "")
            if not current:
                errors["current_password"] = "Parolni o'zgartirish uchun joriy parolni kiriting."
            elif not check_password_hash(user["password"], current):
                errors["current_password"] = "Joriy parol noto'g'ri."
        if not errors:
            db = get_db()
            db.execute(
                "UPDATE users SET first_name=?, last_name=?, middle_name=?, birth_date=?,"
                " address=?, phone=?, email=? WHERE id=?",
                (data["first_name"], data["last_name"], data["middle_name"], data["birth_date"],
                 data["address"], data["phone"], data["email"], user["id"]))
            if new_pw:
                db.execute("UPDATE users SET password=? WHERE id=?",
                           (generate_password_hash(new_pw), user["id"]))
            db.commit()
            flash(SAVED_MSG, "success")
            return redirect(url_for("profile"))
        flash("Formada xatolar bor. Belgilangan maydonlarni tekshiring.", "error")
    return render_template("profile_edit.html", data=data, errors=errors)


@app.route("/admin")
@admin_required
def admin_panel():
    q = request.args.get("q", "").strip()
    role = request.args.get("role", "")
    sql, params = "SELECT * FROM users WHERE 1=1", []
    if q:
        like = f"%{q}%"
        sql += (" AND (first_name LIKE ? OR last_name LIKE ? OR username LIKE ? OR email LIKE ?"
                " OR phone LIKE ? OR card_number LIKE ?)")
        params += [like] * 6
    if role in ROLES:
        sql += " AND role=?"
        params.append(role)
    db = get_db()
    users = db.execute(sql + " ORDER BY id DESC", params).fetchall()
    stats = db.execute(
        "SELECT COUNT(*) total, SUM(role='admin') admins, SUM(role='user') users,"
        " COALESCE(SUM(balance),0) balance,"
        " (SELECT COALESCE(SUM(amount),0) FROM transactions WHERE type='deposit') deposits,"
        " (SELECT COALESCE(SUM(amount),0) FROM transactions WHERE type='withdraw') withdrawals"
        " FROM users").fetchone()
    return render_template("admin.html", users=users, stats=stats, q=q, role=role)


@app.route("/admin/users/<int:uid>/role", methods=["POST"])
@admin_required
def change_role(uid):
    new_role = request.form.get("role")
    if new_role not in ROLES:
        abort(400)
    if uid == current_user()["id"]:
        flash("O'z rolingizni o'zgartira olmaysiz.", "error")
    else:
        db = get_db()
        db.execute("UPDATE users SET role=? WHERE id=?", (new_role, uid))
        db.commit()
        flash("Rol yangilandi. " + SAVED_MSG, "success")
    return redirect(request.referrer or url_for("admin_panel"))


@app.route("/admin/users/<int:uid>/delete", methods=["POST"])
@admin_required
def delete_user(uid):
    if uid == current_user()["id"]:
        flash("O'zingizni o'chira olmaysiz.", "error")
    else:
        db = get_db()
        db.execute("DELETE FROM users WHERE id=?", (uid,))
        db.commit()
        flash("Foydalanuvchi o'chirildi.", "success")
    return redirect(request.referrer or url_for("admin_panel"))


# ---------------------------------------------------------------- API kalitlar (admin)

API_KEY_PREFIX = "clic_"


def hash_api_key(raw):
    return hashlib.sha256(raw.encode()).hexdigest()


@app.route("/admin/api-keys", methods=["GET", "POST"])
@admin_required
def api_keys():
    db = get_db()
    errors, data, new_key = {}, {}, None
    if request.method == "POST":
        if not consume_op_token(request.form.get("op")):
            flash("Forma eskirgan yoki allaqachon yuborilgan. Qayta urining.", "error")
            return redirect(url_for("api_keys"))
        name = " ".join(request.form.get("name", "").split())
        data = {"name": name}
        if not name:
            errors["name"] = REQUIRED_MSG
        elif not 3 <= len(name) <= 50:
            errors["name"] = "Nomi 3–50 belgidan iborat bo'lsin."
        if not errors:
            new_key = API_KEY_PREFIX + secrets.token_urlsafe(32)
            db.execute("INSERT INTO api_keys (name, key_prefix, key_hash, created_by) VALUES (?,?,?,?)",
                       (name, new_key[:12], hash_api_key(new_key), current_user()["id"]))
            db.commit()
            data = {}
            flash(SAVED_MSG + " API kalit yaratildi — uni hozir nusxalab oling, "
                  "keyin qayta ko'rsatilmaydi.", "success")
        else:
            flash("Formada xatolar bor. Belgilangan maydonlarni tekshiring.", "error")
    keys = db.execute(
        "SELECT k.*, u.username AS creator, "
        " (SELECT COUNT(*) FROM transactions t WHERE t.api_key_id = k.id) AS tx_count, "
        " (SELECT COALESCE(SUM(amount),0) FROM transactions t WHERE t.api_key_id = k.id) AS tx_sum "
        "FROM api_keys k LEFT JOIN users u ON u.id = k.created_by ORDER BY k.id DESC").fetchall()
    # Yangi kalit faqat shu javobda ko'rsatiladi (redirect/flash orqali emas — cookie'ga tushmasin)
    return render_template("api_keys.html", keys=keys, new_key=new_key, errors=errors, data=data,
                           api_base=request.host_url.rstrip("/") + "/api/v1")


@app.route("/admin/api-keys/<int:key_id>/revoke", methods=["POST"])
@admin_required
def revoke_api_key(key_id):
    db = get_db()
    db.execute("UPDATE api_keys SET revoked_at = datetime('now', 'localtime') "
               "WHERE id=? AND revoked_at IS NULL", (key_id,))
    db.commit()
    flash("API kalit bekor qilindi. Endi u bilan so'rov yuborib bo'lmaydi.", "success")
    return redirect(url_for("api_keys"))


# ---------------------------------------------------------------- REST API (tashqi tizimlar uchun)
# Autentifikatsiya: "Authorization: Bearer <kalit>" yoki "X-API-Key: <kalit>" sarlavhasi.
# Javoblar JSON: {"ok": true, ...} yoki {"ok": false, "error": {"code", "message", "fields"?}}

IDEMPOTENCY_RE = re.compile(r"^[A-Za-z0-9_.:-]{8,64}$")


def api_error(status, code, message, fields=None):
    body = {"ok": False, "error": {"code": code, "message": message}}
    if fields:
        body["error"]["fields"] = fields
    return jsonify(body), status


def api_auth(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        raw = request.headers.get("X-API-Key", "").strip()
        auth = request.headers.get("Authorization", "")
        if not raw and auth.lower().startswith("bearer "):
            raw = auth[7:].strip()
        if not raw:
            return api_error(401, "missing_api_key",
                             "API kalit yuborilmagan (Authorization: Bearer <kalit>).")
        db = get_db()
        key = db.execute("SELECT * FROM api_keys WHERE key_hash=?", (hash_api_key(raw),)).fetchone()
        if key is None:
            return api_error(401, "invalid_api_key", "API kalit noto'g'ri.")
        if key["revoked_at"]:
            return api_error(401, "revoked_api_key", "API kalit bekor qilingan.")
        db.execute("UPDATE api_keys SET last_used_at = datetime('now', 'localtime') WHERE id=?",
                   (key["id"],))
        db.commit()
        g.api_key = key
        return view(*args, **kwargs)
    return wrapped


def tx_json(tx, card_number):
    return {"id": tx["id"], "type": tx["type"], "amount": tx["amount"],
            "balance_after": tx["balance_after"], "currency": "UZS", "note": tx["note"],
            "card_number": mask_card(card_number), "created_at": tx["created_at"]}


def find_card(raw):
    card = re.sub(r"\D", "", str(raw or ""))
    if len(card) != 16:
        return card, None
    return card, get_db().execute("SELECT * FROM users WHERE card_number=?", (card,)).fetchone()


@app.route("/api/v1/ping")
@api_auth
def api_ping():
    return jsonify({"ok": True, "api_key": g.api_key["name"]})


@app.route("/api/v1/cards/<card_number>/balance")
@api_auth
def api_balance(card_number):
    card, user = find_card(card_number)
    if len(card) != 16:
        return api_error(400, "invalid_card_number", "Karta raqami 16 ta raqamdan iborat bo'lishi kerak.")
    if user is None:
        return api_error(404, "card_not_found", "Bunday karta topilmadi.")
    return jsonify({"ok": True, "card_number": mask_card(card),
                    "holder": f"{user['first_name']} {user['last_name']}".upper(),
                    "balance": user["balance"], "currency": "UZS"})


@app.route("/api/v1/withdraw", methods=["POST"])
@api_auth
def api_withdraw():
    """Karta egasining hisobidan pul yechadi.
    Body (JSON): {"card_number": "8600...", "amount": 50000, "note": "ixtiyoriy"}
    Sarlavha: Idempotency-Key — har bir yangi to'lov uchun noyob qiymat (8–64 belgi)."""
    key = g.api_key
    idem = request.headers.get("Idempotency-Key", "").strip()
    if not idem:
        return api_error(400, "missing_idempotency_key",
                         "Idempotency-Key sarlavhasi majburiy (har bir to'lov uchun noyob qiymat).")
    if not IDEMPOTENCY_RE.match(idem):
        return api_error(400, "invalid_idempotency_key",
                         "Idempotency-Key 8–64 belgi: harf, raqam, _ . : - bo'lsin.")

    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return api_error(400, "invalid_json", "So'rov tanasi JSON obyekt bo'lishi kerak.")

    fields = {}
    card, user = find_card(body.get("card_number"))
    if not card:
        fields["card_number"] = REQUIRED_MSG
    elif len(card) != 16:
        fields["card_number"] = "Karta raqami 16 ta raqamdan iborat bo'lishi kerak."

    amount_in = body.get("amount")
    if isinstance(amount_in, bool) or not isinstance(amount_in, (int, float, str, type(None))):
        fields["amount"] = "Summa raqam bo'lishi kerak."
        raw_amount = None
    else:
        raw_amount = "" if amount_in is None else str(amount_in).strip().replace(",", ".")
        if isinstance(amount_in, float) and amount_in.is_integer():
            raw_amount = str(int(amount_in))

    note = body.get("note")
    if note is not None and not isinstance(note, str):
        fields["note"] = "Izoh matn bo'lishi kerak."
    else:
        note = " ".join((note or "").split()) or None
        if note and len(note) > 200:
            fields["note"] = "Izoh ko'pi bilan 200 belgi bo'lsin."

    if raw_amount is not None:
        # Balansdan tashqari tekshiruvlar (balans karta topilgandan keyin tekshiriladi)
        _amt, err, _code = check_amount(raw_amount, "deposit", 0)
        if err:
            fields["amount"] = err
    if fields:
        return api_error(422, "validation_error", "So'rovda xatolar bor.", fields)

    db = get_db()

    def replay():
        """Shu kalit bilan shu Idempotency-Key avval ishlatilgan bo'lsa — o'sha natija qaytadi."""
        prev = db.execute("SELECT t.*, u.card_number FROM transactions t "
                          "JOIN users u ON u.id=t.user_id "
                          "WHERE t.api_key_id=? AND t.idempotency_key=?", (key["id"], idem)).fetchone()
        if prev is None:
            return None
        if prev["card_number"] != card or prev["amount"] != round(float(raw_amount), 2):
            return api_error(409, "idempotency_conflict",
                             "Bu Idempotency-Key boshqa to'lov uchun ishlatilgan.")
        return jsonify({"ok": True, "idempotent_replay": True,
                        "transaction": tx_json(prev, prev["card_number"])}), 200

    # Takrorni tekshirish, balansni o'qish va yechish — barchasi bitta qulf ichida:
    # parallel so'rovlar navbat bilan o'tadi, bir xil Idempotency-Key har doim bir xil natija beradi.
    if db.in_transaction:
        db.commit()
    db.execute("BEGIN IMMEDIATE")
    try:
        if (resp := replay()) is not None:
            db.rollback()
            return resp
        user = db.execute("SELECT * FROM users WHERE card_number=?", (card,)).fetchone()
        if user is None:
            db.rollback()
            return api_error(404, "card_not_found", "Bunday karta topilmadi.")
        amount, err, code = check_amount(raw_amount, "withdraw", user["balance"])
        if err:
            db.rollback()
            return api_error(422, code, err)
        new_balance, tx_id = apply_transaction_locked(db, user["id"], "withdraw", amount, note,
                                                      None, api_key_id=key["id"],
                                                      idempotency_key=idem)
        if new_balance is None:
            db.rollback()
            return api_error(422, "insufficient_funds", "Kartada mablag' yetarli emas.")
        db.commit()
    except Exception:
        db.rollback()
        raise

    tx = db.execute("SELECT * FROM transactions WHERE id=?", (tx_id,)).fetchone()
    return jsonify({"ok": True, "idempotent_replay": False, "transaction": tx_json(tx, card)}), 201


@app.route("/api/v1/transactions/<int:tx_id>")
@api_auth
def api_transaction(tx_id):
    tx = get_db().execute(
        "SELECT t.*, u.card_number FROM transactions t JOIN users u ON u.id=t.user_id "
        "WHERE t.id=? AND t.api_key_id=?", (tx_id, g.api_key["id"])).fetchone()
    if tx is None:   # boshqa kalit yoki saytda bajarilgan amallar ko'rinmaydi
        return api_error(404, "transaction_not_found", "Amal topilmadi.")
    return jsonify({"ok": True, "transaction": tx_json(tx, tx["card_number"])})


@app.errorhandler(403)
def forbidden(_e):
    return render_template("error.html", code=403,
                           message="Bu sahifa faqat admin uchun."), 403


@app.errorhandler(404)
def not_found(_e):
    if request.path.startswith("/api/"):
        return api_error(404, "not_found", "Bunday API manzil yo'q.")
    return render_template("error.html", code=404, message="Sahifa topilmadi."), 404


@app.errorhandler(405)
def method_not_allowed(_e):
    if request.path.startswith("/api/"):
        return api_error(405, "method_not_allowed", "Bu manzil uchun HTTP metod noto'g'ri.")
    return render_template("error.html", code=405, message="Bu amalga ruxsat yo'q."), 405


init_db()

if __name__ == "__main__":
    app.run(debug=True, port=5000)
