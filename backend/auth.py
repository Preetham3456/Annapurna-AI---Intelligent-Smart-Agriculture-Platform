"""
auth.py — Flask Blueprint for farmer authentication
Routes: /api/auth/register, /api/auth/login, /api/auth/logout, /api/auth/me
Uses server-side Flask sessions (no JWT overhead).
"""

import os
import sqlite3
import secrets
import time
from flask import Blueprint, request, jsonify, session
from .database import get_db, hash_password, verify_password, normalize_phone

try:
    import firebase_admin
    from firebase_admin import auth as firebase_auth, credentials as firebase_creds
except ImportError:
    firebase_admin = None
    firebase_auth = firebase_creds = None

_BASE_DIR = os.path.dirname(os.path.abspath(__file__))
_FB_CRED_PATH = os.environ.get("FIREBASE_CREDENTIALS", "")
if firebase_admin and _FB_CRED_PATH and not firebase_admin._apps and os.path.exists(_FB_CRED_PATH):
    try:
        firebase_admin.initialize_app(firebase_creds.Certificate(_FB_CRED_PATH))
    except Exception as _fb_err:
        print(f"[Firebase init warning] {_fb_err}")

auth_bp = Blueprint("auth", __name__)
SUPPORTED_LANGUAGES = {"English", "Hindi", "Kannada", "Tamil", "Telugu", "Malayalam"}


def json_body():
    body = request.get_json(silent=True)
    return body if isinstance(body, dict) else {}


def text_value(body, key, default=""):
    value = body.get(key, default)
    return value.strip() if isinstance(value, str) else ""


# ── OTP Send (Telegram-based) ──────────────────────────────────────────────────
@auth_bp.route("/api/otp/send", methods=["POST"])
def otp_send():
    """
    Generates a 6-digit OTP + token, stores them, returns a t.me deep-link.
    The bot receives /start otp_<token>, sends the OTP to the user via Telegram.
    purpose: 'signup' | 'login'
    """
    body    = json_body()
    phone   = normalize_phone(text_value(body, "phone"))
    purpose = text_value(body, "purpose", "signup")

    if purpose not in {"signup", "login"}:
        return jsonify({"error": "Purpose must be signup or login."}), 400
    if purpose == "signup":
        session.pop("verified_signup_phone", None)
        session.pop("verified_signup_at", None)
    if phone and (not phone.isdigit() or not 10 <= len(phone) <= 15):
        return jsonify({"error": "Enter a valid phone number."}), 400

    if not phone:
        return jsonify({"error": "Phone number is required"}), 400

    if not os.environ.get("TELEGRAM_BOT_TOKEN", "").strip():
        return jsonify({"error": "Telegram OTP is not configured on this server. Create an email/password account without adding a phone number."}), 503

    # For login (forgot-password), the account must already exist
    if purpose == "login":
        conn = get_db()
        p_short = phone[-10:] if len(phone) >= 10 else phone
        user = conn.execute(
            "SELECT id FROM users WHERE phone=? OR phone=?", (phone, p_short)
        ).fetchone()
        conn.close()
        if not user:
            return jsonify({"error": "No account found with this phone number. Please sign up first."}), 404

    otp     = str(secrets.randbelow(900000) + 100000)
    token   = secrets.token_urlsafe(20)
    expires = int(time.time()) + 600   # 10 minutes

    conn = get_db()
    # Clear old unused tokens for this phone + purpose
    conn.execute(
        "DELETE FROM otp_tokens WHERE phone=? AND purpose=? AND used=0",
        (phone, purpose)
    )
    conn.execute(
        "INSERT INTO otp_tokens (token, phone, otp, purpose, expires) VALUES (?,?,?,?,?)",
        (token, phone, otp, purpose, expires)
    )
    conn.commit()
    conn.close()

    bot_username = "Annapurna_AI_Alerts_Bot"
    return jsonify({
        "token":    token,
        "tme_link": f"https://t.me/{bot_username}?start=otp_{token}"
    })


