import os
from contextlib import asynccontextmanager
import uuid, requests, time, shutil, hashlib, threading, hmac, secrets, re
from dotenv import load_dotenv
from fastapi import FastAPI, Depends, HTTPException, Header, File, UploadFile, Form, Request, Body
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.openapi.utils import get_openapi
from fastapi.staticfiles import StaticFiles
from sqlalchemy import UniqueConstraint, create_engine, Column, String, Float, ForeignKey, text, Integer
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import declarative_base, sessionmaker, relationship, Session
from pydantic import BaseModel, Field
from argon2 import PasswordHasher

import social

passwords = PasswordHasher()

# --- ЗАГРУЗКА ПАРОЛЕЙ ИЗ .ENV ---
load_dotenv()
SOCIAL_CLIENTS = social.clients()
ADMIN_TOKEN = os.getenv("ADMIN_TOKEN")
if not ADMIN_TOKEN:
    raise RuntimeError("Укажите ADMIN_TOKEN в .env")
TG_BOT_TOKEN = os.getenv("TG_BOT_TOKEN")
ORDERS_CHAT = "-1004337520645"          # группа, куда бот присылает заказы
SITE_API = os.getenv("SITE_API", "https://gsmxar.online/api")  # адрес API снаружи (вебхук Telegram, ссылки на файлы)

# автомодерация отзывов (файл moderation.py рядом). Нет файла — отзывы работают как раньше.
try:
    from moderation import guard_review
except Exception:
    guard_review = None

# водяной знак на фото через бота (файл watermark.py рядом). Нет файла — бот работает как раньше.
try:
    import watermark
except Exception:
    watermark = None

# --- НАСТРОЙКИ БД ---
SQLALCHEMY_DATABASE_URL = "sqlite:///./gsmxar.db"
engine = create_engine(SQLALCHEMY_DATABASE_URL, connect_args={"check_same_thread": False}, hide_parameters=True)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()

class DBUser(Base):
    __tablename__ = "users"
    email = Column(String, primary_key=True)
    password = Column(String)
    account_id = Column(String, default=lambda: uuid.uuid4().hex)
    tg = Column(String)
    spent = Column(Float, default=0.0)
    last_order_timestamp = Column(Float, nullable=True)

class DBIdentity(Base):
    __tablename__ = "login_identities"
    provider = Column(String, primary_key=True)
    subject = Column(String, primary_key=True)
    account_id = Column(String, nullable=False)
    name = Column(String, nullable=False)
    __table_args__ = (UniqueConstraint("account_id", "provider"),)


class DBUsedNonce(Base):
    __tablename__ = "used_login_nonces"
    nonce = Column(String, primary_key=True)
    expires = Column(Integer, nullable=False, index=True)


class DBCategory(Base):
    __tablename__ = "categories"
    id = Column(String, primary_key=True); name = Column(String); img = Column(String)
    items = relationship("DBService", back_populates="category", cascade="all, delete-orphan")

class DBService(Base):
    __tablename__ = "services"
    id = Column(String, primary_key=True); category_id = Column(String, ForeignKey("categories.id"))
    name = Column(String); price = Column(String); img = Column(String)
    price_rub = Column(Integer)
    category = relationship("DBCategory", back_populates="items")

class DBFolder(Base):
    __tablename__ = "folders"
    id = Column(String, primary_key=True); name = Column(String); img = Column(String, nullable=True)
    items = relationship("DBFile", back_populates="folder", cascade="all, delete-orphan")

class DBFile(Base):
    __tablename__ = "files"
    id = Column(String, primary_key=True); folder_id = Column(String, ForeignKey("folders.id"))
    name = Column(String); size = Column(String); url = Column(String); img = Column(String, nullable=True)
    folder = relationship("DBFolder", back_populates="items")

class DBOrder(Base):
    __tablename__ = "orders"
    id = Column(String, primary_key=True)
    hidden = Column(Integer, default=0)
    owner_ref = Column(String)
    request_id = Column(String)
    tg_user = Column(String)
    items_text = Column(String)
    total = Column(Float)
    timestamp = Column(Float)
    is_registered = Column(Integer)
    description = Column(String, nullable=True)    # что нужно сделать (пишет клиент)
    discount_text = Column(String, nullable=True)
    status = Column(String, default="new")         # new / accepted / done / canceled
    master = Column(String, nullable=True)         # кто принял заказ
    actor = Column(String, nullable=True)          # кто последним менял статус
    canceled_by = Column(String, nullable=True)    # client / rejected / stopped / admin
    status_ts = Column(Float, nullable=True)
    tg_msg_id = Column(Integer, nullable=True)     # сообщение в группе, где кнопки
    guest_id = Column(String, nullable=True)       # ник гостя на сайте (guest_XXXXXX)
    chips_used = Column(Integer, default=0)        # сколько чипов списано на этот заказ
    chips_wallet = Column(String, nullable=True)   # с какого бонусного счёта

class DBReview(Base):
    __tablename__ = "reviews"
    id = Column(String, primary_key=True)
    name = Column(String)
    text = Column(String)
    rating = Column(Integer)
    photo_url = Column(String, nullable=True)
    status = Column(String, default="pending") 
    timestamp = Column(Float)
    wallet_id = Column(String, nullable=True)      # кому начислить чипы за отзыв
    chips_awarded = Column(Integer, default=0)

class DBWallet(Base):
    """бонусный счёт: у зарегистрированного — по email, у гостя — по guest_id + секретному ключу браузера"""
    __tablename__ = "wallets"
    id = Column(String, primary_key=True)           # "u:<email>" или "g:<guest_id>"
    key_hash = Column(String, nullable=True)        # для гостя: sha256 его секретного ключа
    balance = Column(Integer, default=0)
    created = Column(Float)

class DBChipLog(Base):
    __tablename__ = "chip_log"
    id = Column(Integer, primary_key=True, autoincrement=True)
    wallet_id = Column(String)
    delta = Column(Integer)
    reason = Column(String)                         # review / order / refund / merge
    ref = Column(String, nullable=True)
    ts = Column(Float)

class DBSetting(Base):
    __tablename__ = "settings"
    key = Column(String, primary_key=True)
    value = Column(String)

