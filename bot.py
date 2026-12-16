import asyncio
import json
import os
import subprocess
import uuid
from pathlib import Path

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    CallbackQueryHandler,
    filters,
    ContextTypes,
)

try:
    from TTS.api import TTS
    TTS_OK = True
except ImportError as e:
    TTS_OK = False
    print(f"TTS not installed: {e}")

TOKEN = os.getenv("BOT_TOKEN")
if not TOKEN:
    raise ValueError("خطأ: لم يتم العثور على متغير البيئة BOT_TOKEN! تأكد من إضافته في إعدادات Railway.")

ADMIN_IDS = {8777227942}
DEV = "@rkpkk"
DEV_URL = "https://t.me/rkpkk"

BASE_DIR = Path(__file__).resolve().parent
OUTPUT_DIR = str(BASE_DIR / "cloned_voices")
TEMP_DIR = str(BASE_DIR / "temp_audio")
SUBSCRIBERS_FILE = BASE_DIR / "subscribers.json"

for folder in (OUTPUT_DIR, TEMP_DIR):
    os.makedirs(folder, exist_ok=True)


def load_subscribers() -> set[int]:
    if not SUBSCRIBERS_FILE.exists():
        return set()
    try:
        data = json.loads(SUBSCRIBERS_FILE.read_text(encoding="utf-8"))
        return {int(uid) for uid in data if str(uid).lstrip("-").isdigit()}
    except Exception as e:
        print(f"Failed to load subscribers: {e}")
        return set()


def save_subscribers(subs: set[int]) -> None:
    SUBSCRIBERS_FILE.write_text(json.dumps(sorted(subs), ensure_ascii=False, indent=2), encoding="utf-8")


SUBSCRIBERS: set[int] = load_subscribers()
# حالات انتظار إدخال الآيدي للأدمن: {admin_id: "add_sub" | "remove_sub"}
admin_states: dict[int, str] = {}


def is_authorized(user_id: int) -> bool:
    return user_id in ADMIN_IDS or user_id in SUBSCRIBERS


def remove(*paths):
    for path in paths:
        if path and os.path.exists(path):
            os.remove(path)


class AudioProcessor:
    @staticmethod
    def convert(src, dst, *options):
        try:
            subprocess.run(["ffmpeg", "-y", "-i", src, *options, dst], capture_output=True, check=True)
            return True
        except (OSError, subprocess.CalledProcessError) as e:
            print(f"ffmpeg error: {e}")
            return False


class VoiceCloner:
    def __init__(self):
        self.tts = None
        self.user_sessions = {}
        self.lock = asyncio.Lock()

    def load_tts(self):
        if not TTS_OK:
            return False
        if self.tts is None:
            try:
                self.tts = TTS("tts_models/multilingual/multi-dataset/xtts_v2", gpu=False)
            except Exception as e:
                print(f"TTS load error: {e}")
                return False
        return True

    def clone(self, voice_path, text):
        if not self.load_tts():
            return None, "TTS failed"
        out_path = f"{OUTPUT_DIR}/clone_{uuid.uuid4().hex}.wav"
        try:
            self.tts.tts_to_file(text=text, speaker_wav=voice_path, language="ar", file_path=out_path)
            return out_path, "success"
        except Exception as e:
            return None, str(e)


cloner = VoiceCloner()


def seconds(duration):
    return duration.total_seconds() if hasattr(duration, "total_seconds") else duration


def unsubscribed_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("المطور + @rkpkk", url=DEV_URL)]
    ])


def admin_panel_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("➕ إضافة مشترك", callback_data="admin_add_sub")],
        [InlineKeyboardButton("➖ حذف مشترك", callback_data="admin_del_sub")],
        [InlineKeyboardButton("📋 عرض المشتركين", callback_data="admin_list_sub")],
    ])


async def send_unsubscribed_notice(update: Update) -> None:
    text = "⚠️ لا يمكنك استخدام البوت.انتَ ما مشترك!"
    if update.callback_query:
        await update.callback_query.message.reply_text(text, reply_markup=unsubscribed_keyboard())
    elif update.message:
        await update.message.reply_text(text, reply_markup=unsubscribed_keyboard())


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    if not is_authorized(user.id):
        await send_unsubscribed_notice(update)
        return

    keyboard = [[
        InlineKeyboardButton("استنساخ الصوت", callback_data="clone"),
        InlineKeyboardButton("المطور + @rkpkk", url=DEV_URL),
    ]]
    await update.message.reply_text(
        f"اهلا بك في بوت استنساخ الاصوات ({user.first_name})\n"
        "- علما يجب ان تكون الصوتيه بين 10-30 ثانيه -\n"
        "- ارسل الصوتيه ثم بعدها النص -",
        reply_markup=InlineKeyboardMarkup(keyboard),
    )


async def admin_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    if user.id not in ADMIN_IDS:
        await send_unsubscribed_notice(update)
        return

    admin_states.pop(user.id, None)
    await update.message.reply_text(
        f"👑 لوحة تحكم المطور الأساسي:\n"
        f"عدد المشتركين الحاليين: {len(SUBSCRIBERS)}",
        reply_markup=admin_panel_keyboard(),
    )


