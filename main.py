import os
import time
import threading
import tempfile
from urllib.parse import urlparse

import requests
import yt_dlp
import imageio_ffmpeg
from flask import Flask, request, abort

TOKEN = os.environ["BOT_TOKEN"]
WEBHOOK_SECRET = os.environ["WEBHOOK_SECRET"]
RENDER_URL = os.environ["RENDER_EXTERNAL_URL"].rstrip("/")

API = f"https://api.telegram.org/bot{TOKEN}/"
WEBHOOK_PATH = f"/webhook/{WEBHOOK_SECRET}"
MAX_FILE_SIZE = 45 * 1024 * 1024

app = Flask(__name__)

SUPPORT_ID = "@Ss_Pox_1"

INSTAGRAM = "انســۘــتـ‌اگـࢪا۾ 🖤"
YOUTUBE = "یـــۘــᤣتـ‌ᤣب 🤍"
MUSIC = "داטּــۘــلــᤣد آهـ‍‍‌ـטּــگ 🎶"
HELP = "راهــۘـــטּـما 🎗️"
SUPPORT = "پشــۘــتـ‌؎ــبـ‌انے زےـڪس ء 🖤"

menu = {
    "keyboard": [[INSTAGRAM], [YOUTUBE], [MUSIC], [HELP], [SUPPORT]],
    "resize_keyboard": True
}

# Per-chat state and search results. These are in-memory, so a Render restart
# clears pending searches but does not affect the bot's existing configuration.
music_waiting = set()
music_results = {}
state_lock = threading.Lock()


def telegram_call(method, data=None, files=None, timeout=30):
    response = requests.post(API + method, data=data, files=files, timeout=timeout)
    response.raise_for_status()
    result = response.json()
    if not result.get("ok"):
        raise RuntimeError(result.get("description", "Telegram API error"))
    return result.get("result")


def send_message(chat_id, text, keyboard=None):
    data = {"chat_id": chat_id, "text": text}
    if keyboard:
        data["reply_markup"] = __import__("json").dumps(keyboard, ensure_ascii=False)
    telegram_call("sendMessage", data=data)


def valid_url(url):
    try:
        host = (urlparse(url).hostname or "").lower()
        return (
            host == "youtube.com" or host.endswith(".youtube.com")
            or host == "youtu.be" or host == "instagram.com"
            or host.endswith(".instagram.com")
        )
    except Exception:
        return False


def download_video(url, folder):
    options = {
        "format": "best[ext=mp4]/best",
        "outtmpl": os.path.join(folder, "video.%(ext)s"),
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "max_filesize": MAX_FILE_SIZE,
        "socket_timeout": 30,
        "retries": 2,
    }
    with yt_dlp.YoutubeDL(options) as ydl:
        ydl.download([url])
    for name in os.listdir(folder):
        path = os.path.join(folder, name)
        if os.path.isfile(path):
            return path
    return None


def send_video(chat_id, path):
    if os.path.getsize(path) > MAX_FILE_SIZE:
        send_message(chat_id, "حجم فایل زیاد است و فعلاً ارسال نمی‌شود.")
        return
    extension = os.path.splitext(path)[1].lower()
    method = "sendVideo" if extension == ".mp4" else "sendDocument"
    field = "video" if method == "sendVideo" else "document"
    with open(path, "rb") as file:
        telegram_call(method, data={"chat_id": chat_id}, files={field: file}, timeout=180)


def search_youtube_music(query):
    options = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "extract_flat": "in_playlist",
        "socket_timeout": 25,
    }
    with yt_dlp.YoutubeDL(options) as ydl:
        info = ydl.extract_info(f"ytsearch5:{query}", download=False)
    entries = info.get("entries") or []
    results = []
    for item in entries:
        if not item:
            continue
        video_id = item.get("id")
        url = item.get("url") or (f"https://www.youtube.com/watch?v={video_id}" if video_id else None)
        if not url:
            continue
        results.append({
            "id": video_id,
            "url": url,
            "title": item.get("title") or "آهنگ بدون نام",
            "duration": item.get("duration"),
            "uploader": item.get("uploader") or item.get("channel") or "",
        })
    return results