Base.metadata.create_all(bind=engine)
with engine.connect() as conn:
    try: conn.execute(text("ALTER TABLE users ADD COLUMN last_order_timestamp FLOAT;")); conn.commit()
    except Exception: pass
    try: conn.execute(text("ALTER TABLE folders ADD COLUMN img VARCHAR;")); conn.commit()
    except Exception: pass
    try: conn.execute(text("ALTER TABLE files ADD COLUMN img VARCHAR;")); conn.commit()
    except Exception: pass
    for col, typ in [("description", "VARCHAR"), ("discount_text", "VARCHAR"), ("status", "VARCHAR"), ("master", "VARCHAR"),
                     ("actor", "VARCHAR"), ("canceled_by", "VARCHAR"), ("status_ts", "FLOAT"), ("tg_msg_id", "INTEGER"), ("guest_id", "VARCHAR"),
                     ("chips_used", "INTEGER DEFAULT 0"), ("chips_wallet", "VARCHAR")]:
        try: conn.execute(text(f"ALTER TABLE orders ADD COLUMN {col} {typ};")); conn.commit()
        except Exception: pass
    for col, typ in [("wallet_id", "VARCHAR"), ("chips_awarded", "INTEGER DEFAULT 0")]:
        try: conn.execute(text(f"ALTER TABLE reviews ADD COLUMN {col} {typ};")); conn.commit()
        except Exception: pass

def price_rub(label):
    """В «300₽ | 5$» вторая сумма справочная. Диапазоны не принимаем."""
    amount = r"([0-9]{1,3}(?:[ \u00a0\u202f][0-9]{3})+|[0-9]+)"
    rub = r"(?:₽|руб\.?|р\.?)"
    usd = r"\s*\|\s*[0-9]+(?:[.,][0-9]{1,2})?\s*\$"
    match = re.fullmatch(rf"{amount}\s*(?:{rub}(?:{usd})?)?", (label or "").strip(), re.I)
    if not match:
        return None
    digits = "".join(match[1].split())
    return int(digits) if len(digits) <= 9 else None


def migrate_checkout():
    # Только при запуске приложения. Проверка импорта в update.sh не меняет пароли.
    with engine.begin() as conn:
        conn.exec_driver_sql("BEGIN IMMEDIATE")
        for table, columns in {
            "users": {"account_id": "VARCHAR"},
            "services": {"price_rub": "INTEGER"},
            "orders": {"hidden": "INTEGER DEFAULT 0", "owner_ref": "VARCHAR", "request_id": "VARCHAR"},
        }.items():
            present = {row[1] for row in conn.exec_driver_sql(f"PRAGMA table_info({table})")}
            for name, kind in columns.items():
                if name not in present:
                    conn.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {name} {kind}")
        conn.exec_driver_sql("CREATE UNIQUE INDEX IF NOT EXISTS order_requests ON orders(owner_ref, request_id)")
        # В старой схеме account_id не было. Не пытаемся угадать формат по префиксу пароля.
        for email, password in conn.exec_driver_sql("SELECT email, password FROM users WHERE account_id IS NULL").all():
            conn.exec_driver_sql("UPDATE users SET account_id=?, password=? WHERE email=?",
                                 (uuid.uuid4().hex, passwords.hash(password or secrets.token_hex(32)), email))
        for sid, label in conn.exec_driver_sql("SELECT id, price FROM services WHERE price_rub IS NULL").all():
            conn.exec_driver_sql("UPDATE services SET price_rub=? WHERE id=?", (price_rub(label), sid))


os.makedirs("uploads", exist_ok=True)

@asynccontextmanager
async def lifespan(app):
    migrate_checkout()
    setup_tg_webhook()
    yield


app = FastAPI(lifespan=lifespan, title="GSMXAR API", docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_credentials=True, allow_methods=["*"], allow_headers=["*"])

app.mount("/api/uploads", StaticFiles(directory="uploads"), name="uploads")

def get_db():
    db = SessionLocal()
    try: yield db
    finally: db.close()

security = HTTPBasic()
def verify_swagger(credentials: HTTPBasicCredentials = Depends(security)):
    if credentials.username != "gsmxaradm" or credentials.password != ADMIN_TOKEN: raise HTTPException(status_code=401, detail="Отказано в доступе", headers={"WWW-Authenticate": "Basic"})
    return credentials.username

@app.get("/api/docs", include_in_schema=False)
def custom_swagger_ui(username: str = Depends(verify_swagger)): return get_swagger_ui_html(openapi_url="/api/openapi.json", title="GSMXAR Panel")
@app.get("/api/openapi.json", include_in_schema=False)
def get_custom_openapi(username: str = Depends(verify_swagger)): return get_openapi(title="GSMXAR API", version="1.0.0", routes=app.routes)

class AuthData(BaseModel): email: str = ""; password: str = ""; tg: str = ""
class ItemCreate(BaseModel): parent_id: str = ""; name: str = ""; extra1: str = ""; extra2: str = ""; extra3: str = ""
class ItemUpdate(BaseModel): name: str | None = None; extra1: str | None = None; extra2: str | None = None; extra3: str | None = None
class WalletAuth(BaseModel):
    email: str = ""; session: str = ""; guest_id: str = ""; guest_key: str = ""
class OrderData(WalletAuth):
    tg_user: str
    service_ids: list[str]
    request_id: str
    expected_kopecks: int = Field(ge=0)
    description: str = Field(max_length=1000)
    chips: int = Field(default=0, ge=0)
class LoyaltyUpdate(BaseModel): tg: str; spent: float
class SiteModeData(BaseModel): mode: str

def clean_tg(tg: str):
    tg = tg.strip()
    if not tg.startswith('@'): tg = '@' + tg
    if not re.fullmatch(r"@[a-zA-Z0-9_]{5,32}", tg): return None
    return tg

# ================================================================
#  БОНУСНЫЕ ЧИПЫ: +10 за одобренный отзыв, 10 чипов = 5 ₽ скидки в корзине
# ================================================================
CHIPS_PER_REVIEW = 10
RUB_PER_CHIP = 0.5
_SESSION_KEY = hashlib.sha256(f"gsmxar-session:{ADMIN_TOKEN}".encode()).digest()

def session_for(u: DBUser) -> str:
    """ключ входа для чипов; меняется вместе с паролем, в базе не хранится"""
    return hmac.new(_SESSION_KEY, f"{u.email}:{u.password}".encode(), hashlib.sha256).hexdigest()

def user_by_session(db: Session, email: str, session: str):
    if not email or not session: return None
    u = db.query(DBUser).filter(DBUser.email == email.strip().lower()).first() or db.query(DBUser).filter(DBUser.email == email).first()
    return u if u and hmac.compare_digest(session_for(u).encode(), session.encode()) else None

def valid_guest(guest_id: str, guest_key: str) -> bool:
    return bool(re.fullmatch(r"guest_[A-Za-z0-9]{4,12}", guest_id or "") and re.fullmatch(r"[A-Za-z0-9]{20,64}", guest_key or ""))