async def handle_voice(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if not is_authorized(user_id):
        await send_unsubscribed_notice(update)
        return

    if not 10 <= seconds(update.message.voice.duration) <= 30:
        await update.message.reply_text("يجب ان تكون الصوتيه بين 10-30 ثانيه", do_quote=True)
        return

    file = await context.bot.get_file(update.message.voice.file_id)
    base = f"{TEMP_DIR}/voice_{uuid.uuid4().hex}"
    ogg_path, wav_path = f"{base}.ogg", f"{base}.wav"
    try:
        await file.download_to_drive(ogg_path)
        ok = await asyncio.to_thread(AudioProcessor.convert, ogg_path, wav_path, "-ac", "1", "-ar", "22050")
    finally:
        remove(ogg_path)

    if not ok:
        await update.message.reply_text("فشل تحويل الصوت، تأكد من تثبيت ffmpeg")
        return

    remove(cloner.user_sessions.get(user_id))
    cloner.user_sessions[user_id] = wav_path
    await update.message.reply_text("تم استلام الصوتية.\nالان ارسل النص المراد استنساخه.", do_quote=True)


async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if not is_authorized(user_id):
        await send_unsubscribed_notice(update)
        return

    text = update.message.text.strip()

    # إذا كان الأدمن في وضع إضافة أو حذف مشترك
    if user_id in ADMIN_IDS and user_id in admin_states:
        action = admin_states.pop(user_id)
        if not text.lstrip("-").isdigit():
            await update.message.reply_text("❌ يرجى إرسال آيدي رقمي صحيح للمستخدم.", reply_markup=admin_panel_keyboard())
            return
        target_id = int(text)

        if action == "add_sub":
            SUBSCRIBERS.add(target_id)
            save_subscribers(SUBSCRIBERS)
            await update.message.reply_text(f"✅ تم إضافة المشترك بنجاح: `{target_id}`", parse_mode="Markdown", reply_markup=admin_panel_keyboard())
            return

        if action == "del_sub":
            if target_id in SUBSCRIBERS:
                SUBSCRIBERS.remove(target_id)
                save_subscribers(SUBSCRIBERS)
                await update.message.reply_text(f"🗑️ تم حذف المشترك: `{target_id}`", parse_mode="Markdown", reply_markup=admin_panel_keyboard())
            else:
                await update.message.reply_text(f"⚠️ المستخدم `{target_id}` غير موجود في قائمة المشتركين.", parse_mode="Markdown", reply_markup=admin_panel_keyboard())
            return

    voice_path = cloner.user_sessions.pop(user_id, None)
    if not voice_path:
        await update.message.reply_text("ارسل الصوتية اولا")
        return

    await update.message.reply_text("جاري استنساخ الصوت...")
    out_path = mp3_path = None
    try:
        async with cloner.lock:
            out_path, status = await asyncio.to_thread(cloner.clone, voice_path, text)
        if not out_path:
            await update.message.reply_text(f"خطأ: {status}")
            return

        mp3_path = out_path.replace(".wav", ".mp3")
        if not await asyncio.to_thread(AudioProcessor.convert, out_path, mp3_path, "-c:a", "libmp3lame"):
            await update.message.reply_text("فشل تحويل الصوت")
            return

        await update.message.reply_text("تم استنساخ الصوت", do_quote=True)
        with open(mp3_path, "rb") as f:
            await update.message.reply_audio(audio=f, filename=os.path.basename(mp3_path), caption=f"المبرمج: {DEV}")
    finally:
        remove(voice_path, out_path, mp3_path)


async def callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    user_id = query.from_user.id

    if not is_authorized(user_id):
        await send_unsubscribed_notice(update)
        return

    data = query.data

    if data == "clone":
        await query.message.reply_text("أرسل الصوتية المطلوبة:")
        return

    if user_id not in ADMIN_IDS:
        return

    if data == "admin_add_sub":
        admin_states[user_id] = "add_sub"
        await query.message.reply_text("أرسل آيدي (ID) المستخدم الذي تريد إضافته كمشترك:")
    elif data == "admin_del_sub":
        admin_states[user_id] = "del_sub"
        await query.message.reply_text("أرسل آيدي (ID) المستخدم الذي تريد حذفه من المشتركين:")
    elif data == "admin_list_sub":
        if not SUBSCRIBERS:
            await query.message.reply_text("لا يوجد مشتركين حالياً.", reply_markup=admin_panel_keyboard())
        else:
            lines = "\n".join(f"• `{uid}`" for uid in sorted(SUBSCRIBERS))
            await query.message.reply_text(f"📋 قائمة المشتركين ({len(SUBSCRIBERS)}):\n{lines}", parse_mode="Markdown", reply_markup=admin_panel_keyboard())


def main():
    app = (
        Application.builder()
        .token(TOKEN)
        .connect_timeout(30)
        .read_timeout(30)
        .write_timeout(60)
        .get_updates_read_timeout(40)
        .build()
    )
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("admin", admin_command))
    app.add_handler(MessageHandler(filters.VOICE, handle_voice))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))
    app.add_handler(CallbackQueryHandler(callback_handler))
    print("Bot running by @rkpkk")
    app.run_polling(bootstrap_retries=-1)


if __name__ == "__main__":
    main()