# ── OTP Verify ─────────────────────────────────────────────────────────────────
@auth_bp.route("/api/otp/verify", methods=["POST"])
def otp_verify():
    body      = json_body()
    phone     = normalize_phone(text_value(body, "phone"))
    otp_input = text_value(body, "otp")
    purpose   = text_value(body, "purpose", "signup")

    if not phone or not otp_input:
        return jsonify({"error": "Phone and OTP are required"}), 400
    if purpose not in {"signup", "login"} or not phone.isdigit() or not 10 <= len(phone) <= 15:
        return jsonify({"error": "Enter a valid phone number and OTP purpose."}), 400

    p_short = phone[-10:] if len(phone) >= 10 else phone

    conn = get_db()
    row = conn.execute(
        """SELECT * FROM otp_tokens
           WHERE (phone=? OR phone=?) AND purpose=? AND used=0
           ORDER BY expires DESC LIMIT 1""",
        (phone, p_short, purpose)
    ).fetchone()

    if not row:
        conn.close()
        return jsonify({"error": "No OTP found. Please request a new one."}), 400

    if int(time.time()) > row["expires"]:
        conn.close()
        return jsonify({"error": "OTP has expired. Please request a new one."}), 400

    if row["otp"] != otp_input:
        conn.close()
        return jsonify({"error": "Incorrect OTP. Please try again."}), 400

    # Mark token as used
    conn.execute("UPDATE otp_tokens SET used=1 WHERE token=?", (row["token"],))

    if purpose == "login":
        user = conn.execute(
            "SELECT * FROM users WHERE phone=? OR phone=?", (phone, p_short)
        ).fetchone()
        if not user:
            conn.commit()
            conn.close()
            return jsonify({"error": "Account not found."}), 404

        # Auto-link Telegram if bot captured the chat_id during OTP delivery
        if row["chat_id"]:
            conn.execute(
                "UPDATE users SET telegram_chat_id=?, telegram_alerts=1 WHERE id=?",
                (row["chat_id"], user["id"])
            )

        conn.commit()
        conn.close()

        # Set session — user is now authenticated, password reset required
        session["user_id"]              = user["id"]
        session["needs_password_reset"] = True

        return jsonify({
            "success":              True,
            "needs_password_reset": True,
            "user": {"id": user["id"], "name": user["name"]}
        })

    else:   # signup — just confirm phone is verified; registration happens next
        conn.commit()
        conn.close()
        session["verified_signup_phone"] = phone
        session["verified_signup_at"] = time.time()
        return jsonify({"success": True, "verified_phone": phone})


# ── Reset Password (after OTP login) ──────────────────────────────────────────
@auth_bp.route("/api/auth/reset-password", methods=["POST"])
def reset_password():
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not logged in"}), 401

    password = text_value(json_body(), "password")
    if not password or len(password) < 6:
        return jsonify({"error": "Password must be at least 6 characters"}), 400

    conn = get_db()
    conn.execute(
        "UPDATE users SET password_hash=? WHERE id=?",
        (hash_password(password), user_id)
    )
    conn.commit()
    user = conn.execute(
        "SELECT id, name, email, phone, lang, sms_mode FROM users WHERE id=?", (user_id,)
    ).fetchone()
    conn.close()

    session.pop("needs_password_reset", None)
    return jsonify({"success": True, "user": dict(user)})


# ── Register ───────────────────────────────────────────────────────────────────
@auth_bp.route("/api/auth/register", methods=["POST"])
def register():
    body     = json_body()
    name     = text_value(body, "name")
    email    = text_value(body, "email").lower()
    password = text_value(body, "password")
    lang     = text_value(body, "lang", "English") or "English"
    phone_raw   = text_value(body, "phone")
    phone       = normalize_phone(phone_raw) if phone_raw else None
    sms_alerts  = 1 if body.get("sms_alerts") else 0

    if not name or not email or not password:
        return jsonify({"error": "Name, email and password are required"}), 400
    if lang not in SUPPORTED_LANGUAGES:
        return jsonify({"error": "Choose one of the supported languages."}), 400
    if len(password) < 6:
        return jsonify({"error": "Password must be at least 6 characters"}), 400
    if "@" not in email:
        return jsonify({"error": "Invalid email address"}), 400
    if phone:
        verified_phone = session.get("verified_signup_phone")
        verified_at = session.get("verified_signup_at", 0)
        if not isinstance(verified_at, (int, float)) or verified_phone != phone or time.time() - verified_at > 600:
            return jsonify({"error": "Verify this phone number with a new OTP before registering."}), 400

    conn = get_db()
    try:
        conn.execute(
            """
            INSERT INTO users
            (name, email, password_hash, lang, phone, sms_alerts)
            VALUES (?,?,?,?,?,?)
            """,
            (name, email, hash_password(password), lang, phone, sms_alerts),
        )
        conn.commit()
        user = conn.execute(
            "SELECT id, name, email, phone, lang, sms_mode FROM users WHERE email=?", (email,)
        ).fetchone()
        # Create empty farm profile row
        conn.execute(
            "INSERT OR IGNORE INTO farm_profile (user_id) VALUES (?)", (user["id"],)
        )

        # Auto-link Telegram if the user verified via bot OTP during signup
        if phone:
            phone_short = phone[-10:] if len(phone) >= 10 else phone
            otp_row = conn.execute(
                """SELECT chat_id FROM otp_tokens
                   WHERE (phone=? OR phone=?) AND purpose='signup' AND used=1
                   ORDER BY expires DESC LIMIT 1""",
                (phone, phone_short)
            ).fetchone()
            if otp_row and otp_row["chat_id"]:
                conn.execute(
                    "UPDATE users SET telegram_chat_id=?, telegram_alerts=1 WHERE id=?",
                    (otp_row["chat_id"], user["id"])
                )

        conn.commit()

        session["user_id"] = user["id"]
        session.pop("verified_signup_phone", None)
        session.pop("verified_signup_at", None)
        return jsonify({"user": dict(user), "message": "Registered successfully"})

    except sqlite3.IntegrityError:
        return jsonify({"error": "Email is already registered. Please log in."}), 409
    finally:
        conn.close()