def get_wallet(db: Session, a, create: bool = True, commit=True):
    """бонусный счёт по данным входа: сначала аккаунт, иначе гость. None — если данных нет или ключ не тот."""
    u = user_by_session(db, a.email, a.session)
    if u:
        wid, key = "u:" + u.email, None
    elif valid_guest(a.guest_id, a.guest_key):
        wid, key = "g:" + a.guest_id, hashlib.sha256(a.guest_key.encode()).hexdigest()
    else:
        return None
    w = db.get(DBWallet, wid)
    if not w and create:
        # Две вкладки могут одновременно открыть один и тот же новый кошелёк.
        db.execute(sqlite_insert(DBWallet).values(id=wid, key_hash=key, balance=0, created=time.time())
                   .on_conflict_do_nothing(index_elements=["id"]))
        if commit:
            db.commit()
        w = db.get(DBWallet, wid)
    if key and w and not hmac.compare_digest(w.key_hash or "", key):
        return None
    return w


def add_chips(db: Session, wallet_id: str, delta: int, reason: str, ref: str = None, commit=True):
    w = db.query(DBWallet).filter(DBWallet.id == wallet_id).first()
    if not w or not delta: return
    w.balance = max(0, (w.balance or 0) + delta)
    db.add(DBChipLog(wallet_id=wallet_id, delta=delta, reason=reason, ref=ref, ts=time.time()))
    if commit:
        db.commit()

def merge_guest_wallet(db: Session, u: DBUser, guest_id: str, guest_key: str):
    """гость вошёл в аккаунт — его чипы переходят на аккаунт"""
    if not valid_guest(guest_id, guest_key): return
    db.execute(text("BEGIN IMMEDIATE"))
    g = db.query(DBWallet).filter(DBWallet.id == "g:" + guest_id).first()
    if not g or not g.balance or not hmac.compare_digest(g.key_hash or "", hashlib.sha256(guest_key.encode()).hexdigest()):
        db.commit()
        return
    uw = get_wallet(db, WalletAuth(email=u.email, session=session_for(u)), commit=False)
    amount = g.balance
    add_chips(db, g.id, -amount, "merge", uw.id, commit=False)
    add_chips(db, uw.id, amount, "merge", g.id, commit=False)
    db.commit()

def user_payload(u: DBUser, db: Session):
    w = db.query(DBWallet).filter(DBWallet.id == "u:" + u.email).first()
    return {"email": u.email, "tg": u.tg, "spent": u.spent, "session": session_for(u),
            "chips": (w.balance if w else 0), **social_profile(u, db)}

@app.post("/api/wallet")
def wallet_info(a: WalletAuth, db: Session = Depends(get_db)):
    w = get_wallet(db, a)
    if not w: raise HTTPException(403, "Нет доступа к бонусному счёту.")
    u = user_by_session(db, a.email, a.session)
    if u:
        check_and_update_loyalty(u, db)
    rows = db.query(DBChipLog).filter_by(wallet_id=w.id).order_by(DBChipLog.id.desc()).limit(20)
    return {"chips": w.balance or 0, "chips_per_review": CHIPS_PER_REVIEW, "rub_per_chip": RUB_PER_CHIP,
            **(social_profile(u, db) if u else {}),
            "spent": u.spent if u else 0, "expires": u.last_order_timestamp + 2592000 if u and u.last_order_timestamp else None,
            "history": [{"delta": row.delta, "reason": row.reason, "ts": row.ts} for row in rows]}

def check_and_update_loyalty(u: DBUser, db: Session):
    if u.last_order_timestamp and (time.time() - u.last_order_timestamp) > (30 * 24 * 60 * 60):
        u.spent = 0.0; u.last_order_timestamp = None; db.commit()

# --- РЕЖИМ САЙТА: work (работает) / maintenance (ремонт) / off (отключён) ---
SITE_MODES = {"work": "✅ Сайт работает в обычном режиме", "maintenance": "🛠 Сайт переведён в режим ремонта", "off": "⛔️ Сайт отключён"}

def get_site_mode(db: Session) -> str:
    row = db.query(DBSetting).filter(DBSetting.key == "site_mode").first()
    return row.value if row and row.value in SITE_MODES else "work"

def require_site_open(db: Session, x_admin_token: str = None):
    """заказы и отзывы принимаются только в рабочем режиме (админу можно всегда)"""
    if x_admin_token and x_admin_token == ADMIN_TOKEN: return
    mode = get_site_mode(db)
    if mode == "maintenance": raise HTTPException(503, "На сайте идут технические работы. Попробуйте чуть позже.")
    if mode == "off": raise HTTPException(503, "Сайт временно не работает.")

def verify_admin(x_admin_token: str = Header(None)):
    if x_admin_token != ADMIN_TOKEN: raise HTTPException(status_code=403, detail="Доступ запрещен.")

def get_file_size(url: str):
    if not url or not url.startswith("http"): return "Unknown"
    try:
        r = requests.head(url, allow_redirects=True, timeout=5)
        sz = r.headers.get('Content-Length')
        if not sz:
            r = requests.get(url, stream=True, timeout=5)
            sz = r.headers.get('Content-Length')
            r.close()
        if sz and sz.isdigit():
            sz = int(sz)
            for x in ['B', 'KB', 'MB', 'GB']:
                if sz < 1024.0: return f"{sz:.1f} {x}"
                sz /= 1024.0
    except Exception: pass
    return "Unknown"

@app.post("/api/admin/login")
def admin_login(data: AuthData):
    if data.email.lower() == "gsmxaradm" and data.password == ADMIN_TOKEN: return {"status": "ok"}
    raise HTTPException(401, "Ошибка")

@app.get("/api/admin/users")
def get_all_users(_ = Depends(verify_admin), db: Session = Depends(get_db)):
    identities = {}
    for link in db.query(DBIdentity).order_by(DBIdentity.provider):
        identities.setdefault(link.account_id, []).append(link)
    return [{"email": u.email, "tg": u.tg, "spent": u.spent, "last_order": u.last_order_timestamp,
             "order_account": u.account_id if u.password.startswith("!") else None,
             **social_profile(u, db, identities.get(u.account_id, []))} for u in db.query(DBUser).all()]

@app.get("/api/admin/users/{account_id}/orders")
def admin_profile_orders(account_id: str, db: Session = Depends(get_db), _=Depends(verify_admin)):
    return order_list(db.query(DBOrder).filter_by(owner_ref="u:" + account_id))

@app.delete("/api/admin/users/{email}")
def delete_user(email: str, _ = Depends(verify_admin), db: Session = Depends(get_db)):
    u = db.query(DBUser).filter(DBUser.email == email).first()
    if u:
        # Повторная регистрация с тем же email не должна открывать историю кошелька.
        old = "u:" + u.email
        archive = "deleted:" + u.account_id
        for model, column in [(DBWallet, DBWallet.id), (DBChipLog, DBChipLog.wallet_id),
                              (DBReview, DBReview.wallet_id), (DBOrder, DBOrder.chips_wallet)]:
            db.query(model).filter(column == old).update({column: archive}, synchronize_session=False)
        db.query(DBIdentity).filter_by(account_id=u.account_id).delete()
        db.delete(u)
        db.commit()
    return {"status": "ok"}

