import asyncio
import html
import logging
import os
import sys
from datetime import datetime
import requests

from telegram import (
    Update,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
)
from telegram.ext import (
    ApplicationBuilder,
    CommandHandler,
    CallbackQueryHandler,
    ContextTypes,
    Application,
)

from hunter_config import (
    TELEGRAM_BOT_TOKEN,
    DEFAULT_CHAT_ID,
    REQUIRED_CHANNEL_ID,
    REQUIRED_CHANNEL_URL,
)
from database import HunterDatabase
from notifier import (
    build_alert_message,
    build_inline_keyboard,
    check_channel_membership,
    format_time_diff,
    get_join_channel_keyboard,
    parse_datetime,
)
from scrapers.reddit_worker import RedditWorker
from scrapers.telegram_worker import TelegramChannelWorker
from scrapers.hn_worker import HackerNewsWorker
from scrapers.github_worker import GitHubWorker
from scrapers.claudecoupons_worker import ClaudeCouponsWorker
from scrapers.wayback_worker import WaybackWorker
from scrapers.note_worker import NoteWorker

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO
)
logger = logging.getLogger("YokgasHunter")

db = HunterDatabase()
START_TIME = datetime.now()
workers = []

CHANNEL_DISPLAY = html.escape(str(REQUIRED_CHANNEL_ID))

def get_join_prompt_text() -> str:
    """Pesan wajib join channel sebelum menggunakan bot."""
    return (
        "🔒 <b>Akses Terkunci — Wajib Join Channel</b>\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"Untuk menggunakan bot ini dan menerima notifikasi update link <b>Claude Pro</b> otomatis, "
        f"kamu wajib bergabung ke channel resmi kami terlebih dahulu:\n\n"
        f"📢 Channel : <b>{CHANNEL_DISPLAY}</b>\n"
        f"🔗 Link    : {html.escape(REQUIRED_CHANNEL_URL)}\n\n"
        "Setelah bergabung, klik tombol <b>\"✅ Saya Sudah Join\"</b> di bawah untuk verifikasi."
    )

def get_main_menu_keyboard() -> InlineKeyboardMarkup:
    """Menu tombol interaktif utama."""
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("📜 5 Link Claude Terbaru", callback_data="btn_history_claude")
        ],
        [
            InlineKeyboardButton("📊 Cek Status & Statistik", callback_data="btn_status"),
            InlineKeyboardButton("🧪 Tes Notifikasi", callback_data="btn_test")
        ],
        [
            InlineKeyboardButton("📢 Channel Resmi", url=REQUIRED_CHANNEL_URL),
            InlineKeyboardButton("🔄 Refresh Menu", callback_data="btn_refresh")
        ]
    ])

def build_welcome_text(first_name: str) -> str:
    safe_name = html.escape(first_name or "Kawan")
    return (
        f"👋 <b>Halo, {safe_name}! Selamat Datang di Yokgas Hunter Bot!</b>\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        "🤖 Bot ini beroperasi <b>24 Jam Non-Stop</b> memantau dan memburu link referral <b>Claude Pro</b> secara live:\n\n"
        "🎁 <b>Claude Pro 7-Day Free Guest Pass</b>\n"
        "   • Trial resmi Claude Pro dari Anthropic (<code>claude.ai/referral/...</code>)\n"
        "   • Dipantau real-time 24 jam non-stop dari berbagai sumber publik\n\n"
        f"📢 <b>Channel Wajib:</b> {CHANNEL_DISPLAY}\n"
        "✅ <b>Status Kamu:</b> <code>Terverifikasi & Aktif Menerima Notifikasi</code>\n"
        "🔔 <i>Setiap kali ada link baru, bot akan LANGSUNG mengirimkannya ke chat ini agar kamu bisa 1-klik klaim sebelum kuotanya hangus!</i>\n\n"
        "👇 <b>Silakan pilih menu di bawah:</b>"
    )