def download_audio(url, folder):
    # imageio-ffmpeg supplies an FFmpeg binary inside the Python environment,
    # so audio can be converted to MP3 without changing Render's system setup.
    options = {
        "format": "bestaudio/best",
        "outtmpl": os.path.join(folder, "%(id)s.%(ext)s"),
        "ffmpeg_location": imageio_ffmpeg.get_ffmpeg_exe(),
        "postprocessors": [{
            "key": "FFmpegExtractAudio",
            "preferredcodec": "mp3",
            "preferredquality": "192",
        }],
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "max_filesize": MAX_FILE_SIZE,
        "socket_timeout": 40,
        "retries": 2,
    }
    with yt_dlp.YoutubeDL(options) as ydl:
        ydl.download([url])
    for name in os.listdir(folder):
        path = os.path.join(folder, name)
        if os.path.isfile(path) and os.path.getsize(path) > 0:
            return path
    return None


def send_audio(chat_id, path, title, performer=""):
    if os.path.getsize(path) > MAX_FILE_SIZE:
        send_message(chat_id, "حجم آهنگ بیشتر از حد مجاز ارسال تلگرام است.")
        return
    extension = os.path.splitext(path)[1].lower()
    if extension != ".mp3":
        raise RuntimeError("MP3 conversion did not complete")
    data = {"chat_id": chat_id, "title": title[:64]}
    if performer:
        data["performer"] = performer[:64]
    with open(path, "rb") as file:
        telegram_call("sendAudio", data=data, files={"audio": file}, timeout=180)


def show_music_results(chat_id, query):
    send_message(chat_id, "در حال جستجوی آهنگ در یوتیوب... 🎵")
    results = search_youtube_music(query)
    if not results:
        send_message(chat_id, "آهنگی پیدا نشد. نام آهنگ یا خواننده را دقیق‌تر بفرست.")
        return
    with state_lock:
        music_results[chat_id] = results
        music_waiting.discard(chat_id)
    buttons = []
    for index, item in enumerate(results):
        title = item["title"]
        if len(title) > 55:
            title = title[:52] + "..."
        buttons.append([{"text": f"🎵 {index + 1}. {title}", "callback_data": f"music:{index}"}])
    telegram_call("sendMessage", data={
        "chat_id": chat_id,
        "text": "آهنگ موردنظرت را انتخاب کن تا فایل صوتی‌اش دانلود و ارسال شود:",
        "reply_markup": __import__("json").dumps({"inline_keyboard": buttons}, ensure_ascii=False),
    })


def handle_music_selection(callback):
    callback_id = callback.get("id")
    data = callback.get("data", "")
    message = callback.get("message") or {}
    chat_id = (message.get("chat") or {}).get("id")
    if not chat_id or not data.startswith("music:"):
        return
    try:
        index = int(data.split(":", 1)[1])
        with state_lock:
            results = music_results.get(chat_id, [])
            item = results[index]
        if callback_id:
            telegram_call("answerCallbackQuery", data={"callback_query_id": callback_id, "text": "دانلود شروع شد..."})
        send_message(chat_id, "در حال دانلود آهنگ، کمی صبر کن... ⏳")
        with tempfile.TemporaryDirectory() as folder:
            path = download_audio(item["url"], folder)
            if not path:
                raise RuntimeError("Audio file was not created")
            send_audio(chat_id, path, item["title"], item.get("uploader", ""))
    except Exception as error:
        print("Music download error:", error)
        if callback_id:
            try:
                telegram_call("answerCallbackQuery", data={"callback_query_id": callback_id, "text": "دانلود انجام نشد."})
            except Exception:
                pass
        send_message(chat_id, "دانلود این آهنگ انجام نشد. لطفاً آهنگ دیگری را انتخاب کن.")