def social_profile(u, db, links=None):
    if links is None:
        links = db.query(DBIdentity).filter_by(account_id=u.account_id).order_by(DBIdentity.provider).all()
    name = next((row.name for row in links if row.name), "Профиль GSMXAR")
    return {"providers": [row.provider for row in links],
            "display_name": name if u.password.startswith("!") else u.email}


@app.get("/api/users/social/config")
def login_config():
    return {"providers": SOCIAL_CLIENTS, "email_signup": False}


def social_target(data, db):
    if data.provider not in SOCIAL_CLIENTS:
        raise HTTPException(404, "Этот способ входа ещё не подключён.")
    if data.action == "link":
        u = user_by_session(db, data.email, data.session)
        if not u:
            raise HTTPException(401, "Войдите в профиль заново перед привязкой.")
        return u
    if data.email or data.session:
        raise HTTPException(400, "Для привязки откройте свой профиль.")
    return None


def login_nonce(data, u, proof):
    return social.nonce(_SESSION_KEY, data, SOCIAL_CLIENTS[data.provider], u.account_id if u else "", proof)


@app.post("/api/users/social/start", dependencies=[Depends(social.check_origin)])
def social_start(data: social.Start, db: Session = Depends(get_db)):
    u = social_target(data, db)
    proof = social.new_proof()
    return {"proof": proof, "nonce": login_nonce(data, u, proof), "ttl": social.TTL}


@app.post("/api/users/social/finish", dependencies=[Depends(social.check_origin)])
def social_finish(data: social.Finish, db: Session = Depends(get_db)):
    target = social_target(data, db)
    expected = login_nonce(data, target, data.proof)
    db.rollback()  # No SQLite lock during key retrieval.
    claims = social.verify(data, SOCIAL_CLIENTS[data.provider], expected)
    db.execute(text("BEGIN IMMEDIATE"))
    u = social_target(data, db)
    if login_nonce(data, u, data.proof) != expected:
        raise HTTPException(401, "Профиль изменился. Откройте вход заново.")
    now = int(time.time())
    expires = int(data.proof.split(".")[0]) + social.TTL
    db.query(DBUsedNonce).filter(DBUsedNonce.expires <= now).delete(synchronize_session=False)
    if now >= expires or db.get(DBUsedNonce, expected):
        raise HTTPException(401, "Этот запрос входа больше не действует.")
    db.add(DBUsedNonce(nonce=expected, expires=expires))

    link = db.get(DBIdentity, (data.provider, claims["sub"]))
    if link:
        if u and link.account_id != u.account_id:
            raise HTTPException(409, "Этот аккаунт уже привязан к другому профилю.")
        u = db.query(DBUser).filter_by(account_id=link.account_id).one_or_none()
        if not u:
            raise HTTPException(409, "Профиль недоступен. Обратитесь в поддержку.")
    else:
        if u and db.query(DBIdentity).filter_by(account_id=u.account_id, provider=data.provider).first():
            raise HTTPException(409, "В профиле уже подключён другой аккаунт этого сервиса.")
        if not u:
            # Email and mutable usernames never convey ownership of a profile.
            mail = claims.get("email") if data.provider == "google" and claims.get("email_verified") is True else None
            if mail and db.query(DBUser).filter(DBUser.email.collate("NOCASE") == mail).first():
                raise HTTPException(409, "Профиль недоступен. Обратитесь в поддержку.")
            # Keep the existing wallet key contract, without requiring an email or a password.
            u = DBUser(email="profile_" + uuid.uuid4().hex, password="!" + secrets.token_hex(32), tg="")
            db.add(u)
            db.flush()
        name = " ".join(str(claims.get("name") or "").split())[:64]
        db.add(DBIdentity(provider=data.provider, subject=claims["sub"], account_id=u.account_id, name=name))
    if data.provider == "telegram" and u.password.startswith("!"):
        u.tg = clean_tg(claims.get("preferred_username") or "") or ""
    db.commit()
    check_and_update_loyalty(u, db)
    if data.action == "login":
        merge_guest_wallet(db, u, data.guest_id, data.guest_key)
    return user_payload(u, db)


# ================================================================
#  ЗАКАЗЫ + КНОПКИ В TELEGRAM
#  Новый заказ: [✅ Принять] [❌ Отклонить]
#  Принят:      [⛔ Прервать выполнение] [🏁 Заказ выполнен]
#  Команда /orders в группе — заново прислать все незакрытые заказы с кнопками
# ================================================================
def tg_api(method: str, **payload):
    if not TG_BOT_TOKEN: return {}
    try: return requests.post(f"https://api.telegram.org/bot{TG_BOT_TOKEN}/{method}", json=payload, timeout=10).json()
    except Exception: return {}

def order_status(o): return o.status or "new"

def money(x):
    try: return f"{float(x):.2f}".rstrip("0").rstrip(".")
    except Exception: return str(x)

def order_text(o):
    dt_str = time.strftime("%d.%m.%Y %H:%M", time.localtime(o.timestamp or time.time()))
    msg = f"🚨 ЗАКАЗ {o.id}\n📅 Дата: {dt_str}\n👤 Клиент: {o.tg_user}"
    if not o.is_registered: msg += "\n⚠️ Оформлен без регистрации (Гость" + (f" {o.guest_id}" if o.guest_id else "") + ")"
    msg += f"\n\n🛒 Услуги:\n{o.items_text}"
    if o.discount_text: msg += f"\n{o.discount_text}"
    if o.chips_used: msg += f"\n🪙 Списано чипов: {o.chips_used} (−{money(o.chips_used * RUB_PER_CHIP)} ₽)"
    msg += f"\n💰 Итого: {money(o.total)} ₽"
    if o.description: msg += f"\n\n📝 Что нужно сделать:\n{o.description}"
    st = order_status(o)
    when = time.strftime("%d.%m %H:%M", time.localtime(o.status_ts)) if o.status_ts else ""
    if st == "accepted": footer = f"🔧 В РАБОТЕ — принял {o.master} ({when})"
    elif st == "done": footer = f"🏁 ВЫПОЛНЕН — {o.actor} ({when})"
    elif st == "canceled":
        footer = {"client": "🚫 КЛИЕНТ ОТМЕНИЛ ЗАКАЗ",
                  "rejected": f"❌ ОТКЛОНЁН — {o.actor}",
                  "stopped": f"⛔ ВЫПОЛНЕНИЕ ПРЕРВАНО — {o.actor}",
                  "admin": "❌ ОТМЕНЁН АДМИНОМ"}.get(o.canceled_by, "❌ ОТМЕНЁН") + f" ({when})"
        if o.is_registered and not o.owner_ref: footer += f"\n📉 Списано из лояльности: {money(o.total)} ₽"
    else: footer = "🆕 Ждёт мастера"
    if len(msg) > 3800: msg = msg[:3800] + "\n…"  # лимит Telegram — 4096 символов
    return msg + "\n\n" + footer

