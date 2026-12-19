"""Runs in GitHub Actions: download URL with yt-dlp, send through the Cloudflare Worker.
Files over Telegram's 50 MB bot limit are split: video/audio into playable parts by time, others into byte parts."""
import os, glob, json, math, subprocess, urllib.parse, urllib.request
URL, CB = os.environ["URL"], os.environ["CALLBACK"].rstrip("/")
Q = urllib.parse.urlencode({k: os.environ[v] for k, v in [("chat_id", "CHAT_ID"), ("msg_id", "MSG_ID"), ("exp", "EXP"), ("sig", "SIG")]})
PART = 47 * 1024 * 1024
VID, AUD = ("mp4", "mov", "webm", "mkv"), ("mp3", "m4a", "ogg", "opus")

def status(text):
    try:
        # Cloudflare blocks the default Python-urllib user agent (error 1010), so send a normal one
        urllib.request.urlopen(urllib.request.Request(f"{CB}/status?{Q}", data=text.encode(), method="POST",
                               headers={"User-Agent": "Mozilla/5.0 tg-downloader-bot", "Content-Type": "text/plain; charset=utf-8"}), timeout=20)
    except Exception as e:
        print("status failed", e)

def send(path, method, field, caption="", last=False):
    url = f"{CB}/upload?{Q}&method={method}&last={'1' if last else '0'}&caption={urllib.parse.quote(caption)}"
    out = subprocess.run(["curl", "-s", "-A", "Mozilla/5.0 tg-downloader-bot", "-X", "POST", "-F", f"{field}=@{path}", url], capture_output=True, text=True)
    print(out.stdout[:300])
    return '"ok":true' in out.stdout.replace(" ", "")

def duration(f):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", f], capture_output=True, text=True)
    try: return float(json.loads(r.stdout)["format"]["duration"])
    except Exception: return 0

status("⬇️ در حال دانلود…")
os.makedirs("out", exist_ok=True)
FMT = "bv*[height<=720][ext=mp4]+ba[ext=m4a]/b[height<=720]/bv*[height<=720]+ba/b/best"
IS_YT = any(h in URL for h in ("youtube.com", "youtu.be", "youtube-nocookie.com"))
COOKIES = None
if IS_YT:
    try:
        ck = urllib.request.urlopen(urllib.request.Request(f"{CB}/cookies?{Q}", data=b"", method="POST",
                                    headers={"User-Agent": "Mozilla/5.0 tg-downloader-bot"}), timeout=20).read().decode()
        if ck.strip():
            COOKIES = "cookies.txt"
            open(COOKIES, "w").write(ck)
    except Exception as e:
        print("cookies unavailable", type(e).__name__)

def got():
    return [f for f in glob.glob("out/*") if not f.endswith((".part", ".ytdl", ".temp"))]

def ytdlp(extra):
    for f in glob.glob("out/*"): os.remove(f)
    cmd = ["yt-dlp", "--no-playlist", "--no-warnings", "--retries", "5", "--fragment-retries", "10",
           "-o", "out/%(title).60s.%(ext)s", "-f", FMT, "--merge-output-format", "mp4",
           "--max-filesize", "2000M"] + extra + [URL]
    r = subprocess.run(cmd, capture_output=True, text=True)
    print(" ".join(extra), "\n", r.stdout[-1500:], r.stderr[-1500:])
    return r.stderr

def warp():
    """Route through Cloudflare WARP (socks5 proxy) so YouTube sees a non-datacenter IP."""
    sh = """set -e
curl -fsSL https://pkg.cloudflareclient.com/pubkey.gpg | sudo gpg --yes --dearmor -o /usr/share/keyrings/cloudflare-warp-archive-keyring.gpg
echo "deb [signed-by=/usr/share/keyrings/cloudflare-warp-archive-keyring.gpg] https://pkg.cloudflareclient.com/ $(lsb_release -cs) main" | sudo tee /etc/apt/sources.list.d/cloudflare-client.list >/dev/null
sudo apt-get update -qq >/dev/null && sudo apt-get install -y -qq cloudflare-warp >/dev/null
sleep 3
warp-cli --accept-tos registration new || true
warp-cli --accept-tos mode proxy
warp-cli --accept-tos proxy port 40000 || true
warp-cli --accept-tos connect
for i in $(seq 1 20); do warp-cli --accept-tos status | grep -q Connected && break; sleep 1; done
warp-cli --accept-tos status"""
    r = subprocess.run(["bash", "-c", sh], capture_output=True, text=True)
    print("warp:", r.stdout[-500:], r.stderr[-500:])
    return r.returncode == 0

attempts = [[]]
if IS_YT:
    clients = ["--extractor-args", "youtube:player_client=default,tv_simply,web_safari,mweb"]
    if COOKIES: attempts = [["--cookies", COOKIES]]
    attempts += [clients]
err = ""
for a in attempts:
    err = ytdlp(a)
    if got(): break
if not got() and IS_YT:
    status("⬇️ یوتیوب سرور رو محدود کرده؛ دارم از مسیر دیگه دانلود می‌کنم…")
    if warp():
        px = ["--proxy", "socks5://127.0.0.1:40000"]
        for a in (px, px + clients):
            err = ytdlp(a)
            if got(): break
files = got()
if not files:
    e = err.lower()
    if "not a bot" in e or "sign in" in e:
        why = "یوتیوب این دانلود رو مسدود کرد (تشخیص ربات). چند دقیقه بعد دوباره بفرست."
    elif "private" in e or "login" in e or "log in" in e:
        why = "این لینک خصوصیه یا ورود لازم داره."
    elif "larger than max-filesize" in e or "file is larger" in e:
        why = "فایل بیشتر از ۲ گیگه."
    elif "unsupported url" in e:
        why = "این سایت پشتیبانی نمی‌شه."
    else:
        why = "دانلود نشد. لینک رو چک کن و دوباره بفرست."
    status("❌ " + why)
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
