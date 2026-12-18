"""Runs in GitHub Actions: download URL with yt-dlp, send through the Cloudflare Worker."""
import os, glob, subprocess, urllib.parse, urllib.request
URL, CB = os.environ["URL"], os.environ["CALLBACK"].rstrip("/")
Q = urllib.parse.urlencode({k: os.environ[v] for k, v in [("chat_id", "CHAT_ID"), ("msg_id", "MSG_ID"), ("exp", "EXP"), ("sig", "SIG")]})
MAX = 49 * 1024 * 1024

def status(text):
    try:
        urllib.request.urlopen(urllib.request.Request(f"{CB}/status?{Q}", data=text.encode(), method="POST"), timeout=20)
    except Exception as e:
        print("status failed", e)

status("⬇️ در حال دانلود…")
os.makedirs("out", exist_ok=True)
cmd = ["yt-dlp", "--no-playlist", "--no-warnings", "-o", "out/%(title).60s.%(ext)s",
       "-f", "b[filesize<49M]/b[filesize_approx<49M]/bv*[filesize<40M]+ba/bv*[height<=480]+ba/b[height<=480]/b/best",
       "--merge-output-format", "mp4", "--max-filesize", "49M", URL]
r = subprocess.run(cmd, capture_output=True, text=True)
print(r.stdout[-2000:], r.stderr[-2000:])
files = [f for f in glob.glob("out/*") if not f.endswith((".part", ".ytdl"))]
if not files:
    status("❌ دانلود نشد. لینک خصوصیه، پشتیبانی نمی‌شه یا فایل بیشتر از ۵۰ مگابایته.")
    raise SystemExit(0)
f = max(files, key=os.path.getsize)
if os.path.getsize(f) > MAX:
    status("❌ فایل بیشتر از ۵۰ مگابایته و تلگرام اجازه نمی‌ده.")
    raise SystemExit(0)
ext = f.lower().rsplit(".", 1)[-1]
method, field = ("sendVideo", "video") if ext in ("mp4", "mov", "webm", "mkv") else \
                ("sendAudio", "audio") if ext in ("mp3", "m4a", "ogg", "opus") else ("sendDocument", "document")
status("📤 در حال ارسال…")
out = subprocess.run(["curl", "-s", "-X", "POST", "-F", f"{field}=@{f}", f"{CB}/upload?{Q}&method={method}"], capture_output=True, text=True)
print(out.stdout[:500])
if '"ok":true' not in out.stdout.replace(" ", ""):
    status("❌ ارسال به تلگرام نشد. دوباره امتحان کن.")
