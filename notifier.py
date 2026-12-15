import time
from datetime import datetime
from typing import Optional, Union
from telegram import Bot, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.constants import ChatMemberStatus
from telegram.error import TelegramError

from database import HunterDatabase
from hunter_config import REQUIRED_CHANNEL_ID, REQUIRED_CHANNEL_URL

db = HunterDatabase()

JOINED_STATUSES = {
    ChatMemberStatus.MEMBER,
    ChatMemberStatus.ADMINISTRATOR,
    ChatMemberStatus.OWNER,
}

MEMBERSHIP_CACHE_TTL = 120  # detik
_membership_cache: dict[int, tuple[bool, float]] = {}

def get_join_channel_keyboard() -> InlineKeyboardMarkup:
    """Tombol wajib join channel + cek ulang."""
    channel_label = str(REQUIRED_CHANNEL_ID) if str(REQUIRED_CHANNEL_ID).startswith("@") else "Channel Resmi"
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(f"📢 Join {channel_label}", url=REQUIRED_CHANNEL_URL)],
        [InlineKeyboardButton("✅ Saya Sudah Join", callback_data="btn_check_join")],
    ])

async def check_channel_membership(bot: Bot, user_id: int, use_cache: bool = True) -> Optional[bool]:
    """
    Cek apakah user sudah join channel wajib.
    Return:
      - True  : sudah join (member/admin/owner)
      - False : belum join / sudah keluar / dibanned
      - None  : gagal cek karena error API Telegram (misal bot belum jadi Admin di channel)
    """
    if not REQUIRED_CHANNEL_ID:
        return True

    now = time.monotonic()
    if use_cache:
        cached = _membership_cache.get(user_id)
        if cached and cached[1] > now:
            return cached[0]

    try:
        member = await bot.get_chat_member(chat_id=REQUIRED_CHANNEL_ID, user_id=user_id)
        is_member = member.status in JOINED_STATUSES or (
            member.status == ChatMemberStatus.RESTRICTED and bool(getattr(member, "is_member", False))
        )
        _membership_cache[user_id] = (is_member, now + MEMBERSHIP_CACHE_TTL)
        return is_member
    except TelegramError as e:
        err_msg = str(e).lower()
        if "user not found" in err_msg or "participant_id_invalid" in err_msg:
            _membership_cache[user_id] = (False, now + MEMBERSHIP_CACHE_TTL)
            return False
        print(f"[FORCE-SUB WARN] Gagal cek membership user {user_id} di {REQUIRED_CHANNEL_ID}: {e} (pastikan bot adalah Admin di channel!)")
        return None
    except Exception as e:
        print(f"[FORCE-SUB WARN] Error cek membership user {user_id}: {e}")
        return None

def parse_datetime(dt_val: Union[datetime, str, None]) -> Optional[datetime]:
    if not dt_val:
        return None
    if isinstance(dt_val, datetime):
        return dt_val
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(str(dt_val).split(".")[0], fmt)
        except Exception:
            continue
    return None

def format_time_diff(discovered_at: Union[datetime, str, None] = None) -> str:
    """Format selisih waktu persis (e.g. '14 detik lalu', '3 menit lalu')."""
    dt = parse_datetime(discovered_at)
    if not dt:
        return "Baru saja"
    diff = (datetime.now() - dt).total_seconds()
    if diff < 0:
        return "Baru saja"
    if diff < 60:
        return f"{int(max(1, diff))} detik lalu"
    elif diff < 3600:
        return f"{int(diff // 60)} menit lalu"
    elif diff < 86400:
        return f"{int(diff // 3600)} jam lalu"
    else:
        return f"{int(diff // 86400)} hari lalu"

TARGET_METAS = {
    "Claude": {"emoji": "🎁", "desc": "7 hari Claude Pro gratis"},
    "Manus AI": {"emoji": "🤖", "desc": "500 Credits Manus AI gratis"},
    "ChatGPT": {"emoji": "🟢", "desc": "Akses ChatGPT Plus / Promo gratis"},
    "Grok": {"emoji": "⚡", "desc": "Trial SuperGrok / Grok xAI gratis"}
}

def build_alert_message(
    code: str,
    source: str = "",
    author: str = "",
    snippet: str = "",
    discovered_at: Union[datetime, str, None] = None,
    target_name: str = "Claude",
    url: Optional[str] = None
) -> str:
    """Template pesan Telegram broadcast Claude Referral (tanpa info pengirim/sumber)."""
    time_str = format_time_diff(discovered_at)
    meta = TARGET_METAS.get(target_name, {"emoji": "🎁", "desc": "Akses gratis"})
    emoji = meta["emoji"]
    desc = meta["desc"]
    full_url = url or f"https://claude.ai/referral/{code}"

    msg = (
        f"{emoji} <b>{target_name} Referral Link</b> <i>({time_str})</i>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"🔗 Link : {full_url}\n\n"
        f"⚡ <i>Segera klik tombol di bawah untuk klaim {desc} sebelum kuota hangus!</i>"
    )
    return msg

def build_inline_keyboard(url: str, source_url: Optional[str] = None) -> InlineKeyboardMarkup:
    """Tombol interaktif klaim instan 1-klik (tanpa tautan sumber asli)."""
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("⚡ KLAIM CLAUDE SEKARANG (1-Click)", url=url)]
    ])

async def send_referral_alert(
    bot: Bot,
    code: str,
    url: str,
    source: str = "",
    author: str = "",
    snippet: str = "",
    source_url: Optional[str] = None,
    target_name: str = "Claude"
):
    """Kirim notifikasi broadcast hanya ke subscriber yang masih join channel wajib."""
    subscribers = db.get_subscribers()
    if not subscribers:
        print(f"[!] Tidak ada subscriber aktif untuk menerima kode: {code}")
        return

    text = build_alert_message(code, source, author, snippet, datetime.now(), target_name, url)
    reply_markup = build_inline_keyboard(url, source_url)

    for chat_id in subscribers:
        # Pastikan subscriber privat masih join channel wajib sebelum terima update
        if chat_id > 0:
            joined = await check_channel_membership(bot, chat_id, use_cache=True)
            if joined is False:
                db.remove_subscriber(chat_id)
                print(f"[SKIP BROADCAST] User {chat_id} belum/tidak lagi join {REQUIRED_CHANNEL_ID}, dihapus dari subscriber aktif.")
                continue
            if joined is None:
                continue

        try:
            await bot.send_message(
                chat_id=chat_id,
                text=text,
                parse_mode="HTML",
                reply_markup=reply_markup,
                disable_web_page_preview=False
            )
            print(f"[BROADCAST CLAUDE] Terkirim ke chat {chat_id}: {code}")
        except TelegramError as e:
            if "blocked" in str(e).lower() or "user is deactivated" in str(e).lower():
                db.remove_subscriber(chat_id)
        except Exception:
            pass