def handle_message(message):
    chat_id = message["chat"]["id"]

    if "text" not in message:
        return
    text = message["text"].strip()

    if text == "/start":
        with state_lock:
            music_waiting.discard(chat_id)
        send_message(
            chat_id,
            """ســۘــلام - ؏ـزیز 🖤.

بہ ربــۘــات دانـ‍لودر ᴢᴇxx خـــۘــᤣش امــدے 🖤🎶.
لــۘــطفاً یڪے از گزینــۘــ‍ه ها؎ زیـر را انــۘــتـ‌خاب ڪن 🎗️🖤.""",
            menu,
        )

    elif text == INSTAGRAM:
        with state_lock:
            music_waiting.discard(chat_id)
        send_message(chat_id, """بہ بـخـءـش دانــۘــلـود اینـــ̉ـستـاگـِࢪام خـ؏ـوش امدے ء لطفاً لیــۘـــטּـڪ پـست یا ویــۘــدیـᤣ را بفـــۘــرست ... 🎶🖤.""")

    elif text == YOUTUBE:
        with state_lock:
            music_waiting.discard(chat_id)
        send_message(chat_id, """بہ بـخـءـش دانــۘــلود یــۘــᤣتـ‌ᤣب خـ؏ـوش امدے ء لطفاً لیــۘـــטּـڪ ویدیــᤣ را بفرســۘــت ... 🎶🖤.""")

    elif text == MUSIC:
        with state_lock:
            music_waiting.add(chat_id)
        send_message(chat_id, "نام آهنگ یا نام خواننده را بفرست؛ مثلاً: آهنگ محراب 🎵")

    elif text == HELP:
        with state_lock:
            music_waiting.discard(chat_id)
        send_message(chat_id, f"""راهـטּــ̉ـماے استـءـفاده از ربات ᴢᴇxx 💤🖤.

1. بـخـءـش مـᤣردنظــۘــر خـءـود را انتـ‌خاب ڪن .

2. لیــۘــنڪ محتـ‌وا را بفــۘــرست .

3. منتـ‌ظر پاســۘــخ ربات بـ‌۾ــاـטּ .

پشتیبانی: {SUPPORT_ID}""")

    elif text == SUPPORT:
        with state_lock:
            music_waiting.discard(chat_id)
        send_message(chat_id, f"""بہ پشتـ‌یبانے ᴢᴇxx خـءوش امدے ء 🖤͚👋🏾͚ ..
اگــۘــر مشڪلے دارے ء پیــۘــام خـᤣد را بفـِࢪست .

{SUPPORT_ID}""")

    else:
        with state_lock:
            waiting_for_music = chat_id in music_waiting
        if waiting_for_music and not text.startswith(("http://", "https://", "/")):
            try:
                show_music_results(chat_id, text)
            except Exception as error:
                print("Music search error:", error)
                send_message(chat_id, "جستجوی آهنگ فعلاً انجام نشد. کمی بعد دوباره تلاش کن.")
            return

        if text.startswith(("http://", "https://")):
            if not valid_url(text):
                send_message(chat_id, "لـــۘـــטּــڪ ارســۘــالے درسـت نــ̉ـیست 🙂❌ .")
                return
            send_message(chat_id, "درحـءـال بررسے ء درخواست شمـا ء هستیـءـم ... ⏳\nلطفاً ڪمے صبر ڪن .")
            try:
                with tempfile.TemporaryDirectory() as folder:
                    path = download_video(text, folder)
                    if not path:
                        raise RuntimeError("No file")
                    send_video(chat_id, path)
            except Exception as error:
                print("Download error:", error)
                send_message(chat_id, "متـاسفانہ مشڪلے پیـءش امد ⚠️⚠️..\nلطفاً دوبـار؏ تـ‌لاش ڪن .. 🖤.")
        else:
            send_message(chat_id, "از منوی ربات یک بخش را انتخاب کن؛ برای آهنگ، دکمه دانلود آهنگ را بزن. 🎵")


def process_update(update):
    try:
        callback = update.get("callback_query")
        if callback:
            handle_music_selection(callback)
            return
        message = update.get("message")
        if message:
            handle_message(message)
    except Exception as error:
        print("Update error:", error)


@app.route("/", methods=["GET"])
def home():
    return "ZEXX Downloader is running!"


@app.route(WEBHOOK_PATH, methods=["POST"])
def webhook():
    secret = request.headers.get("X-Telegram-Bot-Api-Secret-Token")
    if secret != WEBHOOK_SECRET:
        abort(403)
    update = request.get_json(silent=True) or {}
    threading.Thread(target=process_update, args=(update,), daemon=True).start()
    return "OK", 200


def set_webhook():
    url = RENDER_URL + WEBHOOK_PATH
    try:
        response = requests.post(API + "setWebhook", json={
            "url": url,
            "secret_token": WEBHOOK_SECRET,
            "drop_pending_updates": False,
            "allowed_updates": ["message", "callback_query"],
        }, timeout=30)
        print("Webhook setup:", response.text)
    except Exception as error:
        print("Webhook setup error:", error)


set_webhook()
