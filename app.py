from flask import (Flask, render_template, request, redirect,
                   url_for, session, flash, jsonify, make_response)
from functools import lru_cache
import hashlib
from werkzeug.security import generate_password_hash, check_password_hash
import sqlite3, os, json, requests, secrets, string, threading
from datetime import datetime, timedelta
from functools import wraps
from email_utils import send_welcome_email, send_reset_email, send_weekly_summary, send_badge_email
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from flask_wtf.csrf import CSRFProtect, generate_csrf

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "carbontrack-local-fixed-key-2024")
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_SECURE"]   = False
app.config["SESSION_COOKIE_HTTPONLY"] = True

# Rate limiter
limiter = Limiter(
    get_remote_address,
    app=app,
    default_limits=["200 per day", "50 per hour"],
    storage_uri="memory://"
)

@app.before_request
def check_limiter():
    if app.config.get("TESTING", False):
        limiter.enabled = False
    else:
        limiter.enabled = True

# CSRF Protection
csrf = CSRFProtect(app)

DB_PATH = os.environ.get("DB_PATH", "carbon.db")
OPENROUTER_API_KEY = os.environ.get("OPENROUTER_API_KEY", "")
GOOGLE_CLIENT_ID = os.environ.get("GOOGLE_CLIENT_ID", "")
GOOGLE_CLIENT_SECRET = os.environ.get("GOOGLE_CLIENT_SECRET", "")
BASE_URL = os.environ.get("BASE_URL", "http://localhost:5000")

# ---------------------------------------------------------------------------
# Context processors
# ---------------------------------------------------------------------------

@app.context_processor
def inject_csrf():
    return dict(csrf_token=generate_csrf)

# ---------------------------------------------------------------------------
# DATABASE
# ---------------------------------------------------------------------------

def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn

def init_db():
    conn = get_db()
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            email TEXT UNIQUE NOT NULL,
            password TEXT,
            google_id TEXT,
            phone TEXT,
            avatar TEXT,
            bio TEXT,
            notify_weekly INTEGER DEFAULT 1,
            notify_badges INTEGER DEFAULT 1,
            dark_mode INTEGER DEFAULT 0,
            streak INTEGER DEFAULT 0,
            last_log_date TEXT,
            total_logs INTEGER DEFAULT 0,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS activity_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            date TEXT NOT NULL,
            transport_type TEXT DEFAULT 'walking_cycling',
            transport_km REAL DEFAULT 0,
            flights_hours REAL DEFAULT 0,
            diet_type TEXT DEFAULT 'vegetarian',
            food_waste TEXT DEFAULT 'none',
            electricity_kwh REAL DEFAULT 0,
            gas_usage TEXT DEFAULT 'none',
            shopping_items INTEGER DEFAULT 0,
            total_co2 REAL DEFAULT 0,
            ai_tips TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(user_id, date),
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS password_resets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            token TEXT UNIQUE NOT NULL,
            expires_at TEXT NOT NULL,
            used INTEGER DEFAULT 0,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS badges (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            badge_key TEXT NOT NULL,
            earned_at TEXT DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(user_id, badge_key),
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
        );

        CREATE INDEX IF NOT EXISTS idx_logs_user_date ON activity_logs(user_id, date);
        CREATE INDEX IF NOT EXISTS idx_resets_token ON password_resets(token);
    """)
    conn.commit()
    conn.close()

# ---------------------------------------------------------------------------
# AUTH HELPERS
# ---------------------------------------------------------------------------

def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if "user_id" not in session:
            flash("Please log in to continue.", "info")
            return redirect(url_for("login"))
        return f(*args, **kwargs)
    return decorated

def get_current_user():
    if "user_id" not in session:
        return None
    conn = get_db()
    user = conn.execute("SELECT * FROM users WHERE id = ?", (session["user_id"],)).fetchone()
    conn.close()
    return user

def generate_token(length=48):
    alphabet = string.ascii_letters + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(length))

# ---------------------------------------------------------------------------
# CO2 CALCULATION
# ---------------------------------------------------------------------------

TRANSPORT_FACTORS = {
    "car_petrol": 0.21, "car_diesel": 0.18, "car_electric": 0.05,
    "bike_motorbike": 0.11, "bus": 0.09, "train": 0.04, "walking_cycling": 0.0
}
DIET_FACTORS = {
    "vegan": 1.5, "vegetarian": 2.5, "pescatarian": 3.5,
    "meat_sometimes": 5.0, "meat_daily": 7.5
}
WASTE_FACTORS = {"none": 0, "a_little": 0.3, "moderate": 0.8, "a_lot": 1.5}
GAS_FACTORS   = {"none": 0, "low": 0.5, "medium": 1.2, "high": 2.5}

def calculate_co2(data):
    co2 = 0.0
    co2 += TRANSPORT_FACTORS.get(data.get("transport_type","walking_cycling"), 0) * float(data.get("transport_km", 0))
    co2 += float(data.get("flights_hours", 0)) * 90
    co2 += DIET_FACTORS.get(data.get("diet_type","vegetarian"), 2.5)
    co2 += WASTE_FACTORS.get(data.get("food_waste","none"), 0)
    co2 += float(data.get("electricity_kwh", 0)) * 0.82
    co2 += GAS_FACTORS.get(data.get("gas_usage","none"), 0)
    co2 += int(data.get("shopping_items", 0)) * 0.6
    return round(co2, 2)

# ---------------------------------------------------------------------------
# AI TIPS
# ---------------------------------------------------------------------------

def get_ai_tips(user_data, total_co2):
    key = _cache_key(user_data, total_co2)
    if key in _tips_cache:
        return _tips_cache[key]
    if not OPENROUTER_API_KEY:
        return get_fallback_tips(user_data, total_co2)
    prompt = f"""You are a carbon footprint reduction expert. Daily CO2 total: {total_co2} kg.
