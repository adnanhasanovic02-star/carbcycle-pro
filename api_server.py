#!/usr/bin/env python3
"""CarbCycle Pro v2 — FastAPI backend with auth and check-ins."""
import hashlib
import json
import os
import secrets
import sqlite3
import urllib.parse
import urllib.request
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel

try:
    from anthropic import Anthropic
except Exception:  # pragma: no cover
    Anthropic = None

DB_PATH = str(Path(__file__).with_name("data.db"))
INDEX_PATH = str(Path(__file__).with_name("index.html"))

LOCAL_FOOD_DB = [
    {"name": "Chicken Breast (raw)", "barcode": "", "protein_100g": 23.0, "fat_100g": 1.9, "carbs_100g": 0.0, "kcal_100g": 110},
    {"name": "Rice (cooked)", "barcode": "", "protein_100g": 2.7, "fat_100g": 0.3, "carbs_100g": 28.0, "kcal_100g": 130},
    {"name": "Oats", "barcode": "4000159009194", "protein_100g": 13.5, "fat_100g": 7.0, "carbs_100g": 58.0, "kcal_100g": 370},
    {"name": "Egg (whole)", "barcode": "", "protein_100g": 12.6, "fat_100g": 10.6, "carbs_100g": 1.1, "kcal_100g": 143},
    {"name": "Skyr (plain)", "barcode": "", "protein_100g": 11.0, "fat_100g": 0.2, "carbs_100g": 4.0, "kcal_100g": 63},
    {"name": "Olive Oil", "barcode": "", "protein_100g": 0.0, "fat_100g": 100.0, "carbs_100g": 0.0, "kcal_100g": 884},
    {"name": "Banana", "barcode": "", "protein_100g": 1.1, "fat_100g": 0.3, "carbs_100g": 23.0, "kcal_100g": 89},
    {"name": "Potato (boiled)", "barcode": "", "protein_100g": 2.0, "fat_100g": 0.1, "carbs_100g": 17.0, "kcal_100g": 77},
    {"name": "Salmon", "barcode": "", "protein_100g": 20.0, "fat_100g": 13.0, "carbs_100g": 0.0, "kcal_100g": 208},
    {"name": "Almonds", "barcode": "", "protein_100g": 21.0, "fat_100g": 50.0, "carbs_100g": 22.0, "kcal_100g": 579},
]


def get_db():
    db = sqlite3.connect(DB_PATH, check_same_thread=False)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA journal_mode=WAL")
    return db


