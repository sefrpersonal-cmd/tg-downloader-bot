"""Runs in GitHub Actions: download URL with yt-dlp, send through the Cloudflare Worker.
Files over Telegram's 50 MB bot limit are split: video/audio into playable parts by time, others into byte parts."""
import os, glob, json, math, subprocess, urllib.parse, urllib.request
URL, CB = os.environ["URL"], os.environ["CALLBACK"].rstrip("/")
Q = urllib.parse.urlencode({k: os.environ[v] for k, v in [("chat_id", "CHAT_ID"), ("msg_id", "MSG_ID"), ("exp", "EXP"), ("sig", "SIG")]})
PART = 47 * 1024 * 1024
VID, AUD = ("mp4", "mov", "webm", "mkv"), ("mp3", "m4a", "ogg", "opus")

def status(text):
    try:
        urllib.request.urlopen(urllib.request.Request(f"{CB}/status?{Q}", data=text.encode(), method="POST"), timeout=20)
    except Exception as e:
        print("status failed", e)

def send(path, method, field, caption="", last=False):
    url = f"{CB}/upload?{Q}&method={method}&last={'1' if last else '0'}&caption={urllib.parse.quote(caption)}"
    out = subprocess.run(["curl", "-s", "-X", "POST", "-F", f"{field}=@{path}", url], capture_output=True, text=True)
    print(out.stdout[:300])
    return '"ok":true' in out.stdout.replace(" ", "")

def duration(f):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", f], capture_output=True, text=True)
    try: return float(json.loads(r.stdout)["format"]["duration"])
    except Exception: return 0

status("⬇️ در حال دانلود…")
os.makedirs("out", exist_ok=True)
cmd = ["yt-dlp", "--no-playlist", "--no-warnings", "-o", "out/%(title).60s.%(ext)s",
       "-f", "bv*[height<=720][ext=mp4]+ba[ext=m4a]/b[height<=720]/bv*[height<=720]+ba/b/best",
       "--merge-output-format", "mp4", "--max-filesize", "2000M", URL]
r = subprocess.run(cmd, capture_output=True, text=True)
print(r.stdout[-2000:], r.stderr[-2000:])
files = [f for f in glob.glob("out/*") if not f.endswith((".part", ".ytdl"))]
if not files:
    status("❌ دانلود نشد. لینک خصوصیه، پشتیبانی نمی‌شه یا بیشتر از ۲ گیگه.")
    raise SystemExit(0)
f = max(files, key=os.path.getsize)
size = os.path.getsize(f)
ext = f.lower().rsplit(".", 1)[-1]
method, field = ("sendVideo", "video") if ext in VID else ("sendAudio", "audio") if ext in AUD else ("sendDocument", "document")

if size <= 49 * 1024 * 1024:
    status("📤 در حال ارسال…")
    if not send(f, method, field, last=True): status("❌ ارسال به تلگرام نشد. دوباره امتحان کن.")
    raise SystemExit(0)

n = math.ceil(size / PART)
os.makedirs("parts", exist_ok=True)
dur = duration(f) if ext in VID + AUD else 0
if dur:
    seg = max(10, int(dur / n * 0.92))
    subprocess.run(["ffmpeg", "-v", "error", "-i", f, "-map", "0", "-c", "copy", "-f", "segment", "-segment_time", str(seg),
                    "-reset_timestamps", "1", f"parts/part%03d.{ext}"], check=False)
    parts = sorted(glob.glob("parts/*"))
    if not parts or max(os.path.getsize(p) for p in parts) > 49 * 1024 * 1024:
        for p in parts: os.remove(p)
        dur = 0
if not dur:
    base = os.path.basename(f)
    subprocess.run(["split", "-b", str(PART), "-d", "-a", "3", f, f"parts/{base}."], check=True)
    parts = sorted(glob.glob("parts/*"))
    method, field = "sendDocument", "document"
total = len(parts)
for i, p in enumerate(parts, 1):
    status(f"📤 ارسال تکه {i} از {total} ({size // (1024*1024)} مگابایت)…")
    cap = f"تکه {i} از {total}" + ("" if dur else " — بعد از دانلود همه، با 7-Zip/ZArchiver تکه اول رو باز کن تا یکی بشن")
    if not send(p, method, field, cap, last=(i == total)):
        status(f"❌ ارسال تکه {i} نشد.")
        break