Activities: transport={user_data.get('transport_type')} {user_data.get('transport_km',0)}km,
flights={user_data.get('flights_hours',0)}h, diet={user_data.get('diet_type')},
food_waste={user_data.get('food_waste')}, electricity={user_data.get('electricity_kwh',0)}kWh,
gas={user_data.get('gas_usage')}, shopping={user_data.get('shopping_items',0)} items.
Give exactly 5 specific, actionable, personalized tips. Return ONLY a JSON array of 5 strings."""
    try:
        r = requests.post("https://openrouter.ai/api/v1/chat/completions",
            headers={"Authorization": f"Bearer {OPENROUTER_API_KEY}", "Content-Type": "application/json"},
            json={"model": "openai/gpt-4o", "messages": [{"role":"user","content":prompt}], "max_tokens": 600},
            timeout=30)
        content = r.json()["choices"][0]["message"]["content"].strip()
        content = content.replace("```json","").replace("```","").strip()
        tips = json.loads(content)[:5]
        if len(_tips_cache) < _cache_max:
            _tips_cache[key] = tips
        return tips
    except Exception as e:
        print(f"AI error: {e}")
        tips = get_fallback_tips(user_data, total_co2)
        if len(_tips_cache) < _cache_max:
            _tips_cache[key] = tips
        return tips

def get_fallback_tips(data, co2):
    tips = []
    t = data.get("transport_type","")
    if t in ["car_petrol","car_diesel"]:
        tips.append("Switch to public transport or carpool for your daily commute — this can cut transport emissions by up to 70%.")
    elif t == "car_electric":
        tips.append("Great choice with an EV! Charge during off-peak hours to use cleaner grid energy and reduce costs.")
    else:
        tips.append("Your low-carbon transport is already making a difference. Encourage friends to try the same.")

    d = data.get("diet_type","")
    if d in ["meat_daily","meat_sometimes"]:
        tips.append("Try one plant-based meal per day. Even one meat-free day per week saves roughly 0.5 kg CO2.")
    else:
        tips.append("Your plant-forward diet is one of the most impactful choices you make — keep it up.")

    if float(data.get("electricity_kwh",0)) > 5:
        tips.append("Your electricity use is above average. LED bulbs and unplugging idle devices can cut usage by 20%.")
    else:
        tips.append("Your electricity use is low. Keep appliances on power-saving mode to maintain this.")

    if data.get("food_waste") in ["moderate","a_lot"]:
        tips.append("Plan meals ahead to cut food waste — wasted food accounts for nearly 8% of global emissions.")
    else:
        tips.append("Your minimal food waste is excellent. Composting any scraps takes it even further.")

    if co2 > 15:
        tips.append(f"Your {co2} kg today is above average. Set a 10% weekly reduction goal — small steps add up fast.")
    else:
        tips.append(f"Your {co2} kg today is commendable. Share your habits to inspire others around you.")
    return tips

# ---------------------------------------------------------------------------
# BADGES
# ---------------------------------------------------------------------------

# Simple in-memory cache for AI tips (keyed by input hash)
_tips_cache = {}
_cache_max  = 200

def _cache_key(data, co2):
    raw = f"{data.get(chr(116)+chr(114)+chr(97)+chr(110)+chr(115)+chr(112)+chr(111)+chr(114)+chr(116)+chr(95)+chr(116)+chr(121)+chr(112)+chr(101))}_{data.get(chr(100)+chr(105)+chr(101)+chr(116)+chr(95)+chr(116)+chr(121)+chr(112)+chr(101))}_{co2}"
    return hashlib.md5(raw.encode()).hexdigest()

BADGE_DEFINITIONS = {
    "first_log":      {"name": "First Step",      "icon": "🌱", "desc": "Logged your first day"},
    "streak_3":       {"name": "3-Day Streak",     "icon": "🔥", "desc": "Logged 3 days in a row"},
    "streak_7":       {"name": "Week Warrior",     "icon": "⚡", "desc": "Logged 7 days in a row"},
    "streak_30":      {"name": "Monthly Master",   "icon": "🏆", "desc": "Logged 30 days in a row"},
    "low_carbon":     {"name": "Green Day",        "icon": "🌿", "desc": "Scored under 6 kg CO2 in a day"},
    "vegan_day":      {"name": "Plant Power",      "icon": "🥦", "desc": "Logged a vegan diet day"},
    "no_car":         {"name": "Car-Free",         "icon": "🚲", "desc": "No car travel for a full day"},
    "logs_10":        {"name": "Consistent",       "icon": "📊", "desc": "Logged 10 total days"},
    "logs_30":        {"name": "Dedicated",        "icon": "🎯", "desc": "Logged 30 total days"},
    "improvement":    {"name": "Getting Better",   "icon": "📈", "desc": "Reduced CO2 by 20% vs your average"},
}

def check_and_award_badges(user_id, log_data, total_co2, conn):
    user = conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
    existing = {r["badge_key"] for r in conn.execute("SELECT badge_key FROM badges WHERE user_id=?", (user_id,)).fetchall()}
    new_badges = []

    def award(key):
        if key not in existing:
            conn.execute("INSERT OR IGNORE INTO badges (user_id, badge_key) VALUES (?,?)", (user_id, key))
            new_badges.append(key)

    if user["total_logs"] == 0:
        award("first_log")
    if user["streak"] >= 3:
        award("streak_3")
    if user["streak"] >= 7:
        award("streak_7")
    if user["streak"] >= 30:
        award("streak_30")
    if total_co2 <= 6:
        award("low_carbon")
    if log_data.get("diet_type") == "vegan":
        award("vegan_day")
    if log_data.get("transport_type") in ["walking_cycling","bus","train"]:
        award("no_car")
    total = user["total_logs"] + 1
    if total >= 10:
        award("logs_10")
    if total >= 30:
        award("logs_30")

    avg_logs = conn.execute(
        "SELECT AVG(total_co2) FROM activity_logs WHERE user_id=? ORDER BY date DESC LIMIT 10",
        (user_id,)).fetchone()[0]
    if avg_logs and total_co2 <= avg_logs * 0.8:
        award("improvement")

    return new_badges

def update_streak(user_id, conn):
    user = conn.execute("SELECT last_log_date, streak FROM users WHERE id=?", (user_id,)).fetchone()
    today = datetime.now().strftime("%Y-%m-%d")
    yesterday = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")
    last = user["last_log_date"]
    streak = user["streak"] or 0
    if last == yesterday:
        streak += 1
    elif last == today:
        pass
    else:
        streak = 1
    conn.execute("UPDATE users SET last_log_date=?, streak=?, total_logs=total_logs+1 WHERE id=?",
                 (today, streak, user_id))
    return streak

# ---------------------------------------------------------------------------
# ROUTES — PUBLIC
# ---------------------------------------------------------------------------

@app.route("/")
def index():
    if "user_id" in session:
        return redirect(url_for("dashboard"))
    return render_template("landing.html")

@app.route("/register", methods=["GET","POST"])
@limiter.limit("5 per minute")
def register():
    if "user_id" in session:
        return redirect(url_for("dashboard"))
    if request.method == "POST":
        name  = request.form.get("name","").strip()
        email = request.form.get("email","").strip().lower()
        pwd   = request.form.get("password","")
        pwd2  = request.form.get("confirm_password","")

        if not all([name, email, pwd, pwd2]):
            flash("All fields are required.", "error")
            return render_template("register.html")
        if len(pwd) < 8:
            flash("Password must be at least 8 characters.", "error")
            return render_template("register.html")
        if pwd != pwd2:
            flash("Passwords do not match.", "error")
            return render_template("register.html")

        conn = get_db()
        if conn.execute("SELECT id FROM users WHERE email=?", (email,)).fetchone():
            flash("An account with this email already exists.", "error")
            conn.close()
            return render_template("register.html")

        hashed = generate_password_hash(pwd)
        conn.execute("INSERT INTO users (name,email,password) VALUES (?,?,?)", (name,email,hashed))
        conn.commit()
        user = conn.execute("SELECT id FROM users WHERE email=?", (email,)).fetchone()
        conn.close()

        session["user_id"]   = user["id"]
        session["user_name"] = name
        session["user_email"]= email

        try:
            send_welcome_email(email, name)
        except Exception as e:
            print(f"Welcome email failed: {e}")

        flash(f"Welcome, {name}! Your account is ready.", "success")
        return redirect(url_for("dashboard"))
    return render_template("register.html")

@app.route("/login", methods=["GET","POST"])
@limiter.limit("10 per minute")
def login():
    if "user_id" in session:
        return redirect(url_for("dashboard"))
    if request.method == "POST":
        email = request.form.get("email","").strip().lower()
        pwd   = request.form.get("password","")
        conn  = get_db()
        user  = conn.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
        conn.close()
        if user and user["password"] and check_password_hash(user["password"], pwd):
            session["user_id"]    = user["id"]
            session["user_name"]  = user["name"]
            session["user_email"] = user["email"]
            session["dark_mode"]  = bool(user["dark_mode"])
            return redirect(url_for("dashboard"))
        flash("Invalid email or password.", "error")
    return render_template("login.html")

@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))

# ---------------------------------------------------------------------------
# FORGOT / RESET PASSWORD
# ---------------------------------------------------------------------------

@app.route("/forgot-password", methods=["GET","POST"])
@limiter.limit("5 per minute")
def forgot_password():
    if request.method == "POST":
        email = request.form.get("email","").strip().lower()
        conn  = get_db()
        user  = conn.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
        if user:
            conn.execute("UPDATE password_resets SET used=1 WHERE user_id=?", (user["id"],))
            token = generate_token()
            expires = (datetime.now() + timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S")
            conn.execute("INSERT INTO password_resets (user_id,token,expires_at) VALUES (?,?,?)",
                         (user["id"], token, expires))
            conn.commit()
            reset_url = f"{BASE_URL}/reset-password/{token}"
            try:
                send_reset_email(email, user["name"], reset_url)
            except Exception as e:
                print(f"Reset email failed: {e}")
        conn.close()
        flash("If that email exists, a reset link has been sent.", "info")
        return redirect(url_for("forgot_password"))
    return render_template("forgot_password.html")

@app.route("/reset-password/<token>", methods=["GET","POST"])
def reset_password(token):
    conn = get_db()
    row  = conn.execute(
        "SELECT * FROM password_resets WHERE token=? AND used=0", (token,)).fetchone()
    if not row or datetime.strptime(row["expires_at"], "%Y-%m-%d %H:%M:%S") < datetime.now():
        conn.close()
        flash("This reset link is invalid or has expired.", "error")
        return redirect(url_for("forgot_password"))

    if request.method == "POST":
        pwd  = request.form.get("password","")
        pwd2 = request.form.get("confirm_password","")
        if len(pwd) < 8:
            flash("Password must be at least 8 characters.", "error")
            return render_template("reset_password.html", token=token)
        if pwd != pwd2:
            flash("Passwords do not match.", "error")
            return render_template("reset_password.html", token=token)
        hashed = generate_password_hash(pwd)
        conn.execute("UPDATE users SET password=? WHERE id=?", (hashed, row["user_id"]))
        conn.execute("UPDATE password_resets SET used=1 WHERE token=?", (token,))
        conn.commit()
        conn.close()
        flash("Password updated successfully. Please log in.", "success")
        return redirect(url_for("login"))

    conn.close()
    return render_template("reset_password.html", token=token)

# ---------------------------------------------------------------------------
# GOOGLE OAUTH
# ---------------------------------------------------------------------------

@app.route("/auth/google")
def google_login():
    if not GOOGLE_CLIENT_ID:
        flash("Google login is not configured.", "error")
        return redirect(url_for("login"))
    state = generate_token(16)
    session["oauth_state"] = state
    session.modified = True
    params = (f"https://accounts.google.com/o/oauth2/v2/auth"
              f"?client_id={GOOGLE_CLIENT_ID}"
              f"&redirect_uri={BASE_URL}/auth/google/callback"
              f"&response_type=code&scope=openid%20email%20profile"
              f"&state={state}&prompt=select_account")
    return redirect(params)

@app.route("/auth/google/callback")
def google_callback():
    if not GOOGLE_CLIENT_ID:
        return redirect(url_for("login"))
    incoming_state = request.args.get("state")
    stored_state   = session.pop("oauth_state", None)
    if stored_state and incoming_state != stored_state:
        flash("OAuth state mismatch. Please try again.", "error")
        return redirect(url_for("login"))
    code = request.args.get("code")
    if not code:
        flash("Google login failed.", "error")
        return redirect(url_for("login"))
    try:
        token_r = requests.post("https://oauth2.googleapis.com/token", data={
            "code": code,
            "client_id": GOOGLE_CLIENT_ID,
            "client_secret": GOOGLE_CLIENT_SECRET,
            "redirect_uri": f"{BASE_URL}/auth/google/callback",
            "grant_type": "authorization_code"
        }, timeout=10)
        access_token = token_r.json().get("access_token")
        info_r = requests.get("https://www.googleapis.com/oauth2/v2/userinfo",
                              headers={"Authorization": f"Bearer {access_token}"}, timeout=10)
        info = info_r.json()
        google_id = info.get("id")
        email     = info.get("email","").lower()
        name      = info.get("name","")
        avatar    = info.get("picture","")

        conn = get_db()
        user = conn.execute("SELECT * FROM users WHERE google_id=? OR email=?",
                            (google_id, email)).fetchone()
        if user:
            conn.execute("UPDATE users SET google_id=?, avatar=?, name=? WHERE id=?",
                         (google_id, avatar, name, user["id"]))
            conn.commit()
            uid = user["id"]
        else:
            conn.execute("INSERT INTO users (name,email,google_id,avatar) VALUES (?,?,?,?)",
                         (name, email, google_id, avatar))
            conn.commit()
            uid = conn.execute("SELECT id FROM users WHERE email=?", (email,)).fetchone()["id"]
            try:
                send_welcome_email(email, name)
            except Exception as e:
                print(f"Welcome email failed: {e}")
        conn.close()

        session["user_id"]    = uid
        session["user_name"]  = name
        session["user_email"] = email
        return redirect(url_for("dashboard"))
    except Exception as e:
        print(f"Google OAuth error: {e}")
        flash("Google login failed. Please try again.", "error")
        return redirect(url_for("login"))

# ---------------------------------------------------------------------------
# DASHBOARD
# ---------------------------------------------------------------------------

@app.route("/dashboard")
@login_required
def dashboard():
    conn    = get_db()
    uid     = session["user_id"]
    user    = conn.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    today   = datetime.now().strftime("%Y-%m-%d")

    today_log = conn.execute(
        "SELECT * FROM activity_logs WHERE user_id=? AND date=?", (uid, today)).fetchone()

    weekly = []
    for i in range(6, -1, -1):
        d   = (datetime.now() - timedelta(days=i)).strftime("%Y-%m-%d")
        row = conn.execute("SELECT total_co2 FROM activity_logs WHERE user_id=? AND date=?",
                           (uid, d)).fetchone()
        weekly.append({"label": (datetime.now()-timedelta(days=i)).strftime("%a"),
                       "co2": round(row["total_co2"],2) if row else 0})

    logs = conn.execute(
        "SELECT * FROM activity_logs WHERE user_id=? ORDER BY date DESC LIMIT 7", (uid,)).fetchall()

    all_logs  = conn.execute(
        "SELECT total_co2 FROM activity_logs WHERE user_id=?", (uid,)).fetchall()
    avg_co2   = round(sum(r["total_co2"] for r in all_logs)/len(all_logs), 2) if all_logs else 0
    total_logs= len(all_logs)

    user_badges = conn.execute(
        "SELECT badge_key FROM badges WHERE user_id=? ORDER BY earned_at DESC LIMIT 4",
        (uid,)).fetchall()
    badges_earned = [BADGE_DEFINITIONS[r["badge_key"]] for r in user_badges
                     if r["badge_key"] in BADGE_DEFINITIONS]

    leaderboard = conn.execute("""
        SELECT u.name, u.avatar, ROUND(AVG(l.total_co2),2) as avg_co2
        FROM users u JOIN activity_logs l ON u.id=l.user_id
        GROUP BY u.id HAVING COUNT(l.id) >= 3
        ORDER BY avg_co2 ASC LIMIT 5
    """).fetchall()

    conn.close()
    return render_template("dashboard.html",
        user=user, today_log=today_log, weekly=weekly,
        logs=logs, avg_co2=avg_co2, total_logs=total_logs,
        badges_earned=badges_earned, leaderboard=leaderboard,
        badge_defs=BADGE_DEFINITIONS)

# ---------------------------------------------------------------------------
# LOG ACTIVITY
# ---------------------------------------------------------------------------

@app.route("/log", methods=["GET","POST"])
@login_required
def log_activity():
    uid   = session["user_id"]
    today = datetime.now().strftime("%Y-%m-%d")
    conn  = get_db()
    existing = conn.execute(
        "SELECT * FROM activity_logs WHERE user_id=? AND date=?", (uid, today)).fetchone()

    if request.method == "POST":
        data      = request.form.to_dict()
        total_co2 = calculate_co2(data)
        tips_json = json.dumps(["pending"])  # placeholder, AI runs async

        if existing:
            conn.execute("""UPDATE activity_logs SET
                transport_type=?,transport_km=?,flights_hours=?,diet_type=?,
                food_waste=?,electricity_kwh=?,gas_usage=?,shopping_items=?,
                total_co2=?,ai_tips=? WHERE user_id=? AND date=?""",
                (data.get("transport_type"), float(data.get("transport_km",0)),
                 float(data.get("flights_hours",0)), data.get("diet_type"),
                 data.get("food_waste"), float(data.get("electricity_kwh",0)),
                 data.get("gas_usage"), int(data.get("shopping_items",0)),
                 total_co2, tips_json, uid, today))
        else:
            conn.execute("""INSERT INTO activity_logs
                (user_id,date,transport_type,transport_km,flights_hours,diet_type,
                 food_waste,electricity_kwh,gas_usage,shopping_items,total_co2,ai_tips)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                (uid, today, data.get("transport_type"),
                 float(data.get("transport_km",0)), float(data.get("flights_hours",0)),
                 data.get("diet_type"), data.get("food_waste"),
                 float(data.get("electricity_kwh",0)), data.get("gas_usage"),
                 int(data.get("shopping_items",0)), total_co2, tips_json))
            update_streak(uid, conn)

        # Run AI tips in background thread so user isn't blocked
        def _generate_tips_async(uid, today, data, total_co2):
            tips = get_ai_tips(data, total_co2)
            try:
                conn2 = get_db()
                conn2.execute(
                    "UPDATE activity_logs SET ai_tips=? WHERE user_id=? AND date=?",
                    (json.dumps(tips), uid, today)
                )
                conn2.commit()
                conn2.close()
            except Exception as e:
                print(f"Async tips update failed: {e}")

        threading.Thread(
            target=_generate_tips_async,
            args=(uid, today, data, total_co2),
            daemon=True
        ).start()

        new_badges = check_and_award_badges(uid, data, total_co2, conn)
        conn.commit()
        conn.close()

        if new_badges:
            session["new_badges"] = new_badges
            def _send_badge_emails(uid, new_badges):
                conn2 = get_db()
                user = conn2.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
                conn2.close()
                if user and user["notify_badges"]:
                    for bk in new_badges:
                        b = BADGE_DEFINITIONS.get(bk, {})
                        try:
                            send_badge_email(user["email"], user["name"], b.get("name",""), b.get("desc",""))
                        except Exception as e:
                            print(f"Badge email failed: {e}")
            threading.Thread(target=_send_badge_emails, args=(uid, new_badges), daemon=True).start()

        return redirect(url_for("results", date=today))

    conn.close()
    return render_template("log.html", existing=existing, today=today)