def order_keyboard(o):
    st = order_status(o)
    if st == "new":
        return {"inline_keyboard": [[{"text": "✅ Принять", "callback_data": f"acc:{o.id}"},
                                     {"text": "❌ Отклонить", "callback_data": f"rej:{o.id}"}]]}
    if st == "accepted":
        return {"inline_keyboard": [[{"text": "⛔ Прервать выполнение", "callback_data": f"stop:{o.id}"}],
                                    [{"text": "🏁 Заказ выполнен", "callback_data": f"done:{o.id}"}]]}
    return {"inline_keyboard": []}

def post_order(o, db: Session):
    """прислать заказ в группу новым сообщением (с кнопками) и запомнить его"""
    r = tg_api("sendMessage", chat_id=ORDERS_CHAT, text=order_text(o), reply_markup=order_keyboard(o))
    mid = (r.get("result") or {}).get("message_id")
    if mid: o.tg_msg_id = mid; db.commit()

def sync_order_msg(o, db: Session):
    """обновить сообщение заказа в группе (текст + кнопки); старым заказам без сообщения — прислать новое"""
    if o.tg_msg_id:
        r = tg_api("editMessageText", chat_id=ORDERS_CHAT, message_id=o.tg_msg_id, text=order_text(o), reply_markup=order_keyboard(o))
        if r.get("ok") or "not modified" in str(r.get("description", "")): return
    post_order(o, db)

def refund_loyalty(o, db: Session):
    if o.is_registered == 1 and not o.owner_ref:  # в старой версии сумма начислялась сразу
        u = db.query(DBUser).filter(DBUser.tg == o.tg_user).first()
        if u: u.spent = max(0, (u.spent or 0) - (o.total or 0))

def set_canceled(o, by: str, who: str, db: Session):
    if order_status(o) in ("canceled", "done"): return
    refund_loyalty(o, db)
    if o.chips_used and o.chips_wallet: add_chips(db, o.chips_wallet, o.chips_used, "refund", o.id, commit=False)
    o.status, o.canceled_by, o.actor, o.status_ts = "canceled", by, who, time.time()
    db.commit()

def active_spent(u):
    if not u or (u.last_order_timestamp and time.time() - u.last_order_timestamp > 30 * 86400):
        return 0
    return u.spent or 0


def order_owner(db, auth, create=False):
    if not auth:
        raise HTTPException(403, "Требуется подтверждение владельца заказа.")
    user = user_by_session(db, auth.email, auth.session)
    if user:
        return "u:" + user.account_id, user
    if not auth.email and not auth.session and valid_guest(auth.guest_id, auth.guest_key):
        wallet = get_wallet(db, auth, create=create, commit=False)
        if wallet:
            return wallet.id, None
    raise HTTPException(403, "Войдите заново или откройте заказ в исходном браузере.")


def order_result(o, w):
    return {"status": "ok", "id": o.id, "total": o.total,
            "chips_used": o.chips_used, "chips": w.balance if w else 0}


@app.post("/api/orders")
def send_order(order: OrderData, x_admin_token: str = Header(None), db: Session = Depends(get_db)):
    if not 1 <= len(order.service_ids) <= 5 or not re.fullmatch(r"[a-f0-9-]{32,36}", order.request_id):
        raise HTTPException(400, "Проверьте состав корзины.")
    if len(order.description.strip()) < 5:
        raise HTTPException(400, "Укажите модель телефона и проблему.")

    # Блокируем запись до чтения баланса и проверки повтора. Внешние вызовы — после commit.
    db.execute(text("BEGIN IMMEDIATE"))
    owner, u = order_owner(db, order, create=True)
    w = get_wallet(db, order, create=False)
    previous = db.query(DBOrder).filter_by(owner_ref=owner, request_id=order.request_id).first()
    if previous:
        return order_result(previous, w)
    require_site_open(db, x_admin_token)
    tg = clean_tg(u.tg if u and u.tg else order.tg_user)
    if not tg:
        raise HTTPException(400, "Проверьте Telegram.")
    items = [db.get(DBService, sid) for sid in order.service_ids]
    if any(not i or not i.price_rub for i in items):
        raise HTTPException(409, "Услуга недоступна или требует уточнения цены. Обновите корзину.")
    spent = active_spent(u)
    discount = next((p for limit, p in [(10000, 20), (5000, 15), (2500, 10), (1000, 5)] if spent >= limit), 0)
    # Считаем в копейках, клиентский итог нужен только для сверки.
    kopecks = sum(i.price_rub for i in items) * (100 - discount)
    if order.chips % 2 or order.chips > (w.balance if w else 0) or order.chips * 50 > kopecks:
        raise HTTPException(409, "Баланс изменился. Проверьте сумму в корзине.")
    kopecks -= order.chips * 50
    if kopecks != order.expected_kopecks:
        raise HTTPException(409, "Изменилась цена или скидка. Проверьте корзину ещё раз.")
    now = time.time()
    o = DBOrder(id="ord_" + uuid.uuid4().hex, tg_user=tg, owner_ref=owner, request_id=order.request_id,
                items_text="\n".join(f"▫️ {i.name} ({i.price_rub} ₽)" for i in items),
                total=kopecks / 100, timestamp=now, guest_id=None if u else order.guest_id,
                chips_used=order.chips, chips_wallet=w.id if order.chips else None,
                is_registered=int(bool(u)), description=order.description.strip(),
                discount_text=f"🎁 Скидка: {discount}%" if discount else None,
                status="new", status_ts=now)
    db.add(o)
    if order.chips:
        add_chips(db, w.id, -order.chips, "order", o.id, commit=False)
    db.commit()
    post_order(o, db)
    return order_result(o, w)


@app.post("/api/orders/mine")
def my_orders(auth: WalletAuth, db: Session = Depends(get_db)):
    owner, _ = order_owner(db, auth)
    return order_list(db.query(DBOrder).filter_by(owner_ref=owner, hidden=0))


@app.get("/api/orders/{tg}")
def get_orders(tg: str, db: Session = Depends(get_db), _=Depends(verify_admin)):
    return order_list(db.query(DBOrder).filter_by(tg_user=clean_tg(tg)))