def format_history_text(limit: int = 5) -> tuple[str, InlineKeyboardMarkup]:
    """Menyusun teks rekapan 5 link Claude referral terbaru (tanpa info pengirim/sumber)."""
    recents = db.get_recent_referrals(limit=limit)
    if not recents:
        return (
            "🕒 <b>REKAPAN LINK REFERRAL CLAUDE PRO</b>\n"
            "━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            "Belum ada link Claude yang tersimpan di sesi database ini.\n"
            "Scraper sedang memantau secara live 24/7.\n"
            "Begitu link pertama muncul, bot akan langsung kirim ke sini!",
            InlineKeyboardMarkup([
                [InlineKeyboardButton("🔄 Refresh History", callback_data="btn_history_claude")],
                [InlineKeyboardButton("🔙 Menu Utama", callback_data="btn_refresh")]
            ])
        )

    lines = [
        "🕒 <b>REKAPAN 5 LINK REFERRAL CLAUDE TERBARU</b>",
        "━━━━━━━━━━━━━━━━━━━━━━━━━━",
        "<i>(Diurutkan dari yang paling baru ditemukan)</i>\n"
    ]

    buttons = []
    for idx, r in enumerate(recents, start=1):
        dt = parse_datetime(r.get("discovered_at"))
        dt_str = dt.strftime("%d %b %Y, %H:%M:%S WIB") if dt else "Baru saja"
        time_ago = format_time_diff(r.get("discovered_at"))
        code = html.escape(str(r.get("code", "")))
        url = r.get("url", f"https://claude.ai/referral/{r.get('code', '')}")

        lines.append(
            f"<b>{idx}. 🎁 Claude Pro 7-Day Guest Pass</b>\n"
            f"   🔗 Kode  : <code>{code}</code>\n"
            f"   ⏱ Waktu : <b>{dt_str}</b> <i>({time_ago})</i>\n"
        )
        buttons.append([InlineKeyboardButton(f"⚡ Klaim Link #{idx} ({str(r.get('code', ''))[:10]}...)", url=url)])

    buttons.append([InlineKeyboardButton("🔄 Refresh History", callback_data="btn_history_claude")])
    buttons.append([InlineKeyboardButton("🔙 Menu Utama", callback_data="btn_refresh")])

    text = "\n".join(lines) + "\n💡 <i>Klik tombol di atas untuk langsung klaim sebelum kuotanya hangus!</i>"
    return text, InlineKeyboardMarkup(buttons)

def build_status_text() -> str:
    stats = db.get_stats()
    uptime = str(datetime.now() - START_TIME).split(".")[0]
    return (
        "📊 <b>STATISTIK & MONITORING YOKGAS BOT</b>\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"⏱ <b>Uptime:</b> {uptime}\n"
        f"👥 <b>Total Subscriber Aktif:</b> {stats['active_subscribers']} user\n"
        f"🎯 <b>Total Link Claude Ditemukan:</b> {stats['total_referrals']} link\n"
        f"📢 <b>Channel Wajib:</b> {CHANNEL_DISPLAY}\n\n"
        "🟢 <b>Status Sistem:</b> 7 Mesin Scraper Claude Aktif 24/7 Non-Stop"
    )

async def ensure_joined_or_prompt(update: Update, context: ContextTypes.DEFAULT_TYPE, from_callback: bool = False) -> bool:
    """Pastikan user sudah join channel wajib sebelum akses command/menu/notifikasi."""
    user = update.effective_user
    chat = update.effective_chat
    if not user or not chat:
        return False

    status = await check_channel_membership(context.bot, user.id, use_cache=False)

    if status is True:
        db.add_subscriber(chat.id)
        return True

    if status is False:
        db.remove_subscriber(chat.id)
        prompt_text = get_join_prompt_text()
        markup = get_join_channel_keyboard()
        if from_callback and update.callback_query:
            await update.callback_query.answer(
                f"Wajib join channel {REQUIRED_CHANNEL_ID} dulu!",
                show_alert=True
            )
            try:
                await update.callback_query.edit_message_text(
                    text=prompt_text,
                    parse_mode="HTML",
                    reply_markup=markup,
                    disable_web_page_preview=True
                )
            except Exception:
                await update.callback_query.message.reply_text(
                    text=prompt_text,
                    parse_mode="HTML",
                    reply_markup=markup,
                    disable_web_page_preview=True
                )
        elif update.message:
            await update.message.reply_text(
                text=prompt_text,
                parse_mode="HTML",
                reply_markup=markup,
                disable_web_page_preview=True
            )
        return False

    # status is None (error API Telegram, biasanya bot belum dijadikan Admin)
    err_text = (
        "⚠️ <b>Verifikasi keanggotaan channel sedang gagal.</b>\n"
        f"Pastikan bot ini sudah dijadikan <b>Admin</b> di channel {CHANNEL_DISPLAY}, lalu coba lagi."
    )
    if from_callback and update.callback_query:
        await update.callback_query.answer(
            "Gagal cek keanggotaan channel. Pastikan bot sudah menjadi Admin di channel.",
            show_alert=True
        )
    elif update.message:
        await update.message.reply_text(text=err_text, parse_mode="HTML")
    return False