# ---------------------------------------------------------------------------
# RESULTS
# ---------------------------------------------------------------------------

@app.route("/results")
@login_required
def results():
    date = request.args.get("date", datetime.now().strftime("%Y-%m-%d"))
    conn = get_db()
    log  = conn.execute(
        "SELECT * FROM activity_logs WHERE user_id=? AND date=?",
        (session["user_id"], date)).fetchone()
    conn.close()
    if not log:
        return redirect(url_for("log_activity"))

    tips       = json.loads(log["ai_tips"]) if log["ai_tips"] else []
    percentage = round((log["total_co2"] / 12.0) * 100, 1)
    new_badges = session.pop("new_badges", [])
    badge_objs = [BADGE_DEFINITIONS[b] for b in new_badges if b in BADGE_DEFINITIONS]

    return render_template("results.html",
        log=log, tips=tips, avg_global=12.0,
        percentage=percentage, new_badges=badge_objs)

# ---------------------------------------------------------------------------
# HISTORY
# ---------------------------------------------------------------------------

@app.route("/history")
@login_required
def history():
    conn = get_db()
    logs = conn.execute(
        "SELECT * FROM activity_logs WHERE user_id=? ORDER BY date DESC",
        (session["user_id"],)).fetchall()
    conn.close()
    return render_template("history.html", logs=logs)