def order_list(query):
    rows = query.order_by(DBOrder.timestamp.desc()).all()
    return [{"id": o.id, "items": o.items_text, "total": o.total, "date": o.timestamp, "description": o.description,
             "status": order_status(o), "master": o.master, "canceled_by": o.canceled_by, "status_date": o.status_ts} for o in rows]


@app.delete("/api/orders/{order_id}")
def cancel_order(order_id: str, auth: WalletAuth | None = None, x_admin_token: str = Header(None),
                 db: Session = Depends(get_db), hide: bool = False):
    db.execute(text("BEGIN IMMEDIATE"))
    admin = x_admin_token == ADMIN_TOKEN
    query = db.query(DBOrder).filter_by(id=order_id)
    if not admin:
        owner, _ = order_owner(db, auth)
        query = query.filter_by(owner_ref=owner)
    o = query.first()
    if not o:
        raise HTTPException(404, "Заказ не найден.")
    st = order_status(o)
    if admin:
        if st in ("new", "accepted"):
            set_canceled(o, "admin", "админ", db)
            sync_order_msg(o, db)
        db.delete(o)
        db.commit()
    elif st == "done":
        raise HTTPException(400, "Выполненный заказ нельзя отменить.")
    elif st == "canceled":
        if hide:
            o.hidden = 1
            db.commit()
    else:
        set_canceled(o, "client", o.tg_user, db)
        sync_order_msg(o, db)
    return {"status": "ok"}


# --- приём нажатий кнопок из Telegram (вебхук) ---
TG_SECRET = hashlib.sha256(f"gsmxar-webhook:{TG_BOT_TOKEN}".encode()).hexdigest()[:48] if TG_BOT_TOKEN else ""

def setup_tg_webhook():
    if TG_BOT_TOKEN:
        threading.Thread(target=lambda: print("Telegram webhook:", flush=True) or print(tg_api(
            "setWebhook", url=f"{SITE_API}/tg/webhook", secret_token=TG_SECRET,
            allowed_updates=["callback_query", "message"]), flush=True), daemon=True).start()

def tg_who(user: dict):
    if user.get("username"): return "@" + user["username"]
    return (user.get("first_name", "") + " " + user.get("last_name", "")).strip() or "мастер"

def handle_callback(cq: dict, db: Session):
    msg = cq.get("message") or {}
    answer = lambda t: tg_api("answerCallbackQuery", callback_query_id=cq["id"], text=t)
    if str((msg.get("chat") or {}).get("id")) != ORDERS_CHAT: return answer("Нет доступа")
    action, _, oid = (cq.get("data") or "").partition(":")
    db.execute(text("BEGIN IMMEDIATE"))
    o = db.query(DBOrder).filter(DBOrder.id == oid).first()
    if not o:
        db.rollback()
        tg_api("editMessageReplyMarkup", chat_id=ORDERS_CHAT, message_id=msg.get("message_id"), reply_markup={"inline_keyboard": []})
        return answer("Заказ не найден — возможно, его удалили")
    o.tg_msg_id = msg.get("message_id") or o.tg_msg_id  # обновляем именно то сообщение, где нажали
    st, who = order_status(o), tg_who(cq.get("from") or {})
    allowed = {"acc": "new", "rej": "new", "stop": "accepted", "done": "accepted"}
    if allowed.get(action) != st:
        db.commit(); sync_order_msg(o, db)
        return answer("Этот заказ уже обработан")
    if action == "acc":
        o.status, o.master, o.actor, o.status_ts = "accepted", who, who, time.time(); db.commit(); note = "Заказ принят ✅"
    elif action == "rej":
        set_canceled(o, "rejected", who, db); note = "Заказ отклонён ❌"
    elif action == "stop":
        set_canceled(o, "stopped", who, db); note = "Выполнение прервано ⛔"
    else:
        if o.is_registered and o.owner_ref:
            u = db.query(DBUser).filter_by(account_id=o.owner_ref.removeprefix("u:")).first()
            if u:
                u.spent = round(active_spent(u) + o.total, 2)
                u.last_order_timestamp = time.time()
        o.status, o.actor, o.status_ts = "done", who, time.time(); db.commit(); note = "Заказ выполнен 🏁"
    sync_order_msg(o, db)
    answer(note)

def handle_message(m: dict, db: Session):
    if watermark and watermark.handle(m, TG_BOT_TOKEN, ORDERS_CHAT): return  # /wm и фото в личке
    if str((m.get("chat") or {}).get("id")) != ORDERS_CHAT: return
    if not (m.get("text") or "").split("@")[0].strip().lower().startswith("/orders"): return
    rows = db.query(DBOrder).filter((DBOrder.status == None) | (DBOrder.status.in_(["new", "accepted"]))).order_by(DBOrder.timestamp).all()
    if not rows: tg_api("sendMessage", chat_id=ORDERS_CHAT, text="Открытых заказов нет 👌"); return
    tg_api("sendMessage", chat_id=ORDERS_CHAT, text=f"📋 Незакрытых заказов: {len(rows)}")
    for o in rows[:30]: post_order(o, db)

@app.post("/api/tg/webhook", include_in_schema=False)
def tg_webhook(update: dict = Body(...), x_telegram_bot_api_secret_token: str = Header(None)):
    if not TG_SECRET or x_telegram_bot_api_secret_token != TG_SECRET: raise HTTPException(403, "Отказано в доступе")
    db = SessionLocal()
    try:
        if update.get("callback_query"): handle_callback(update["callback_query"], db)
        elif update.get("message"): handle_message(update["message"], db)
    except Exception as e: print("Ошибка вебхука Telegram:", repr(e), flush=True)
    finally: db.close()
    return {"ok": True}

@app.get("/api/data")
def get_all_data(db: Session = Depends(get_db)):
    prices = [{"id": c.id, "name": c.name, "img": c.img, "items": [{"id": i.id, "name": i.name, "price": i.price, "price_rub": i.price_rub, "img": i.img} for i in c.items]} for c in db.query(DBCategory).all()]
    files = [{"id": f.id, "name": f.name, "img": f.img, "items": [{"id": i.id, "name": i.name, "size": i.size, "url": i.url, "img": i.img} for i in f.items]} for f in db.query(DBFolder).all()]
    return {"prices": prices, "files": files, "site_mode": get_site_mode(db)}

@app.get("/api/site-mode")
def read_site_mode(db: Session = Depends(get_db)): return {"mode": get_site_mode(db)}

@app.put("/api/admin/site-mode")
def set_site_mode(data: SiteModeData, db: Session = Depends(get_db), _ = Depends(verify_admin)):
    if data.mode not in SITE_MODES: raise HTTPException(400, "Неизвестный режим сайта.")
    old = get_site_mode(db)
    row = db.query(DBSetting).filter(DBSetting.key == "site_mode").first()
    if row: row.value = data.mode
    else: db.add(DBSetting(key="site_mode", value=data.mode))
    db.commit()
    if old != data.mode: tg_api("sendMessage", chat_id=ORDERS_CHAT, text=SITE_MODES[data.mode])
    return {"status": "ok", "mode": data.mode}