def init_db(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            email TEXT UNIQUE,
            password_salt TEXT,
            password_hash TEXT,
            display_name TEXT,
            role TEXT DEFAULT 'user',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS sessions (
            token TEXT PRIMARY KEY,
            user_id INTEGER,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS subscriptions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            visitor_id TEXT,
            plan TEXT DEFAULT 'free',
            status TEXT DEFAULT 'active',
            trial_ends_at TEXT,
            current_period_end TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS usage_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            visitor_id TEXT,
            event_type TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS profiles (
            visitor_id TEXT PRIMARY KEY,
            name TEXT,
            gender TEXT,
            age INTEGER,
            height_cm REAL,
            weight_kg REAL,
            body_fat REAL,
            activity_level TEXT,
            goal TEXT,
            weekly_change_kg REAL DEFAULT 0.0,
            max_deficit_percent REAL DEFAULT 20.0,
            training_days INTEGER,
            training_weekdays TEXT,
            training_time TEXT,
            daily_steps_goal INTEGER DEFAULT 10000,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS food_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            visitor_id TEXT,
            date TEXT,
            meal_name TEXT,
            protein REAL,
            fat REAL,
            carbs REAL,
            calories REAL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS food_favorites (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            visitor_id TEXT,
            name TEXT,
            brand TEXT,
            barcode TEXT,
            protein_100g REAL,
            fat_100g REAL,
            carbs_100g REAL,
            kcal_100g REAL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS workout_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            visitor_id TEXT,
            date TEXT,
            workout_type TEXT,
            duration_min INTEGER,
            exercises TEXT,
            notes TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS daily_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            visitor_id TEXT,
            date TEXT,
            weight REAL,
            steps INTEGER,
            note TEXT,
            auto_summary TEXT,
            energy INTEGER,
            motivation INTEGER,
            stress INTEGER,
            recovery INTEGER,
            adherence INTEGER,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        CREATE UNIQUE INDEX IF NOT EXISTS ux_daily_visitor_date ON daily_log(visitor_id, date);
    """)
    for stmt in [
        "ALTER TABLE users ADD COLUMN role TEXT DEFAULT 'user'",
        "ALTER TABLE profiles ADD COLUMN weekly_change_kg REAL DEFAULT 0.0",
        "ALTER TABLE profiles ADD COLUMN max_deficit_percent REAL DEFAULT 20.0",
        "ALTER TABLE daily_log ADD COLUMN auto_summary TEXT",
        "ALTER TABLE daily_log ADD COLUMN energy INTEGER",
        "ALTER TABLE daily_log ADD COLUMN motivation INTEGER",
        "ALTER TABLE daily_log ADD COLUMN stress INTEGER",
        "ALTER TABLE daily_log ADD COLUMN recovery INTEGER",
        "ALTER TABLE daily_log ADD COLUMN adherence INTEGER",
    ]:
        try:
            db.execute(stmt)
        except sqlite3.OperationalError:
            pass
    db.commit()


db = get_db()
init_db(db)


@asynccontextmanager
async def lifespan(app):
    yield
    db.close()


app = FastAPI(lifespan=lifespan)
cors_origins_raw = os.environ.get("CORS_ORIGINS", "*").strip()
if cors_origins_raw == "*":
    cors_origins = ["*"]
else:
    cors_origins = [o.strip() for o in cors_origins_raw.split(",") if o.strip()]
app.add_middleware(CORSMiddleware, allow_origins=cors_origins, allow_methods=["*"], allow_headers=["*"])


@app.get("/")
def serve_home():
    return FileResponse(INDEX_PATH)


@app.get("/index.html")
def serve_index():
    return FileResponse(INDEX_PATH)


@app.get("/healthz")
def healthz():
    return {"ok": True, "service": "carbcycle-pro"}


def vid(request: Request) -> str:
    return request.headers.get("x-user-id", "default")


def _hash_password(password: str, salt: str) -> str:
    raw = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 120000)
    return raw.hex()


def _require_auth(request: Request) -> str:
    auth = request.headers.get("authorization", "")
    if not auth.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing token")
    token = auth.split(" ", 1)[1].strip()
    row = db.execute("SELECT user_id FROM sessions WHERE token=?", [token]).fetchone()
    if not row:
        raise HTTPException(status_code=401, detail="Invalid token")
    return str(row["user_id"])


def _get_subscription(v: str):
    row = db.execute(
        "SELECT * FROM subscriptions WHERE visitor_id=? ORDER BY id DESC LIMIT 1",
        [v],
    ).fetchone()
    if row:
        return dict(row)
    trial_end = (datetime.utcnow() + timedelta(days=7)).isoformat() + "Z"
    db.execute(
        "INSERT INTO subscriptions (visitor_id,plan,status,trial_ends_at,current_period_end) VALUES (?,?,?,?,?)",
        [v, "free", "active", trial_end, trial_end],
    )
    db.commit()
    row = db.execute("SELECT * FROM subscriptions WHERE visitor_id=? ORDER BY id DESC LIMIT 1", [v]).fetchone()
    return dict(row) if row else None


def _record_usage(v: str, event_type: str):
    db.execute("INSERT INTO usage_events (visitor_id,event_type) VALUES (?,?)", [v, event_type])
    db.commit()


def _usage_today(v: str, event_type: str) -> int:
    row = db.execute(
        "SELECT COUNT(*) AS c FROM usage_events WHERE visitor_id=? AND event_type=? AND date(created_at)=date('now')",
        [v, event_type],
    ).fetchone()
    return int(row["c"] or 0)


def _is_admin(v: str) -> bool:
    row = db.execute("SELECT role FROM users WHERE id=?", [v]).fetchone()
    return bool(row and row["role"] == "admin")


def _require_admin(request: Request) -> str:
    v = _require_auth(request)
    if not _is_admin(v):
        raise HTTPException(status_code=403, detail="Admin privileges required")
    return v


class RegisterIn(BaseModel):
    email: str
    password: str
    display_name: str = ""


class LoginIn(BaseModel):
    email: str
    password: str


@app.post("/api/auth/register")
def register_user(data: RegisterIn):
    email = data.email.strip().lower()
    if "@" not in email or len(data.password) < 8:
        raise HTTPException(status_code=400, detail="Invalid email or password too short")
    salt = secrets.token_hex(16)
    pwd_hash = _hash_password(data.password, salt)
    count_row = db.execute("SELECT COUNT(*) AS c FROM users").fetchone()
    users_count = int(count_row["c"] or 0)
    admin_email = (os.environ.get("ADMIN_EMAIL") or "").strip().lower()
    role = "admin" if users_count == 0 or (admin_email and email == admin_email) else "user"
    try:
        cur = db.execute(
            "INSERT INTO users (email,password_salt,password_hash,display_name,role) VALUES (?,?,?,?,?)",
            [email, salt, pwd_hash, data.display_name.strip() or email.split("@")[0], role],
        )
        db.commit()
    except sqlite3.IntegrityError:
        raise HTTPException(status_code=409, detail="Email already exists")
    token = secrets.token_urlsafe(32)
    db.execute("INSERT INTO sessions (token,user_id) VALUES (?,?)", [token, cur.lastrowid])
    db.commit()
    return {"token": token, "user_id": str(cur.lastrowid), "display_name": data.display_name or email.split("@")[0], "role": role}


@app.post("/api/auth/login")
def login_user(data: LoginIn):
    email = data.email.strip().lower()
    row = db.execute("SELECT * FROM users WHERE email=?", [email]).fetchone()
    if not row:
        raise HTTPException(status_code=401, detail="Invalid credentials")
    if _hash_password(data.password, row["password_salt"]) != row["password_hash"]:
        raise HTTPException(status_code=401, detail="Invalid credentials")
    token = secrets.token_urlsafe(32)
    db.execute("INSERT INTO sessions (token,user_id) VALUES (?,?)", [token, row["id"]])
    db.commit()
    return {"token": token, "user_id": str(row["id"]), "display_name": row["display_name"], "role": row["role"] or "user"}


@app.get("/api/auth/me")
def auth_me(request: Request):
    user_id = _require_auth(request)
    row = db.execute("SELECT id,email,display_name,role FROM users WHERE id=?", [user_id]).fetchone()
    if not row:
        raise HTTPException(status_code=401, detail="User not found")
    sub = _get_subscription(str(user_id))
    return {"user": dict(row), "subscription": sub}


@app.post("/api/auth/logout")
def auth_logout(request: Request):
    auth = request.headers.get("authorization", "")
    token = auth.split(" ", 1)[1].strip() if auth.startswith("Bearer ") else ""
    if token:
        db.execute("DELETE FROM sessions WHERE token=?", [token])
        db.commit()
    return {"ok": True}


@app.get("/api/billing/plans")
def billing_plans():
    return {
        "plans": [
            {"id": "free", "name": "Free", "price_month_eur": 0, "features": ["Basic tracking", "Food DB search", "3 AI meals/day"]},
            {"id": "pro", "name": "Pro", "price_month_eur": 9.99, "features": ["Unlimited AI meals", "Advanced insights", "Priority features"]},
        ]
    }


@app.get("/api/billing/subscription")
def billing_subscription(request: Request):
    v = _require_auth(request)
    sub = _get_subscription(v)
    if _is_admin(v):
        sub["plan"] = "pro"
    return {"subscription": sub}


class BillingUpgradeIn(BaseModel):
    plan: str = "pro"


@app.post("/api/billing/upgrade-demo")
def billing_upgrade_demo(request: Request, body: BillingUpgradeIn):
    v = _require_auth(request)
    plan = "pro" if body.plan == "pro" else "free"
    period_end = (datetime.utcnow() + timedelta(days=30)).isoformat() + "Z"
    db.execute(
        "INSERT INTO subscriptions (visitor_id,plan,status,trial_ends_at,current_period_end) VALUES (?,?,?,?,?)",
        [v, plan, "active", None, period_end],
    )
    db.commit()
    return {"ok": True, "subscription": _get_subscription(v)}


class AdminSetRoleIn(BaseModel):
    email: str
    role: str


@app.get("/api/admin/users")
def admin_users(request: Request):
    _require_admin(request)
    rows = db.execute("SELECT id,email,display_name,role,created_at FROM users ORDER BY id DESC").fetchall()
    return {"items": [dict(r) for r in rows]}


@app.post("/api/admin/set-role")
def admin_set_role(request: Request, body: AdminSetRoleIn):
    _require_admin(request)
    role = "admin" if body.role == "admin" else "user"
    email = body.email.strip().lower()
    db.execute("UPDATE users SET role=? WHERE lower(email)=?", [role, email])
    db.commit()
    row = db.execute("SELECT id,email,display_name,role FROM users WHERE lower(email)=?", [email]).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="User not found")
    return {"ok": True, "user": dict(row)}


class ProfileIn(BaseModel):
    name: str
    gender: str
    age: int
    height_cm: float
    weight_kg: float
    body_fat: float
    activity_level: str
    goal: str
    weekly_change_kg: float = 0.0
    max_deficit_percent: float = 20.0
    training_days: int
    training_weekdays: str
    training_time: str
    daily_steps_goal: int = 10000


@app.get("/api/profile")
def get_profile(request: Request):
    v = _require_auth(request)
    row = db.execute("SELECT * FROM profiles WHERE visitor_id=?", [v]).fetchone()
    if not row:
        return {"exists": False}
    return {"exists": True, "profile": dict(row)}


@app.post("/api/profile")
def save_profile(request: Request, p: ProfileIn):
    v = _require_auth(request)
    db.execute(
        """INSERT OR REPLACE INTO profiles
        (visitor_id,name,gender,age,height_cm,weight_kg,body_fat,activity_level,goal,weekly_change_kg,max_deficit_percent,training_days,training_weekdays,training_time,daily_steps_goal)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        [
            v,
            p.name,
            p.gender,
            p.age,
            p.height_cm,
            p.weight_kg,
            p.body_fat,
            p.activity_level,
            p.goal,
            p.weekly_change_kg,
            p.max_deficit_percent,
            p.training_days,
            p.training_weekdays,
            p.training_time,
            p.daily_steps_goal,
        ],
    )
    db.commit()
    return {"ok": True}


class FoodIn(BaseModel):
    date: str
    meal_name: str
    protein: float = 0
    fat: float = 0
    carbs: float = 0
    calories: float = 0


class FoodFavoriteIn(BaseModel):
    name: str
    brand: str = ""
    barcode: str = ""
    protein_100g: float = 0
    fat_100g: float = 0
    carbs_100g: float = 0
    kcal_100g: float = 0


def _dedupe_foods(items):
    seen = set()
    out = []
    for it in items:
        key = ((it.get("barcode") or "").strip(), (it.get("name") or "").strip().lower(), (it.get("brand") or "").strip().lower())
        if key in seen:
            continue
        seen.add(key)
        out.append(it)
    return out


@app.get("/api/foods/search")
def search_foods(request: Request, q: str):
    _require_auth(request)
    query = (q or "").strip().lower()
    if len(query) < 2:
        return {"items": []}
    items = []
    v = vid(request)
    # User favorites first
    fav_rows = db.execute(
        """SELECT name, brand, barcode, protein_100g, fat_100g, carbs_100g, kcal_100g
           FROM food_favorites WHERE visitor_id=? AND (LOWER(name) LIKE ? OR LOWER(brand) LIKE ?)
           ORDER BY id DESC LIMIT 20""",
        [v, f"%{query}%", f"%{query}%"],
    ).fetchall()
    items.extend([dict(r) | {"source": "favorite"} for r in fav_rows])
    # Primary source: OpenFoodFacts (real-world crowd database with brands/barcodes)
    try:
        params = urllib.parse.urlencode({"search_terms": query, "page_size": 30, "json": 1})
        url = f"https://world.openfoodfacts.org/cgi/search.pl?{params}"
        with urllib.request.urlopen(url, timeout=8) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        for p in data.get("products", []):
            nutr = p.get("nutriments", {})
            name = p.get("product_name") or p.get("product_name_en") or p.get("generic_name") or ""
            if not name:
                continue
            item = {
                "name": name,
                "brand": p.get("brands", ""),
                "barcode": p.get("code", ""),
                "protein_100g": float(nutr.get("proteins_100g") or 0),
                "fat_100g": float(nutr.get("fat_100g") or 0),
                "carbs_100g": float(nutr.get("carbohydrates_100g") or 0),
                "kcal_100g": float(nutr.get("energy-kcal_100g") or 0),
            }
            # Keep only products with useful nutrition info
            if item["protein_100g"] == 0 and item["fat_100g"] == 0 and item["carbs_100g"] == 0 and item["kcal_100g"] == 0:
                continue
            items.append(item | {"source": "openfoodfacts"})
        if items:
            merged = _dedupe_foods(items)
            return {"items": merged[:20], "source": "multi"}
    except Exception:
        pass

    # Fallback: local static foods if remote API unavailable
    matches = [f | {"brand": "", "source": "local-fallback"} for f in LOCAL_FOOD_DB if query in f["name"].lower()]
    merged = _dedupe_foods(items + matches)
    return {"items": merged[:20], "source": "local-fallback"}


@app.get("/api/foods/barcode/{code}")
def food_by_barcode(request: Request, code: str):
    _require_auth(request)
    v = vid(request)
    fav = db.execute(
        """SELECT name, brand, barcode, protein_100g, fat_100g, carbs_100g, kcal_100g
           FROM food_favorites WHERE visitor_id=? AND barcode=? ORDER BY id DESC LIMIT 1""",
        [v, code],
    ).fetchone()
    if fav:
        return {"found": True, "item": dict(fav), "source": "favorite"}
    local = next((f for f in LOCAL_FOOD_DB if f.get("barcode") == code), None)
    if local:
        return {"found": True, "item": local, "source": "local-fallback"}

    # OpenFoodFacts fallback
    try:
        url = f"https://world.openfoodfacts.org/api/v2/product/{urllib.parse.quote(code)}.json"
        with urllib.request.urlopen(url, timeout=5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        product = data.get("product", {})
        nutr = product.get("nutriments", {})
        name = product.get("product_name") or product.get("product_name_en") or f"Barcode {code}"
        item = {
            "name": name,
            "brand": product.get("brands", ""),
            "barcode": code,
            "protein_100g": float(nutr.get("proteins_100g") or 0),
            "fat_100g": float(nutr.get("fat_100g") or 0),
            "carbs_100g": float(nutr.get("carbohydrates_100g") or 0),
            "kcal_100g": float(nutr.get("energy-kcal_100g") or 0),
        }
        if item["protein_100g"] == 0 and item["fat_100g"] == 0 and item["carbs_100g"] == 0 and item["kcal_100g"] == 0:
            return {"found": False}
        return {"found": True, "item": item, "source": "openfoodfacts"}
    except Exception:
        return {"found": False}


@app.get("/api/foods/recent")
def foods_recent(request: Request, limit: int = 20):
    _require_auth(request)
    rows = db.execute(
        """
        SELECT meal_name AS name, '' AS brand, '' AS barcode,
               AVG(protein) AS protein_100g, AVG(fat) AS fat_100g, AVG(carbs) AS carbs_100g, AVG(calories) AS kcal_100g
        FROM food_log
        WHERE visitor_id=?
        GROUP BY meal_name
        ORDER BY MAX(created_at) DESC
        LIMIT ?
        """,
        [vid(request), max(1, min(limit, 100))],
    ).fetchall()
    return {"items": [dict(r) | {"source": "recent"} for r in rows]}


@app.get("/api/foods/favorites")
def foods_favorites(request: Request, limit: int = 50):
    _require_auth(request)
    rows = db.execute(
        """SELECT id, name, brand, barcode, protein_100g, fat_100g, carbs_100g, kcal_100g
           FROM food_favorites WHERE visitor_id=? ORDER BY id DESC LIMIT ?""",
        [vid(request), max(1, min(limit, 200))],
    ).fetchall()
    return {"items": [dict(r) for r in rows]}


@app.post("/api/foods/favorites")
def foods_favorites_add(request: Request, item: FoodFavoriteIn):
    _require_auth(request)
    db.execute(
        """INSERT INTO food_favorites
           (visitor_id, name, brand, barcode, protein_100g, fat_100g, carbs_100g, kcal_100g)
           VALUES (?,?,?,?,?,?,?,?)""",
        [vid(request), item.name, item.brand, item.barcode, item.protein_100g, item.fat_100g, item.carbs_100g, item.kcal_100g],
    )
    db.commit()
    return {"ok": True}


@app.delete("/api/foods/favorites/{fav_id}")
def foods_favorites_delete(request: Request, fav_id: int):
    _require_auth(request)
    db.execute("DELETE FROM food_favorites WHERE id=? AND visitor_id=?", [fav_id, vid(request)])
    db.commit()
    return {"ok": True}


@app.get("/api/insights")
def get_insights(request: Request):
    _require_auth(request)
    v = vid(request)
    profile = db.execute("SELECT * FROM profiles WHERE visitor_id=?", [v]).fetchone()
    daily = db.execute("SELECT * FROM daily_log WHERE visitor_id=? ORDER BY date DESC LIMIT 14", [v]).fetchall()
    foods = db.execute("SELECT * FROM food_log WHERE visitor_id=? ORDER BY date DESC LIMIT 300", [v]).fetchall()
    workouts = db.execute("SELECT * FROM workout_log WHERE visitor_id=? ORDER BY date DESC LIMIT 60", [v]).fetchall()

    tips = []
    if profile:
        steps_goal = int(profile["daily_steps_goal"] or 10000)
        step_entries = [int(d["steps"] or 0) for d in daily if d["steps"] is not None]
        if step_entries:
            avg_steps = sum(step_entries) / len(step_entries)
            if avg_steps < steps_goal * 0.8:
                tips.append(f"Average steps are {int(avg_steps)}. Try adding 2x 10-minute walks to approach your {steps_goal} goal.")
            else:
                tips.append(f"Great consistency: average steps {int(avg_steps)} / {steps_goal}.")
    if workouts:
        total_min = sum(int(w["duration_min"] or 0) for w in workouts[:20])
        if total_min < 180:
            tips.append("Training volume in recent sessions is a bit low. Aim for at least 180+ minutes/week.")
        else:
            tips.append("Solid training volume lately. Keep progressive overload steady.")
    if foods:
        recent_food = foods[:100]
        avg_kcal = sum(float(f["calories"] or 0) for f in recent_food) / max(1, len(recent_food))
        tips.append(f"Recent average per food entry: {int(avg_kcal)} kcal. Log complete meals for more accurate daily totals.")
    if not tips:
        tips = ["Start logging food, workouts and daily check-ins to unlock smarter insights."]
    return {"tips": tips[:4]}


@app.get("/api/export")
def export_all_data(request: Request):
    _require_auth(request)
    v = vid(request)
    profile = db.execute("SELECT * FROM profiles WHERE visitor_id=?", [v]).fetchone()
    foods = db.execute("SELECT * FROM food_log WHERE visitor_id=? ORDER BY date DESC, id DESC", [v]).fetchall()
    workouts = db.execute("SELECT * FROM workout_log WHERE visitor_id=? ORDER BY date DESC, id DESC", [v]).fetchall()
    daily = db.execute("SELECT * FROM daily_log WHERE visitor_id=? ORDER BY date DESC", [v]).fetchall()
    favorites = db.execute("SELECT * FROM food_favorites WHERE visitor_id=? ORDER BY id DESC", [v]).fetchall()
    return {
        "exported_at": datetime.utcnow().isoformat() + "Z",
        "profile": dict(profile) if profile else None,
        "food_log": [dict(r) for r in foods],
        "workout_log": [dict(r) for r in workouts],
        "daily_log": [dict(r) for r in daily],
        "food_favorites": [dict(r) for r in favorites],
    }


@app.get("/api/food")
def get_food(request: Request, date: Optional[str] = None, limit: int = 200):
    _require_auth(request)
    if date:
        rows = db.execute("SELECT * FROM food_log WHERE visitor_id=? AND date=? ORDER BY id", [vid(request), date]).fetchall()
    else:
        rows = db.execute(
            "SELECT * FROM food_log WHERE visitor_id=? ORDER BY date DESC, id DESC LIMIT ?",
            [vid(request), max(1, min(limit, 2000))],
        ).fetchall()
    return [dict(r) for r in rows]


@app.post("/api/food")
def add_food(request: Request, f: FoodIn):
    _require_auth(request)
    cal = f.calories if f.calories > 0 else f.protein * 4 + f.fat * 9 + f.carbs * 4
    cur = db.execute(
        "INSERT INTO food_log (visitor_id,date,meal_name,protein,fat,carbs,calories) VALUES (?,?,?,?,?,?,?)",
        [vid(request), f.date, f.meal_name, f.protein, f.fat, f.carbs, cal],
    )
    db.commit()
    return {"id": cur.lastrowid}


@app.delete("/api/food/{food_id}")
def delete_food(request: Request, food_id: int):
    _require_auth(request)
    db.execute("DELETE FROM food_log WHERE id=? AND visitor_id=?", [food_id, vid(request)])
    db.commit()
    return {"deleted": food_id}


class WorkoutIn(BaseModel):
    date: str
    workout_type: str
    duration_min: int = 0
    exercises: str = ""
    notes: str = ""


@app.get("/api/workouts")
def get_workouts(request: Request, date: Optional[str] = None, limit: int = 200):
    _require_auth(request)
    if date:
        rows = db.execute("SELECT * FROM workout_log WHERE visitor_id=? AND date=? ORDER BY id", [vid(request), date]).fetchall()
    else:
        rows = db.execute(
            "SELECT * FROM workout_log WHERE visitor_id=? ORDER BY date DESC, id DESC LIMIT ?",
            [vid(request), max(1, min(limit, 2000))],
        ).fetchall()
    return [dict(r) for r in rows]


@app.post("/api/workouts")
def add_workout(request: Request, w: WorkoutIn):
    _require_auth(request)
    cur = db.execute(
        "INSERT INTO workout_log (visitor_id,date,workout_type,duration_min,exercises,notes) VALUES (?,?,?,?,?,?)",
        [vid(request), w.date, w.workout_type, w.duration_min, w.exercises, w.notes],
    )
    db.commit()
    return {"id": cur.lastrowid}


@app.delete("/api/workouts/{wid}")
def delete_workout(request: Request, wid: int):
    _require_auth(request)
    db.execute("DELETE FROM workout_log WHERE id=? AND visitor_id=?", [wid, vid(request)])
    db.commit()
    return {"deleted": wid}


@app.get("/api/workouts/summary")
def workouts_summary(request: Request, days: int = 30):
    _require_auth(request)
    rows = db.execute(
        """
        SELECT workout_type, COUNT(*) AS sessions, COALESCE(SUM(duration_min),0) AS total_minutes
        FROM workout_log
        WHERE visitor_id=? AND date >= date('now', ?)
        GROUP BY workout_type
        ORDER BY sessions DESC, total_minutes DESC
        """,
        [vid(request), f"-{max(1, min(days, 365))} days"],
    ).fetchall()
    total = db.execute(
        "SELECT COUNT(*) AS sessions, COALESCE(SUM(duration_min),0) AS total_minutes FROM workout_log WHERE visitor_id=? AND date >= date('now', ?)",
        [vid(request), f"-{max(1, min(days, 365))} days"],
    ).fetchone()
    return {
        "days": max(1, min(days, 365)),
        "total_sessions": int(total["sessions"] or 0),
        "total_minutes": int(total["total_minutes"] or 0),
        "by_type": [dict(r) for r in rows],
    }


class DailyIn(BaseModel):
    date: str
    weight: Optional[float] = None
    steps: Optional[int] = None
    note: str = ""
    auto_summary: str = ""
    energy: Optional[int] = None
    motivation: Optional[int] = None
    stress: Optional[int] = None
    recovery: Optional[int] = None
    adherence: Optional[int] = None


@app.get("/api/daily")
def get_daily(request: Request, limit: int = 30):
    _require_auth(request)
    rows = db.execute("SELECT * FROM daily_log WHERE visitor_id=? ORDER BY date DESC LIMIT ?", [vid(request), limit]).fetchall()
    return [dict(r) for r in rows]


@app.post("/api/daily")
def save_daily(request: Request, d: DailyIn):
    _require_auth(request)
    db.execute(
        """INSERT INTO daily_log (visitor_id,date,weight,steps,note,auto_summary,energy,motivation,stress,recovery,adherence)
        VALUES (?,?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(visitor_id,date) DO UPDATE SET
            weight=excluded.weight,
            steps=excluded.steps,
            note=excluded.note,
            auto_summary=excluded.auto_summary,
            energy=excluded.energy,
            motivation=excluded.motivation,
            stress=excluded.stress,
            recovery=excluded.recovery,
            adherence=excluded.adherence""",
        [vid(request), d.date, d.weight, d.steps, d.note, d.auto_summary, d.energy, d.motivation, d.stress, d.recovery, d.adherence],
    )
    db.commit()
    return {"ok": True}


@app.get("/api/daily/checkup-status")
def daily_checkup_status(request: Request):
    _require_auth(request)
    rows = db.execute("SELECT date FROM daily_log WHERE visitor_id=? ORDER BY date ASC", [vid(request)]).fetchall()
    dates = [r["date"] for r in rows]
    if len(dates) < 1:
        return {"requires_checkup": False}
    today = datetime.utcnow().strftime("%Y-%m-%d")
    return {"requires_checkup": today not in dates}


class MealRequest(BaseModel):
    remaining_protein: float
    remaining_fat: float
    remaining_carbs: float
    remaining_calories: float
    meal_type: str = "any"
    preferences: str = ""
    language: str = "en"


def _fallback_meals(m: MealRequest):
    p = max(10, round(m.remaining_protein / 3))
    f = max(5, round(m.remaining_fat / 3))
    c = max(10, round(m.remaining_carbs / 3))
    kcal = max(150, round(m.remaining_calories / 3))
    return {
        "meals": [
            {
                "name": "Chicken Rice Bowl",
                "description": "Lean protein with easy carbs and veggies.",
                "ingredients": ["150-200g chicken breast", "100g rice", "mixed vegetables", "1 tsp olive oil"],
                "protein": p,
                "fat": f,
                "carbs": c,
                "calories": kcal,
                "tip": "Season generously and prep rice in bulk.",
            },
            {
                "name": "Skyr Oats Power Bowl",
                "description": "Fast high-protein meal for busy days.",
                "ingredients": ["300g skyr", "60g oats", "berries", "honey (optional)"],
                "protein": p,
                "fat": max(3, f - 2),
                "carbs": c,
                "calories": kcal,
                "tip": "Use frozen berries to save money.",
            },
            {
                "name": "Tuna Potato Plate",
                "description": "Budget-friendly post-workout option.",
                "ingredients": ["1 can tuna", "300g potatoes", "salad", "light yogurt sauce"],
                "protein": p,
                "fat": f,
                "carbs": c,
                "calories": kcal,
                "tip": "Boil extra potatoes for next day meal prep.",
            },
        ],
        "source": "fallback",
    }


@app.post("/api/ai/meals")
def ai_meals(request: Request, m: MealRequest):
    v = _require_auth(request)
    sub = _get_subscription(v)
    if _is_admin(v):
        sub["plan"] = "pro"
    if (sub or {}).get("plan") != "pro":
        used = _usage_today(v, "ai_meals")
        if used >= 3:
            raise HTTPException(status_code=403, detail="Free plan limit reached (3 AI meals/day). Upgrade to Pro.")
    _record_usage(v, "ai_meals")
    if Anthropic is None:
        return _fallback_meals(m)
    if not os.environ.get("ANTHROPIC_API_KEY"):
        return _fallback_meals(m)
    client = Anthropic()
    prompt = f"""You are a sports nutrition expert. The user has these remaining macros for today:
- Protein: {m.remaining_protein:.0f}g
- Fat: {m.remaining_fat:.0f}g
- Carbs: {m.remaining_carbs:.0f}g
- Calories: {m.remaining_calories:.0f} kcal

Meal type requested: {m.meal_type}
Preferences/dietary restrictions: {m.preferences if m.preferences else "None specified"}

Suggest 3 practical, delicious meals that fit these remaining macros. For each meal provide:
1. A short name
2. Brief description (1 sentence)
3. Simple ingredient list with approximate amounts
4. Macro breakdown (protein, fat, carbs, calories)
5. One quick prep tip

Respond in valid JSON format only, no markdown:
{{"meals": [
  {{"name": "...", "description": "...", "ingredients": ["..."], "protein": 0, "fat": 0, "carbs": 0, "calories": 0, "tip": "..."}}
]}}"""
    try:
        message = client.messages.create(
            model="claude_sonnet_4_6",
            max_tokens=1200,
            messages=[{"role": "user", "content": prompt}],
        )
    except Exception:
        return _fallback_meals(m)
    try:
        data = json.loads(message.content[0].text)
    except Exception:
        data = {"meals": [], "raw": message.content[0].text}
    return data


if __name__ == "__main__":
    import uvicorn

    port = int(os.environ.get("PORT", "8000"))
    uvicorn.run(app, host="0.0.0.0", port=port)