# ==================== TELEGRAM COMMAND HANDLERS ====================

async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handler /start dan /menu dengan verifikasi wajib join channel."""
    if not await ensure_joined_or_prompt(update, context, from_callback=False):
        return

    user = update.effective_user
    welcome_text = build_welcome_text(user.first_name if user else "Kawan")
    await update.message.reply_text(
        welcome_text,
        parse_mode="HTML",
        reply_markup=get_main_menu_keyboard(),
        disable_web_page_preview=True
    )

async def cmd_history(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handler /history untuk melihat 5 link Claude terbaru."""
    if not await ensure_joined_or_prompt(update, context, from_callback=False):
        return

    text, markup = format_history_text(limit=5)
    await update.message.reply_text(text, parse_mode="HTML", reply_markup=markup, disable_web_page_preview=True)

async def cmd_status(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handler /status untuk melihat kondisi scanner dan subscriber aktif."""
    if not await ensure_joined_or_prompt(update, context, from_callback=False):
        return

    await update.message.reply_text(build_status_text(), parse_mode="HTML", reply_markup=get_main_menu_keyboard())

async def cmd_test(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handler /test untuk melihat contoh tampilan notifikasi."""
    if not await ensure_joined_or_prompt(update, context, from_callback=False):
        return

    sample_code = "demo_SAMPLE7dayPASS"
    sample_url = f"https://claude.ai/referral/{sample_code}"
    alert_text = build_alert_message(
        code=sample_code,
        discovered_at=datetime.now(),
        target_name="Claude",
        url=sample_url
    )
    markup = build_inline_keyboard(sample_url)
    await update.message.reply_text(text=alert_text, parse_mode="HTML", reply_markup=markup)

async def on_button_click(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handler callback inline keyboard."""
    query = update.callback_query
    if not query or not query.from_user or not query.message:
        return

    data = query.data
    user_id = query.from_user.id
    chat_id = query.message.chat_id

    if data == "btn_check_join":
        status = await check_channel_membership(context.bot, user_id, use_cache=False)
        if status is True:
            db.add_subscriber(chat_id)
            await query.answer("✅ Verifikasi berhasil! Kamu sudah bergabung.", show_alert=False)
            welcome_text = build_welcome_text(query.from_user.first_name or "Kawan")
            try:
                await query.edit_message_text(
                    text=welcome_text,
                    parse_mode="HTML",
                    reply_markup=get_main_menu_keyboard(),
                    disable_web_page_preview=True
                )
            except Exception:
                await query.message.reply_text(
                    text=welcome_text,
                    parse_mode="HTML",
                    reply_markup=get_main_menu_keyboard(),
                    disable_web_page_preview=True
                )
        elif status is False:
            db.remove_subscriber(chat_id)
            await query.answer(
                f"❌ Kamu belum join channel {REQUIRED_CHANNEL_ID}. Silakan join dulu!",
                show_alert=True
            )
        else:
            await query.answer(
                "⚠️ Gagal memverifikasi. Pastikan bot sudah menjadi Admin di channel.",
                show_alert=True
            )
        return

    if not await ensure_joined_or_prompt(update, context, from_callback=True):
        return

    await query.answer()

    if data == "btn_history_claude":
        text, markup = format_history_text(limit=5)
        try:
            await query.edit_message_text(text=text, parse_mode="HTML", reply_markup=markup, disable_web_page_preview=True)
        except Exception:
            pass
    elif data == "btn_status":
        try:
            await query.edit_message_text(text=build_status_text(), parse_mode="HTML", reply_markup=get_main_menu_keyboard())
        except Exception:
            pass
    elif data == "btn_test":
        sample_code = "demo_SAMPLE7dayPASS"
        sample_url = f"https://claude.ai/referral/{sample_code}"
        alert_text = build_alert_message(
            code=sample_code,
            discovered_at=datetime.now(),
            target_name="Claude",
            url=sample_url
        )
        markup = build_inline_keyboard(sample_url)
        await query.message.reply_text(text=alert_text, parse_mode="HTML", reply_markup=markup)
    elif data == "btn_refresh":
        welcome_text = build_welcome_text(query.from_user.first_name or "Kawan")
        try:
            await query.edit_message_text(
                text=welcome_text,
                parse_mode="HTML",
                reply_markup=get_main_menu_keyboard(),
                disable_web_page_preview=True
            )
        except Exception:
            pass

# ==================== LIFECYCLE & BACKGROUND WORKERS ====================

async def auto_relay_watcher(app: Application):
    """
    Jika berjalan di GitHub Actions, watcher ini memantau waktu jalan.
    Saat mendekati 5 jam 15 menit, dia otomatis trigger workflow baru
    lewat GitHub Actions API agar scanning bersambung 24/7 non-stop tanpa downtime!
    """
    max_runtime = int(os.environ.get("MAX_RUNTIME", str(5 * 3600 + 15 * 60)))
    await asyncio.sleep(max_runtime)

    print("[RELAY] Batas runtime sesi tercapai. Memulai auto-relay ke GitHub Actions berikutnya...")
    gh_token = os.environ.get("GH_PAT") or os.environ.get("GITHUB_TOKEN")
    repo = os.environ.get("GITHUB_REPOSITORY", "griyanimes-madari/yok")

    if gh_token:
        try:
            url = f"https://api.github.com/repos/{repo}/actions/workflows/bot.yml/dispatches"
            headers = {"Authorization": f"token {gh_token}", "Accept": "application/vnd.github.v3+json"}
            r = requests.post(url, headers=headers, json={"ref": "main"}, timeout=10)
            print(f"[RELAY] Trigger workflow baru status: {r.status_code}")
        except Exception as e:
            print(f"[RELAY ERR] Gagal trigger dispatch: {e}")

    # Hentikan bot polling dengan bersih agar GitHub Actions beralih ke commit & run berikutnya
    app.stop_running()

async def start_workers(app: Application):
    """Mulai seluruh 7 mesin pemantau Claude secara concurrent di event loop."""
    bot = app.bot

    # Daftarkan default admin ID jika ada
    if DEFAULT_CHAT_ID:
        db.add_subscriber(DEFAULT_CHAT_ID)
        print(f"[INIT] Admin ID {DEFAULT_CHAT_ID} terdaftar.")

    print(f"[INIT] Wajib join channel aktif: {REQUIRED_CHANNEL_ID} ({REQUIRED_CHANNEL_URL})")

    # Inisialisasi 7 worker khusus Claude
    workers.append(RedditWorker(bot))
    workers.append(TelegramChannelWorker(bot))
    workers.append(HackerNewsWorker(bot))
    workers.append(GitHubWorker(bot))
    workers.append(ClaudeCouponsWorker(bot))
    workers.append(WaybackWorker(bot))
    workers.append(NoteWorker(bot))

    # Jalankan semua worker sebagai task background
    for w in workers:
        asyncio.create_task(w.run())

    # Jalankan watcher relay jika ada MAX_RUNTIME
    if os.environ.get("GITHUB_ACTIONS") == "true":
        asyncio.create_task(auto_relay_watcher(app))

    print("[YOKGAS HUNTER READY] Seluruh 7 mesin pemantau Claude aktif 24 Jam Non-Stop!")

def main():
    if not TELEGRAM_BOT_TOKEN:
        print("[ERROR] TELEGRAM_BOT_TOKEN belum diatur!")
        sys.exit(1)

    print("=====================================================")
    print("          YOKGAS HUNTER: CLAUDE 24/7 BOT             ")
    print("=====================================================")

    app = ApplicationBuilder().token(TELEGRAM_BOT_TOKEN).post_init(start_workers).build()

    # Handlers Perintah
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("menu", cmd_start))
    app.add_handler(CommandHandler("history", cmd_history))
    app.add_handler(CommandHandler("claude", cmd_history))
    app.add_handler(CommandHandler("status", cmd_status))
    app.add_handler(CommandHandler("test", cmd_test))

    # Handlers Tombol Callback
    app.add_handler(CallbackQueryHandler(on_button_click))

    print("[*] Polling Telegram aktif untuk publik. Menunggu user dan scanning...")
    app.run_polling(drop_pending_updates=True)

if __name__ == "__main__":
    main()