# ---------------------------------------------------------------------------
# PROFILE
# ---------------------------------------------------------------------------

@app.route("/profile", methods=["GET","POST"])
@login_required
def profile():
    uid  = session["user_id"]
    conn = get_db()
    user = conn.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()

    if request.method == "POST":
        action = request.form.get("action")

        if action == "update_profile":
            name  = request.form.get("name","").strip()
            bio   = request.form.get("bio","").strip()
            phone = request.form.get("phone","").strip()
            notify_weekly = 1 if request.form.get("notify_weekly") else 0
            notify_badges = 1 if request.form.get("notify_badges") else 0
            conn.execute("""UPDATE users SET name=?,bio=?,phone=?,
                notify_weekly=?,notify_badges=? WHERE id=?""",
                (name, bio, phone, notify_weekly, notify_badges, uid))
            conn.commit()
            session["user_name"] = name
            flash("Profile updated successfully.", "success")

        elif action == "change_password":
            current = request.form.get("current_password","")
            new_pwd = request.form.get("new_password","")
            confirm = request.form.get("confirm_password","")
            if not user["password"]:
                flash("Your account uses Google login — no password to change.", "info")
            elif not check_password_hash(user["password"], current):
                flash("Current password is incorrect.", "error")
            elif len(new_pwd) < 8:
                flash("New password must be at least 8 characters.", "error")
            elif new_pwd != confirm:
                flash("New passwords do not match.", "error")
            else:
                conn.execute("UPDATE users SET password=? WHERE id=?",
                             (generate_password_hash(new_pwd), uid))
                conn.commit()
                flash("Password changed successfully.", "success")

        elif action == "toggle_dark":
            new_mode = 0 if user["dark_mode"] else 1
            conn.execute("UPDATE users SET dark_mode=? WHERE id=?", (new_mode, uid))
            conn.commit()
            session["dark_mode"] = bool(new_mode)
            return jsonify({"dark_mode": bool(new_mode)})

        conn.close()
        return redirect(url_for("profile"))

    all_badges = conn.execute(
        "SELECT badge_key FROM badges WHERE user_id=?", (uid,)).fetchall()
    earned_keys = {r["badge_key"] for r in all_badges}
    conn.close()

    return render_template("profile.html",
        user=user, badge_defs=BADGE_DEFINITIONS, earned_keys=earned_keys)

