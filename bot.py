"""Telegram bot: link downloader. Runs as a webhook web service (Render free)."""
import os, re, asyncio, tempfile, logging, glob
from aiohttp import web
from telegram import Update
from telegram.ext import Application, CommandHandler, MessageHandler, ContextTypes, filters
import yt_dlp

logging.basicConfig(level=logging.INFO)
TOKEN = os.environ["BOT_TOKEN"]
BASE_URL = os.environ.get("RENDER_EXTERNAL_URL") or os.environ["BASE_URL"]
SECRET = os.environ.get("WEBHOOK_SECRET", "change-me")
PORT = int(os.environ.get("PORT", "10000"))
MAX_BYTES = 49 * 1024 * 1024  # Telegram Bot API upload limit is 50 MB
URL_RE = re.compile(r"https?://\S+")

async def start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "سلام! 👋\n"
        "📥 هر لینکی (یوتیوب، اینستاگرام، تیک‌تاک، توییتر، فایل مستقیم و…) بفرست تا دانلودش کنم.")

def _download(url: str, outdir: str) -> str:
    opts = {
        "outtmpl": os.path.join(outdir, "%(title).60s.%(ext)s"),
        "format": "b[filesize<49M]/bv*[filesize<40M]+ba/b/best",
        "merge_output_format": "mp4",
        "noplaylist": True, "quiet": True,
        "max_filesize": MAX_BYTES,
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        ydl.extract_info(url, download=True)
    files = sorted(glob.glob(os.path.join(outdir, "*")), key=os.path.getsize)
    if not files:
        raise RuntimeError("no file")
    return files[-1]

async def handle_link(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    m = URL_RE.search(update.message.text or "")
    if not m:
        await update.message.reply_text("یه لینک بفرست 🙂"); return
    msg = await update.message.reply_text("⏳ در حال دانلود…")
    with tempfile.TemporaryDirectory() as d:
        try:
            path = await asyncio.to_thread(_download, m.group(0), d)
        except Exception as e:
            logging.exception(e)
            await msg.edit_text("❌ دانلود نشد. لینک خصوصیه، پشتیبانی نمی‌شه یا فایل بیشتر از ۵۰ مگه.")
            return
        if os.path.getsize(path) > MAX_BYTES:
            await msg.edit_text("❌ فایل بیشتر از ۵۰ مگابایته و تلگرام اجازه نمی‌ده."); return
        await msg.edit_text("📤 در حال ارسال…")
        with open(path, "rb") as f:
            if path.lower().endswith((".mp4", ".mov", ".webm", ".mkv")):
                await update.message.reply_video(f, supports_streaming=True, read_timeout=300, write_timeout=300)
            elif path.lower().endswith((".mp3", ".m4a", ".ogg", ".opus")):
                await update.message.reply_audio(f, read_timeout=300, write_timeout=300)
            else:
                await update.message.reply_document(f, read_timeout=300, write_timeout=300)
        await msg.delete()

async def main():
    app = Application.builder().token(TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_link))
    await app.initialize(); await app.start()
    await app.bot.set_webhook(f"{BASE_URL}/webhook", secret_token=SECRET, drop_pending_updates=True)

    async def webhook(req: web.Request):
        if req.headers.get("X-Telegram-Bot-Api-Secret-Token") != SECRET:
            return web.Response(status=403)
        await app.update_queue.put(Update.de_json(await req.json(), app.bot))
        return web.Response(text="ok")

    async def health(_):
        return web.Response(text="alive")

    web_app = web.Application()
    web_app.router.add_post("/webhook", webhook)
    web_app.router.add_get("/", health)
    runner = web.AppRunner(web_app); await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", PORT).start()
    await asyncio.Event().wait()

if __name__ == "__main__":
    asyncio.run(main())