# ── Login ──────────────────────────────────────────────────────────────────────
@auth_bp.route("/api/auth/login", methods=["POST"])
def login():
    body     = json_body()
    email    = text_value(body, "email").lower()
    password = text_value(body, "password")

    if not email or not password:
        return jsonify({"error": "Email and password are required"}), 400

    conn = get_db()
    user = conn.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
    conn.close()

    if not user or not verify_password(user["password_hash"], password):
        return jsonify({"error": "Incorrect email or password"}), 401

    session["user_id"] = user["id"]
    return jsonify({
        "user": {
            "id":       user["id"],
            "name":     user["name"],
            "email":    user["email"],
            "phone":    user["phone"],
            "lang":     user["lang"],
            "sms_mode": user["sms_mode"],
        }
    })

@auth_bp.route("/api/auth/firebase-login", methods=["POST"])
def firebase_login():

    body = json_body()
    token = text_value(body, "token")

    if not token:
        return jsonify({"error": "Missing token"}), 400

    if not firebase_admin:
        return jsonify({"error": "Firebase sign-in is not installed on this server."}), 503

    if not firebase_admin._apps:
        return jsonify({"error": "Firebase sign-in is not configured."}), 503

    try:

        decoded = firebase_auth.verify_id_token(token)

        phone = decoded.get("phone_number")

        if not phone:
            return jsonify({
                "error": "Phone not found"
            }), 400

        conn = get_db()

        user = conn.execute(
            "SELECT * FROM users WHERE phone=?",
            (phone,)
        ).fetchone()

        # ── First time farmer ──────────────────
        if not user:

            fake_email = f"{phone}@annapurna.ai"

            random_password = hash_password(
                    secrets.token_hex(16)
                )

            conn.execute(
                """
                INSERT INTO users
                (name, email, password_hash, phone)
                VALUES (?,?,?,?)
                """,
                (
                    "Farmer",
                    fake_email,
                    random_password,
                    phone
                )
            )

            conn.commit()

            user = conn.execute(
                "SELECT * FROM users WHERE phone=?",
                (phone,)
            ).fetchone()
            conn.execute(
                "INSERT OR IGNORE INTO farm_profile (user_id) VALUES (?)", (user["id"],)
            )
            conn.commit()

        session["user_id"] = user["id"]

        conn.close()

        return jsonify({
            "success": True,
            "user": {
                "id": user["id"],
                "phone": phone
            }
        })

    except Exception as e:

        return jsonify({
            "error": str(e)
        }), 401

# ── Logout ─────────────────────────────────────────────────────────────────────
@auth_bp.route("/api/auth/logout", methods=["POST"])
def logout():
    session.pop("user_id", None)
    return jsonify({"message": "Logged out successfully"})


# ── Current user (used by frontend on page load) ───────────────────────────────
@auth_bp.route("/api/auth/me")
def me():
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"user": None})

    conn = get_db()
    user = conn.execute(
        "SELECT id, name, email, phone, lang, sms_mode FROM users WHERE id=?", (user_id,)
    ).fetchone()
    conn.close()

    if not user:
        session.pop("user_id", None)
        return jsonify({"user": None})

    return jsonify({"user": dict(user)})


# ── Update language preference ─────────────────────────────────────────────────
@auth_bp.route("/api/auth/update-lang", methods=["POST"])
def update_lang():
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not logged in"}), 401

    lang = text_value(json_body(), "lang", "English") or "English"
    if lang not in SUPPORTED_LANGUAGES:
        return jsonify({"error": "Choose one of the supported languages."}), 400
    conn = get_db()
    conn.execute("UPDATE users SET lang=? WHERE id=?", (lang, user_id))
    conn.commit()
    conn.close()
    return jsonify({"ok": True})