# ---------------------------------------------------------------------------
# LEADERBOARD
# ---------------------------------------------------------------------------

@app.route("/leaderboard")
@login_required
def leaderboard():
    conn = get_db()
    board = conn.execute("""
        SELECT u.id, u.name, u.avatar, u.streak,
               ROUND(AVG(l.total_co2),2) as avg_co2,
               COUNT(l.id) as total_logs
        FROM users u JOIN activity_logs l ON u.id=l.user_id
        GROUP BY u.id HAVING COUNT(l.id) >= 1
        ORDER BY avg_co2 ASC LIMIT 20
    """).fetchall()
    conn.close()
    return render_template("leaderboard.html", board=board, current_uid=session["user_id"])

# ---------------------------------------------------------------------------
# DARK MODE TOGGLE (API)
# ---------------------------------------------------------------------------

@app.route("/api/toggle-dark", methods=["POST"])
@login_required
def toggle_dark():
    uid  = session["user_id"]
    conn = get_db()
    user = conn.execute("SELECT dark_mode FROM users WHERE id=?", (uid,)).fetchone()
    new  = 0 if user["dark_mode"] else 1
    conn.execute("UPDATE users SET dark_mode=? WHERE id=?", (new, uid))
    conn.commit()
    conn.close()
    session["dark_mode"] = bool(new)
    return jsonify({"dark_mode": bool(new)})

