"""
bot.py — Annapurna AI Telegram Bot
====================================
Farmers click "Connect Telegram" on the website →
website opens t.me/Annapurna_AI_Alerts_Bot?start=TOKEN →
bot receives token → looks up their web account →
saves chat_id → farm location already in DB → alerts start ✅

Run in a separate terminal:  python bot.py
"""

import sqlite3
import os
import time
from .database import DB_PATH

try:
    import telebot
except ImportError as exc:
    raise RuntimeError("Install project dependencies before starting the Telegram bot.") from exc

BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
if not BOT_TOKEN:
    raise RuntimeError("Set TELEGRAM_BOT_TOKEN in the local environment before starting the Telegram bot.")
bot = telebot.TeleBot(BOT_TOKEN)


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


# ── /start  (with or without token) ──────────────────────────────────────────
@bot.message_handler(commands=["start"])
def handle_start(message):
    chat_id = str(message.chat.id)
    parts   = message.text.strip().split()
    token   = parts[1] if len(parts) > 1 else None

    # ── OTP delivery flow: /start otp_<token> ────────────────────────────────
    if token and token.startswith("otp_"):
        otp_token = token[4:]   # strip "otp_" prefix
        conn = get_db()
        now  = int(time.time())

        row = conn.execute(
            "SELECT * FROM otp_tokens WHERE token=? AND used=0",
            (otp_token,)
        ).fetchone()

        if not row:
            bot.send_message(chat_id,
                "❌ This OTP link is invalid or has already been used.\n\n"
                "Please go back to the website and click *Send OTP* again.",
                parse_mode="Markdown"
            )
            conn.close()
            return

        if now > row["expires"]:
            bot.send_message(chat_id,
                "⏰ This OTP link has expired (valid for 10 minutes).\n\n"
                "Please go back to the website and click *Send OTP* again.",
                parse_mode="Markdown"
            )
            conn.close()
            return

        # Save the chat_id so /api/otp/verify can link Telegram automatically
        conn.execute(
            "UPDATE otp_tokens SET chat_id=? WHERE token=?",
            (chat_id, otp_token)
        )

        # For login purpose: also update the user's telegram_chat_id right away
        if row["purpose"] == "login":
            phone = row["phone"]
            p_short = phone[-10:] if len(phone) >= 10 else phone
            conn.execute(
                """UPDATE users SET telegram_chat_id=?
                   WHERE phone=? OR phone=?""",
                (chat_id, phone, p_short)
            )

        conn.commit()
        conn.close()

        otp_code = row["otp"]
        purpose_label = "sign in" if row["purpose"] == "login" else "verify your phone"

        bot.send_message(chat_id,
            f"🔐 *Your Annapurna AI OTP*\n\n"
            f"Use this code to {purpose_label}:\n\n"
            f"```\n{otp_code}\n```\n\n"
            f"⏳ Valid for *10 minutes*. Do not share it with anyone.\n\n"
            f"_— Annapurna AI_ 🌾",
            parse_mode="Markdown"
        )
        return

    # ── Telegram account-linking flow: /start <link_token> ───────────────────
    if token:
        conn = get_db()
        now  = int(time.time())

        row = conn.execute("""
            SELECT t.user_id, t.expires, t.used,
                   u.name, fp.lat, fp.lon, fp.location_label
            FROM   telegram_link_tokens t
            JOIN   users       u  ON u.id  = t.user_id
            LEFT JOIN farm_profile fp ON fp.user_id = t.user_id
            WHERE  t.token = ?
        """, (token,)).fetchone()

        if not row:
            bot.send_message(chat_id,
                "❌ This link is invalid.\n\n"
                "Please go back to the website and click "
                "*Connect Telegram* again.",
                parse_mode="Markdown"
            )
            conn.close()
            return

        if row["used"]:
            bot.send_message(chat_id,
                "⚠️ This link has already been used.\n\n"
                "If you need to reconnect, go to Settings on the website "
                "and click *Connect Telegram* again.",
                parse_mode="Markdown"
            )
            conn.close()
            return

        if now > row["expires"]:
            bot.send_message(chat_id,
                "⏰ This link has expired (valid for 10 minutes).\n\n"
                "Please go back to the website and click "
                "*Connect Telegram* again.",
                parse_mode="Markdown"
            )
            conn.close()
            return

        # ── All good — save chat_id and mark token as used ────────────────────
        conn.execute("""
            UPDATE users SET telegram_chat_id = ?, telegram_alerts = 1
            WHERE id = ?
        """, (chat_id, row["user_id"]))

        conn.execute("UPDATE telegram_link_tokens SET used=1 WHERE token=?", (token,))
        conn.commit()
        conn.close()

        location = row["location_label"] or "your farm"
        name     = row["name"].split()[0]

        has_location = row["lat"] is not None

        if has_location:
            bot.send_message(chat_id,
                f"✅ *Connected successfully, {name}!*\n\n"
                f"📍 Farm location: *{location}*\n\n"
                f"You'll now receive:\n"
                f"  🌅 Daily morning weather summary at 7 AM\n"
                f"  ⚠️ Instant danger alerts (rain, heat, frost, wind)\n\n"
                f"— Annapurna AI \n"
                f" Intelligence in every Harvest!",
                parse_mode="Markdown"
            )
        else:
            bot.send_message(chat_id,
                f"✅ *Connected, {name}!*\n\n"
                f"⚠️ Please set your farm location on the website first "
                f"(Weather section → enter your location).\n"
                f"Once set, alerts will start automatically.\n\n"
                f"_— Annapurna AI_ 🌾",
                parse_mode="Markdown"
            )
        return

    # ── No token → generic welcome ────────────────────────────────────────────
    # Check if already linked
    conn = get_db()
    user = conn.execute(
        "SELECT name FROM users WHERE telegram_chat_id=?", (chat_id,)
    ).fetchone()
    conn.close()

    if user:
        bot.send_message(chat_id,
            f"🌾 Welcome back, {user['name'].split()[0]}!\n\n"
            f"You're already connected to Annapurna AI.\n\n"
            f"Commands:\n"
            f"❌ /stop — Stop receiving alerts",
            parse_mode="Markdown"
        )
    else:
        bot.send_message(chat_id,
            "🌾 *Welcome to Annapurna AI!*\n\n"
            "To receive weather alerts, please:\n\n"
            "1. Log in to the Annapurna AI website\n"
            "2. Go to ⚙️ *Settings*\n"
            "3. Enable *Telegram Weather Alerts*\n"
            "4. Click *Connect Telegram* button\n\n"
            "_— Annapurna AI: Intelligence in every Harvest!_ 🌾",
            parse_mode="Markdown"
        )


# ── /stop ─────────────────────────────────────────────────────────────────────
@bot.message_handler(commands=["stop"])
def handle_stop(message):
    chat_id = str(message.chat.id)
    conn    = get_db()
    conn.execute(
        "UPDATE users SET telegram_alerts=0 WHERE telegram_chat_id=?",
        (chat_id,)
    )
    conn.commit()
    conn.close()

    bot.send_message(chat_id,
        "❌ You've been unsubscribed from Annapurna AI weather alerts.\n\n"
        "You can re-enable them anytime from Settings on the website. 🌾"
    )


# ── Any other message ─────────────────────────────────────────────────────────
@bot.message_handler(func=lambda m: True)
def handle_other(message):
    bot.send_message(message.chat.id,
        "🌾 *Annapurna AI Bot*\n\n"
        "Commands:\n"
        "❌ /stop — Stop receiving alerts\n\n"
        "To manage alerts, visit ⚙️ Settings on the website.",
        parse_mode="Markdown"
    )


if __name__ == "__main__":
    print("🤖 Annapurna AI Alerts Bot is running...")
    print("   Listening for farmers...\n")
    bot.infinity_polling()