# ── Toggle SMS / WhatsApp mode (Phase 0.3) ────────────────────────────────────
@auth_bp.route("/api/auth/update-sms-mode", methods=["POST"])
def update_sms_mode():
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not logged in"}), 401

    sms_mode = int(bool(json_body().get("sms_mode", 0)))
    conn = get_db()
    conn.execute("UPDATE users SET sms_mode=? WHERE id=?", (sms_mode, user_id))
    conn.commit()
    conn.close()
    return jsonify({"ok": True, "sms_mode": sms_mode})

# ── Save WhatsApp CallMeBot API key ────────────────────────────────────────
@auth_bp.route("/api/wa-apikey", methods=["POST"])
def save_wa_apikey():
    user_id = session.get("user_id")

    if not user_id:
        return jsonify({"error": "Not logged in"}), 401

    apikey = text_value(json_body(), "apikey")
    if len(apikey) > 200:
        return jsonify({"error": "API key is too long."}), 400

    conn = get_db()
    conn.execute(
        "UPDATE users SET wa_apikey=? WHERE id=?",
        (apikey, user_id)
    )
    conn.commit()
    conn.close()

    return jsonify({"ok": True})

@auth_bp.route("/api/telegram/link-token", methods=["POST"])
def telegram_link_token():
    """
    Called when farmer clicks 'Connect Telegram' on the website.
    Returns a one-time token embedded in the t.me link.
    Token expires in 10 minutes.
    """
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not logged in"}), 401
    if not os.environ.get("TELEGRAM_BOT_TOKEN", "").strip():
        return jsonify({"error": "Telegram alerts are not configured on this server."}), 503
 
    token   = secrets.token_urlsafe(24)        # e.g. "aB3xY9..."
    expires = int(time.time()) + 600           # 10 minutes from now
 
    conn = get_db()
 
    # Clean up old unused tokens for this user first
    conn.execute(
        "DELETE FROM telegram_link_tokens WHERE user_id=? AND used=0",
        (user_id,)
    )
    conn.execute(
        "INSERT INTO telegram_link_tokens (token, user_id, expires) VALUES (?,?,?)",
        (token, user_id, expires)
    )
    conn.commit()
    conn.close()
 
    return jsonify({
        "token":    token,
        "tme_link": f"https://t.me/Annapurna_AI_Alerts_Bot?start={token}"
    })
 
 
# ── Toggle Telegram alerts on/off ─────────────────────────────────────────────
@auth_bp.route("/api/telegram/toggle-alerts", methods=["POST"])
def telegram_toggle_alerts():
    """Turns telegram_alerts on or off for the logged-in user."""
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not logged in"}), 401
 
    enabled = int(bool(json_body().get("enabled", 0)))
    if enabled and not os.environ.get("TELEGRAM_BOT_TOKEN", "").strip():
        return jsonify({"error": "Telegram alerts are not configured on this server."}), 503
    conn    = get_db()
    conn.execute(
        "UPDATE users SET telegram_alerts=? WHERE id=?",
        (enabled, user_id)
    )
    conn.commit()
 
    # Also return current connection status
    user = conn.execute(
        "SELECT telegram_chat_id FROM users WHERE id=?", (user_id,)
    ).fetchone()
    conn.close()
 
    return jsonify({
        "ok":        True,
        "enabled":   enabled,
        "connected": user["telegram_chat_id"] is not None
    })
 
 
# ── Check Telegram connection status ──────────────────────────────────────────
@auth_bp.route("/api/telegram/status")
def telegram_status():
    """Frontend polls this to check if farmer has connected Telegram yet."""
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not logged in"}), 401
 
    conn = get_db()
    user = conn.execute(
        "SELECT telegram_chat_id, telegram_alerts FROM users WHERE id=?",
        (user_id,)
    ).fetchone()
    conn.close()
 
    return jsonify({
        "connected": user["telegram_chat_id"] is not None,
        "enabled":   bool(user["telegram_alerts"])
    })


@auth_bp.route("/api/telegram/disconnect", methods=["POST"])
def telegram_disconnect():
    """Clears telegram_chat_id and disables telegram_alerts for the logged-in user."""
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not logged in"}), 401

    conn = get_db()
    conn.execute(
        "UPDATE users SET telegram_chat_id=NULL, telegram_alerts=0 WHERE id=?",
        (user_id,)
    )
    conn.commit()
    conn.close()
    return jsonify({"ok": True, "connected": False, "enabled": False})