# ---------------------------------------------------------------------------
# WEEKLY EMAIL (can be triggered by a cron job or manually)
# ---------------------------------------------------------------------------

@app.route("/internal/send-weekly", methods=["POST"])
def send_weekly():
    secret = request.headers.get("X-Internal-Secret","")
    if secret != os.environ.get("INTERNAL_SECRET",""):
        return jsonify({"error":"unauthorized"}), 401

    conn  = get_db()
    users = conn.execute("SELECT * FROM users WHERE notify_weekly=1").fetchall()
    sent  = 0
    for u in users:
        week_ago = (datetime.now()-timedelta(days=7)).strftime("%Y-%m-%d")
        prev_week= (datetime.now()-timedelta(days=14)).strftime("%Y-%m-%d")
        this_avg = conn.execute(
            "SELECT AVG(total_co2) FROM activity_logs WHERE user_id=? AND date>=?",
            (u["id"], week_ago)).fetchone()[0]
        last_avg = conn.execute(
            "SELECT AVG(total_co2) FROM activity_logs WHERE user_id=? AND date>=? AND date<?",
            (u["id"], prev_week, week_ago)).fetchone()[0]
        if this_avg is None:
            continue
        try:
            send_weekly_summary(u["email"], u["name"],
                                round(this_avg,2), round(last_avg,2) if last_avg else None)
            sent += 1
        except Exception as e:
            print(f"Weekly email failed for {u['email']}: {e}")
    conn.close()
    return jsonify({"sent": sent})