@app.put("/api/users/loyalty")
def update_loyalty(data: LoyaltyUpdate, db: Session = Depends(get_db), _ = Depends(verify_admin)):
    u = db.query(DBUser).filter(DBUser.tg == clean_tg(data.tg)).first()
    if u: u.spent = data.spent; db.commit()
    return {"status": "ok"}

@app.post("/api/categories")
def c_cat(d: ItemCreate, db: Session = Depends(get_db), _ = Depends(verify_admin)): c = DBCategory(id="c_"+str(uuid.uuid4())[:8], name=d.name, img=d.extra1); db.add(c); db.commit(); return {"id": c.id}
@app.delete("/api/categories/{c_id}")
def d_cat(c_id: str, db: Session = Depends(get_db), _ = Depends(verify_admin)): db.query(DBCategory).filter(DBCategory.id == c_id).delete(); db.commit(); return {"ok": True}
@app.put("/api/categories/{c_id}")
def u_cat(c_id: str, d: ItemUpdate, db: Session = Depends(get_db), _ = Depends(verify_admin)): db.query(DBCategory).filter(DBCategory.id == c_id).update({"name": d.name, "img": d.extra1} if d.extra1 else {"name": d.name}); db.commit(); return {"ok": True}

@app.post("/api/services")
def c_srv(d: ItemCreate, db: Session = Depends(get_db), _ = Depends(verify_admin)): s = DBService(id="i_"+str(uuid.uuid4())[:8], category_id=d.parent_id, name=d.name, price=d.extra1, price_rub=price_rub(d.extra1), img=d.extra2); db.add(s); db.commit(); return {"id": s.id}
@app.delete("/api/services/{s_id}")
def d_srv(s_id: str, db: Session = Depends(get_db), _ = Depends(verify_admin)): db.query(DBService).filter(DBService.id == s_id).delete(); db.commit(); return {"ok": True}
@app.put("/api/services/{s_id}")
def u_srv(s_id: str, d: ItemUpdate, db: Session = Depends(get_db), _ = Depends(verify_admin)): s = db.query(DBService).filter(DBService.id == s_id).first(); s.name = d.name or s.name; s.price = d.extra1 or s.price; s.price_rub = price_rub(s.price); s.img = d.extra2 if d.extra2 is not None else s.img; db.commit(); return {"ok": True}

@app.post("/api/folders")
def c_fol(d: ItemCreate, db: Session = Depends(get_db), _ = Depends(verify_admin)): f = DBFolder(id="f_"+str(uuid.uuid4())[:8], name=d.name); db.add(f); db.commit(); return {"id": f.id}
@app.delete("/api/folders/{f_id}")
def d_fol(f_id: str, db: Session = Depends(get_db), _ = Depends(verify_admin)): db.query(DBFolder).filter(DBFolder.id == f_id).delete(); db.commit(); return {"ok": True}
@app.put("/api/folders/{f_id}")
def u_fol(f_id: str, d: ItemUpdate, db: Session = Depends(get_db), _ = Depends(verify_admin)): 
    f = db.query(DBFolder).filter(DBFolder.id == f_id).first()
    if f:
        if d.name is not None: f.name = d.name
        if d.extra1 is not None: f.img = d.extra1
        db.commit()
    return {"ok": True}

@app.post("/api/files")
def c_fil(d: ItemCreate, db: Session = Depends(get_db), _ = Depends(verify_admin)):
    if not d.parent_id or not db.query(DBFolder).filter(DBFolder.id == d.parent_id).first():
        raise HTTPException(400, "Сначала создайте папку и выберите её, потом добавляйте файл.")
    sz = d.extra1
    if d.extra2 and d.extra2.startswith("http"): sz = get_file_size(d.extra2)
    f = DBFile(id="fi_"+str(uuid.uuid4())[:8], folder_id=d.parent_id, name=d.name, size=sz, url=d.extra2)
    db.add(f); db.commit(); return {"id": f.id}

@app.put("/api/files/{f_id}")
def u_fil(f_id: str, d: ItemUpdate, db: Session = Depends(get_db), _ = Depends(verify_admin)):
    f = db.query(DBFile).filter(DBFile.id == f_id).first()
    if f:
        if d.name is not None: f.name = d.name
        if d.extra1 is not None: f.size = d.extra1
        if d.extra2 is not None: f.url = d.extra2; f.size = get_file_size(d.extra2)
        if d.extra3 is not None: f.img = d.extra3
        db.commit()
    return {"ok": True}

@app.delete("/api/files/{f_id}")
def d_fil(f_id: str, db: Session = Depends(get_db), _ = Depends(verify_admin)):
    f = db.query(DBFile).filter(DBFile.id == f_id).first()
    if f:
        if "/api/uploads/" in f.url:
            try: os.remove(f"uploads/{f.url.split('/')[-1]}")
            except: pass
        db.delete(f); db.commit()
    return {"ok": True}

# --- ЧАНКОВАЯ ЗАГРУЗКА БОЛЬШИХ ФАЙЛОВ ---
@app.post("/api/files/upload_chunk")
def upload_chunk(
    file: UploadFile = File(...), 
    filename: str = Form(...), 
    chunk_index: int = Form(...), 
    total_chunks: int = Form(...), 
    parent_id: str = Form(""), 
    db: Session = Depends(get_db), 
    _ = Depends(verify_admin)
):
    # новые версии FastAPI считают пустое поле отсутствующим — проверяем папку сами и пишем понятную ошибку
    if not parent_id or not db.query(DBFolder).filter(DBFolder.id == parent_id).first():
        raise HTTPException(400, "Сначала создайте папку и выберите её, потом загружайте файл.")
    safe_filename = os.path.basename(filename).replace(' ', '_')
    temp_location = f"uploads/{safe_filename}.part"
    final_location = f"uploads/{safe_filename}"
    
    # Добавляем кусок к временному файлу
    mode = "ab" if chunk_index > 0 else "wb"
    with open(temp_location, mode) as f:
        shutil.copyfileobj(file.file, f)
        
    # Если это последний кусок — сохраняем!
    if chunk_index == total_chunks - 1:
        os.rename(temp_location, final_location)
        sz = os.path.getsize(final_location)
        size_str = "0 B"
        for x in ['B', 'KB', 'MB', 'GB']:
            if sz < 1024.0: 
                size_str = f"{sz:.1f} {x}"
                break
            sz /= 1024.0
            
        file_url = f"{SITE_API}/uploads/{safe_filename}"
        f_db = DBFile(id="fi_"+str(uuid.uuid4())[:8], folder_id=parent_id, name=filename, size=size_str, url=file_url)
        db.add(f_db)
        db.commit()
        return {"status": "done", "id": f_db.id, "url": file_url}
    
    return {"status": "chunk_ok"}


