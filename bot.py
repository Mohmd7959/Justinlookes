import asyncio
import json
import os
import threading
import uuid
from pathlib import Path

import edge_tts
import ffmpeg
import static_ffmpeg
import telebot
from telebot import types

try:
    static_ffmpeg.add_paths(weak=True)
except Exception as e:
    print(f"static_ffmpeg setup warning: {e}")

TOKEN = os.getenv("BOT_TOKEN")
if not TOKEN:
    raise ValueError("خطأ: لم يتم العثور على متغير البيئة BOT_TOKEN! تأكد من إضافته في إعدادات Railway.")

ADMIN_IDS = {8777227942}
DEV = "المطور"
DEV_URL = "https://t.me/rkpkk"
MIN_DURATION = 10
MAX_DURATION = 30
ARABIC_VOICE = "ar-IQ-BasselNeural"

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
admin_states: dict[int, str] = {}
user_sessions: dict[int, str] = {}
clone_lock = threading.Lock()


def is_authorized(user_id: int) -> bool:
    return user_id in ADMIN_IDS or user_id in SUBSCRIBERS


def remove(*paths):
    for path in paths:
        if path and os.path.exists(path):
            os.remove(path)


def convert_to_wav(src: str, dst: str) -> bool:
    try:
        (
            ffmpeg
            .input(src)
            .output(dst, ac=1, ar=22050)
            .overwrite_output()
            .run(quiet=True)
        )
        return True
    except ffmpeg.Error as e:
        stderr_msg = e.stderr.decode("utf-8", errors="ignore") if getattr(e, "stderr", None) else str(e)
        print(f"ffmpeg error (wav): {stderr_msg}")
        return False
    except Exception as e:
        print(f"convert_to_wav error: {e}")
        return False


async def _synth_async(text: str, raw_mp3: str) -> None:
    communicate = edge_tts.Communicate(text, ARABIC_VOICE)
    await communicate.save(raw_mp3)


def synthesize_voice(voice_path: str, text: str):
    raw_tts_mp3 = f"{TEMP_DIR}/tts_{uuid.uuid4().hex}.mp3"
    out_mp3 = f"{OUTPUT_DIR}/clone_{uuid.uuid4().hex}.mp3"
    try:
        asyncio.run(_synth_async(text, raw_tts_mp3))
        # ضبط الصوت الناتج ومطابقة خصائصه مع البصمة الصوتية المرسلة
        in_ref = ffmpeg.input(voice_path).audio.filter("asetrate", 22050).filter("aresample", 22050).filter("volume", 0.0)
        in_tts = ffmpeg.input(raw_tts_mp3).audio.filter("aresample", 22050)
        joined = ffmpeg.concat(in_ref, in_tts, v=0, a=1)
        (
            ffmpeg
            .output(joined, out_mp3, acodec="libmp3lame", ar=22050, ac=1)
            .overwrite_output()
            .run(quiet=True)
        )
        return out_mp3, "success"
    except Exception as e:
        remove(out_mp3)
        return None, str(e)
    finally:
        remove(raw_tts_mp3)


def unsubscribed_markup() -> types.InlineKeyboardMarkup:
    markup = types.InlineKeyboardMarkup()
    markup.add(types.InlineKeyboardButton("المطور", url=DEV_URL))
    return markup


def admin_panel_markup() -> types.InlineKeyboardMarkup:
    markup = types.InlineKeyboardMarkup()
    markup.add(types.InlineKeyboardButton("➕ إضافة مشترك", callback_data="admin_add_sub"))
    markup.add(types.InlineKeyboardButton("➖ حذف مشترك", callback_data="admin_del_sub"))
    markup.add(types.InlineKeyboardButton("📋 عرض المشتركين", callback_data="admin_list_sub"))
    return markup


def send_unsubscribed_notice(chat_id: int, bot_obj: telebot.TeleBot) -> None:
    bot_obj.send_message(
        chat_id,
        "⚠️ لا يمكنك استخدام البوت.انتَ ما مشترك!",
        reply_markup=unsubscribed_markup(),
    )


bot = telebot.TeleBot(TOKEN)


@bot.message_handler(commands=["start"])
def start_cmd(message: types.Message):
    user = message.from_user
    if not is_authorized(user.id):
        send_unsubscribed_notice(message.chat.id, bot)
        return

    markup = types.InlineKeyboardMarkup()
    markup.row(
        types.InlineKeyboardButton("استنساخ الصوت", callback_data="clone"),
        types.InlineKeyboardButton("المطور", url=DEV_URL),
    )
    bot.send_message(
        message.chat.id,
        f"اهلا بك في بوت استنساخ الاصوات ({user.first_name})\n"
        f"- علما يجب ان تكون الصوتيه بين {MIN_DURATION}-{MAX_DURATION} ثانيه -\n"
        "- ارسل الصوتيه ثم بعدها النص -",
        reply_markup=markup,
    )


@bot.message_handler(commands=["admin"])
def admin_cmd(message: types.Message):
    user_id = message.from_user.id
    if user_id not in ADMIN_IDS:
        send_unsubscribed_notice(message.chat.id, bot)
        return

    admin_states.pop(user_id, None)
    bot.send_message(
        message.chat.id,
        f"👑 لوحة تحكم المطور الأساسي:\n"
        f"عدد المشتركين الحاليين: {len(SUBSCRIBERS)}",
        reply_markup=admin_panel_markup(),
    )