# ---------------------------------------------------------------------------
# ERROR PAGES
# ---------------------------------------------------------------------------

@app.errorhandler(404)
def not_found(e):
    return render_template("404.html"), 404

@app.errorhandler(500)
def server_error(e):
    return render_template("500.html"), 500

# ---------------------------------------------------------------------------
# API: Poll for AI tips status (used by results page)
# ---------------------------------------------------------------------------

@app.route("/api/tips-status")
@login_required
def tips_status():
    date = request.args.get("date", "")
    if not date:
        return jsonify({"status": "error"})
    conn = get_db()
    log  = conn.execute(
        "SELECT ai_tips FROM activity_logs WHERE user_id=? AND date=?",
        (session["user_id"], date)
    ).fetchone()
    conn.close()
    if not log:
        return jsonify({"status": "not_found"})
    tips = json.loads(log["ai_tips"]) if log["ai_tips"] else []
    if tips and tips[0] == "pending":
        return jsonify({"status": "pending"})
    return jsonify({"status": "ready", "tips": tips})

# ---------------------------------------------------------------------------
# Security headers
# ---------------------------------------------------------------------------

@app.after_request
def add_security_headers(response):
    response.headers["X-Content-Type-Options"]  = "nosniff"
    response.headers["X-Frame-Options"]         = "SAMEORIGIN"
    response.headers["X-XSS-Protection"]        = "1; mode=block"
    response.headers["Referrer-Policy"]         = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"]      = "geolocation=(), microphone=(), camera=()"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; "
        "script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net https://fonts.googleapis.com; "
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com https://fonts.gstatic.com; "
        "font-src 'self' https://fonts.gstatic.com; "
        "img-src 'self' data: https:; "
        "connect-src 'self';"
    )
    return response

# ---------------------------------------------------------------------------

if __name__ == "__main__":
    init_db()
    app.run(debug=True)