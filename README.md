# tg-downloader-bot

ربات تلگرام دانلودر لینک، کاملاً رایگان و بدون سرور:

- **Cloudflare Worker** (`worker/`): همیشه روشن، webhook تلگرام رو می‌گیره و برای هر لینک یک job در GitHub Actions اجرا می‌کنه.
- **GitHub Actions** (`.github/workflows/download.yml` + `dl.py`): با yt-dlp دانلود می‌کنه و فایل رو از طریق Worker به تلگرام می‌فرسته.

حداکثر حجم: ۵۰ مگابایت (محدودیت Bot API تلگرام).