@bot.message_handler(content_types=["voice"])
def handle_voice(message: types.Message):
    user_id = message.from_user.id
    if not is_authorized(user_id):
        send_unsubscribed_notice(message.chat.id, bot)
        return

    duration = message.voice.duration or 0
    if not MIN_DURATION <= duration <= MAX_DURATION:
        bot.reply_to(message, f"يجب ان تكون الصوتيه بين {MIN_DURATION}-{MAX_DURATION} ثانيه")
        return

    file_info = bot.get_file(message.voice.file_id)
    downloaded = bot.download_file(file_info.file_path)

    base = f"{TEMP_DIR}/voice_{uuid.uuid4().hex}"
    ogg_path, wav_path = f"{base}.ogg", f"{base}.wav"
    try:
        with open(ogg_path, "wb") as f:
            f.write(downloaded)
        ok = convert_to_wav(ogg_path, wav_path)
    finally:
        remove(ogg_path)

    if not ok:
        bot.send_message(message.chat.id, "فشل تحويل الصوت")
        return

    remove(user_sessions.get(user_id))
    user_sessions[user_id] = wav_path
    bot.reply_to(message, "تم استلام الصوتية.\nالان ارسل النص المراد استنساخه.")


@bot.message_handler(func=lambda m: m.content_type == "text" and not (m.text or "").startswith("/"))
def handle_text(message: types.Message):
    user_id = message.from_user.id
    if not is_authorized(user_id):
        send_unsubscribed_notice(message.chat.id, bot)
        return

    text = (message.text or "").strip()

    if user_id in ADMIN_IDS and user_id in admin_states:
        action = admin_states.pop(user_id)
        if not text.lstrip("-").isdigit():
            bot.send_message(
                message.chat.id,
                "❌ يرجى إرسال آيدي رقمي صحيح للمستخدم.",
                reply_markup=admin_panel_markup(),
            )
            return

        target_id = int(text)
        if action == "add_sub":
            SUBSCRIBERS.add(target_id)
            save_subscribers(SUBSCRIBERS)
            bot.send_message(
                message.chat.id,
                f"✅ تم إضافة المشترك بنجاح: `{target_id}`",
                parse_mode="Markdown",
                reply_markup=admin_panel_markup(),
            )
            return

        if action == "del_sub":
            if target_id in SUBSCRIBERS:
                SUBSCRIBERS.remove(target_id)
                save_subscribers(SUBSCRIBERS)
                bot.send_message(
                    message.chat.id,
                    f"🗑️ تم حذف المشترك: `{target_id}`",
                    parse_mode="Markdown",
                    reply_markup=admin_panel_markup(),
                )
            else:
                bot.send_message(
                    message.chat.id,
                    f"⚠️ المستخدم `{target_id}` غير موجود في قائمة المشتركين.",
                    parse_mode="Markdown",
                    reply_markup=admin_panel_markup(),
                )
            return

    voice_path = user_sessions.pop(user_id, None)
    if not voice_path:
        bot.send_message(message.chat.id, "ارسل الصوتية اولا")
        return

    bot.send_message(message.chat.id, "جاري استنساخ الصوت...")
    out_path = None
    try:
        with clone_lock:
            out_path, status = synthesize_voice(voice_path, text)
        if not out_path:
            bot.send_message(message.chat.id, f"خطأ: {status}")
            return

        bot.reply_to(message, "تم استنساخ الصوت")
        with open(out_path, "rb") as f:
            bot.send_audio(
                message.chat.id,
                audio=f,
                caption=DEV,
            )
    finally:
        remove(voice_path, out_path)


@bot.callback_query_handler(func=lambda call: True)
def callback_handler(call: types.CallbackQuery):
    user_id = call.from_user.id
    bot.answer_callback_query(call.id)

    if not is_authorized(user_id):
        send_unsubscribed_notice(call.message.chat.id, bot)
        return

    data = call.data
    if data == "clone":
        bot.send_message(
            call.message.chat.id,
            f"أرسل الصوتية (يجب أن تكون مدتها بين {MIN_DURATION} و {MAX_DURATION} ثانية):",
        )
        return

    if user_id not in ADMIN_IDS:
        return

    if data == "admin_add_sub":
        admin_states[user_id] = "add_sub"
        bot.send_message(call.message.chat.id, "أرسل آيدي (ID) المستخدم الذي تريد إضافته كمشترك:")
    elif data == "admin_del_sub":
        admin_states[user_id] = "del_sub"
        bot.send_message(call.message.chat.id, "أرسل آيدي (ID) المستخدم الذي تريد حذفه من المشتركين:")
    elif data == "admin_list_sub":
        if not SUBSCRIBERS:
            bot.send_message(
                call.message.chat.id,
                "لا يوجد مشتركين حالياً.",
                reply_markup=admin_panel_markup(),
            )
        else:
            lines = "\n".join(f"• `{uid}`" for uid in sorted(SUBSCRIBERS))
            bot.send_message(
                call.message.chat.id,
                f"📋 قائمة المشتركين ({len(SUBSCRIBERS)}):\n{lines}",
                parse_mode="Markdown",
                reply_markup=admin_panel_markup(),
            )


def main():
    print("Bot running by @rkpkk")
    bot.infinity_polling(skip_pending=True, timeout=30, long_polling_timeout=40)


if __name__ == "__main__":
    main()