# --- МАРШРУТЫ ДЛЯ ОТЗЫВОВ ---
# --- автор отзыва: публичный профиль независимо от имени, которое он написал в отзыве ---
def mask_tg(tg: str) -> str:
    """@ivan_petrov -> @iva***ov: видно, что это один и тот же человек, но контакт не раскрыт"""
    t = (tg or "").lstrip("@")
    if len(t) <= 4: return "@" + (t[:1] + "***" if t else "клиент")
    return "@" + t[:3] + "***" + t[-2:]

def author_of(wallet_id: str, db: Session, cache: dict):
    """(вид, публичное имя, пользователь или None) по бонусному счёту автора"""
    if not wallet_id: return None, None, None
    if wallet_id in cache: return cache[wallet_id]
    res = (None, None, None)
    if wallet_id.startswith("g:"): res = ("guest", wallet_id[2:], None)
    elif wallet_id.startswith("u:"):
        u = db.query(DBUser).filter(DBUser.email == wallet_id[2:]).first()
        if u: res = ("user", mask_tg(u.tg), u)
    cache[wallet_id] = res
    return res

@app.get("/api/reviews")
def get_reviews(x_admin_token: str = Header(None), db: Session = Depends(get_db)):
    is_admin = x_admin_token == ADMIN_TOKEN
    if is_admin: reviews = db.query(DBReview).order_by(DBReview.timestamp.desc()).all()
    else: reviews = db.query(DBReview).filter(DBReview.status == "approved").order_by(DBReview.timestamp.desc()).all()
    cache, out = {}, []
    for r in reviews:
        kind, public, _u = author_of(r.wallet_id, db, cache)
        out.append({"id": r.id, "name": r.name, "text": r.text, "rating": r.rating, "photo_url": r.photo_url, "status": r.status,
                    "date": r.timestamp, "author_kind": kind, "author": public})
    return out

@app.get("/api/reviews/{r_id}/author")
def review_author(r_id: str, x_admin_token: str = Header(None), db: Session = Depends(get_db)):
    """профиль автора отзыва: кто он на самом деле, сколько отзывов и выполненных заказов"""
    is_admin = x_admin_token == ADMIN_TOKEN
    r = db.query(DBReview).filter(DBReview.id == r_id).first()
    if not r or (r.status != "approved" and not is_admin): raise HTTPException(404, "Отзыв не найден.")
    kind, public, u = author_of(r.wallet_id, db, {})
    if not kind: return {"author_kind": None}
    w = db.query(DBWallet).filter(DBWallet.id == r.wallet_id).first()
    reviews = db.query(DBReview).filter(DBReview.wallet_id == r.wallet_id, DBReview.status == "approved").order_by(DBReview.timestamp.desc()).all()
    if kind == "user": orders_q = db.query(DBOrder).filter_by(owner_ref="u:" + u.account_id)
    else: orders_q = db.query(DBOrder).filter(DBOrder.guest_id == public)
    done = orders_q.filter(DBOrder.status == "done").count()
    names = []
    for x in reviews:
        if x.name and x.name not in names: names.append(x.name)
    res = {"author_kind": kind, "author": public, "since": (w.created if w else r.timestamp),
           "reviews": len(reviews), "orders_done": done, "names": names[:5],
           "last_reviews": [{"id": x.id, "rating": x.rating, "text": (x.text or "")[:160], "date": x.timestamp} for x in reviews[:3]]}
    if is_admin: res["admin"] = {"tg": u.tg if u else None, "email": u.email if u and not u.password.startswith("!") else None, "chips": (w.balance if w else 0)}
    return res

@app.post("/api/reviews")
def create_review(request: Request, name: str = Form(...), text: str = Form(...), rating: int = Form(...), photo: UploadFile = File(None), x_admin_token: str = Header(None),
                  email: str = Form(""), session: str = Form(""), guest_id: str = Form(""), guest_key: str = Form(""), db: Session = Depends(get_db)):
    require_site_open(db, x_admin_token)
    if guard_review: guard_review(request, name, text)  # мат/спам -> отказ и автобан
    w = get_wallet(db, WalletAuth(email=email, session=session, guest_id=guest_id, guest_key=guest_key))  # кому начислить чипы
    photo_url = None
    if photo:
        ext = photo.filename.split('.')[-1]
        filename = f"rev_{uuid.uuid4().hex[:8]}.{ext}"
        file_location = f"uploads/{filename}"
        with open(file_location, "wb+") as f: shutil.copyfileobj(photo.file, f)
        photo_url = f"{SITE_API}/uploads/{filename}"

    r = DBReview(id="rev_" + str(uuid.uuid4())[:8], name=name, text=text, rating=rating, photo_url=photo_url, status="pending", timestamp=time.time(),
                 wallet_id=(w.id if w else None), chips_awarded=0)
    db.add(r); db.commit()
    
    try: requests.post(f"https://api.telegram.org/bot{TG_BOT_TOKEN}/sendMessage", json={"chat_id": ORDERS_CHAT, "text": f"⭐️ НОВЫЙ ОТЗЫВ НА ПРОВЕРКУ!\nОт: {name}\nОценка: {rating}/5\nТекст: {text}" + (f"\n🪙 После одобрения автору начислится {CHIPS_PER_REVIEW} чипов" if w else "")})
    except: pass
    return {"status": "ok"}

@app.put("/api/reviews/{r_id}/approve")
def approve_review(r_id: str, db: Session = Depends(get_db), _ = Depends(verify_admin)):
    db.execute(text("BEGIN IMMEDIATE"))
    r = db.get(DBReview, r_id)
    if r:
        r.status = "approved"
        if r.wallet_id and not r.chips_awarded:   # чипы за отзыв — один раз
            r.chips_awarded = 1
            add_chips(db, r.wallet_id, CHIPS_PER_REVIEW, "review", r.id, commit=False)
        db.commit()
    return {"status": "ok"}

@app.delete("/api/reviews/{r_id}")
def delete_review(r_id: str, db: Session = Depends(get_db), _ = Depends(verify_admin)):
    r = db.query(DBReview).filter(DBReview.id == r_id).first()
    if r:
        if r.photo_url and "/api/uploads/" in r.photo_url:
            try: os.remove(f"uploads/{r.photo_url.split('/')[-1]}")
            except: pass
        db.delete(r); db.commit()
    return {"status": "ok"}
