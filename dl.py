"""Runs in GitHub Actions: download URL with yt-dlp, send through the Cloudflare Worker.
Files over Telegram's 50 MB bot limit are split: video/audio into playable parts by time, others into byte parts."""
import os, re, glob, json, math, subprocess, urllib.parse, urllib.request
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
NOPOT = ["--extractor-args", "youtube:player_client=android_vr,tv,tv_simply,web_embedded"]
nopot = NOPOT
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

def ytdlp(extra, url=None):
    for f in glob.glob("out/*"): os.remove(f)
    cmd = ["yt-dlp", "--no-playlist", "--no-warnings", "--retries", "5", "--fragment-retries", "10", "-N", "8", "--http-chunk-size", "10M",
           "-o", "out/%(title).60s.%(ext)s", "-f", FMT, "--merge-output-format", "mp4",
           "--max-filesize", "2000M"] + extra + [url or URL]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=900)
    except subprocess.TimeoutExpired:
        print("yt-dlp timeout", extra); return "timeout"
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
    # GitHub's IPs are almost always bot-blocked by YouTube: skip the direct try (saves ~40 s) unless cookies exist
    attempts = [["--cookies", COOKIES] + clients] if COOKIES else []
STREAM_ONLY = re.search(r"(spotify\.com|music\.apple\.com|deezer\.|tidal\.com|music\.yandex)", URL)
if STREAM_ONLY: attempts = []
err = ""
for a in attempts:
    err = ytdlp(a)
    if got(): break
def tor():
    # Tor was installed and started by the workflow while dependencies installed; start it here only if not
    r = subprocess.run(["bash", "-c", "(grep -q 'ControlPort 9051' /etc/tor/torrc 2>/dev/null || { which tor >/dev/null || sudo apt-get install -y -qq tor >/dev/null; "
        "printf 'SocksPort 9050\nControlPort 9051\nCookieAuthentication 0\nExitNodes {us},{de},{nl},{fr},{gb},{ca},{se},{ch}\nStrictNodes 0\n' | sudo tee /etc/tor/torrc >/dev/null; "
        "sudo systemctl restart tor; }) && for i in $(seq 1 40); do curl -s -m 5 --socks5-hostname 127.0.0.1:9050 https://check.torproject.org/api/ip | grep -q true && exit 0; sleep 2; done; exit 1"],
        capture_output=True, text=True)
    print("tor:", r.returncode, r.stderr[-200:])
    return r.returncode == 0

_tor = _warp = None
def tor_ok():
    global _tor
    if _tor is None: _tor = tor()
    return _tor
def warp_ok():
    global _warp
    if _warp is None: _warp = warp()
    return _warp

if not got() and IS_YT:
    status("⬇️ یوتیوب سرور رو محدود کرده؛ دارم از مسیر دیگه دانلود می‌کنم…")
if not got() and IS_YT and tor_ok():
    tp = ["--proxy", "socks5://127.0.0.1:9050"]
    for rnd in range(6):
        if rnd:
            subprocess.run(["bash", "-c", "printf 'AUTHENTICATE \"\"\r\nSIGNAL NEWNYM\r\nQUIT\r\n' | nc -q 2 127.0.0.1 9051; sleep 6"], capture_output=True)
        for a in (tp + nopot, tp):
            err = ytdlp(a)
            if got(): break
        if got(): break

if not got() and IS_YT:
    if warp_ok():
        px = ["--proxy", "socks5://127.0.0.1:40000"]
        for rnd in range(3):
            if rnd:  # new WARP identity = new exit IP
                subprocess.run(["bash", "-c", "warp-cli --accept-tos disconnect; warp-cli --accept-tos registration delete; "
                                "warp-cli --accept-tos registration new && warp-cli --accept-tos mode proxy && warp-cli --accept-tos connect; sleep 5"],
                               capture_output=True)
            for a in (px + nopot, px):
                err = ytdlp(a)
                if got(): break
            if got(): break
def pot():
    """PO-token provider (bgutil) so YouTube treats the request as a real client."""
    r = subprocess.run(["bash", "-c", "docker run -d --name pot -p 4416:4416 brainicism/bgutil-ytdlp-pot-provider >/dev/null && "
                        "pip install -q -U bgutil-ytdlp-pot-provider && sleep 4 && curl -s -m 5 http://127.0.0.1:4416/ping"],
                       capture_output=True, text=True)
    print("pot:", r.stdout[-300:], r.stderr[-300:])
    return r.returncode == 0

def cobalt():
    """Last resort: public cobalt instances download from their own (non-blocked) IPs."""
    ua = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) tg-downloader-bot"}
    try:
        import ssl
        lst = json.loads(urllib.request.urlopen(urllib.request.Request("https://instances.cobalt.best/api/instances.json", headers=ua), timeout=20, context=ssl._create_unverified_context()).read())
    except Exception as e:
        print("cobalt list failed", e); lst = []
    apis = [f"{i.get('protocol','https')}://{i['api']}" for i in sorted(lst, key=lambda i: -(i.get('score') or 0))
            if i.get("online") and i.get("api") and (i.get("services") or {}).get("youtube") is True]
    print("cobalt candidates:", len(apis))
    for api in apis[:15]:
        try:
            req = urllib.request.Request(api.rstrip("/") + "/", method="POST",
                  data=json.dumps({"url": URL, "videoQuality": "720", "filenameStyle": "basic"}).encode(),
                  headers={**ua, "Accept": "application/json", "Content-Type": "application/json"})
            j = json.loads(urllib.request.urlopen(req, timeout=30).read())
            if j.get("status") in ("tunnel", "redirect") and j.get("url"):
                name = (j.get("filename") or "video.mp4").replace("/", "_")[-80:]
                r = subprocess.run(["curl", "-sSL", "-A", ua["User-Agent"], "--max-time", "1500", "-o", f"out/{name}", j["url"]])
                if r.returncode == 0 and os.path.exists(f"out/{name}") and os.path.getsize(f"out/{name}") > 10000:
                    print("cobalt ok via", api); return True
                for f in glob.glob("out/*"): os.remove(f)
            print("cobalt", api, j.get("status"), str(j.get("error"))[:100])
        except Exception as e:
            print("cobalt", api, type(e).__name__, str(e)[:100])
    return False

if not got() and IS_YT and pot():
    for a in ([], ["--proxy", "socks5://127.0.0.1:40000"]):
        err = ytdlp(a)
        if got(): break
if not got() and IS_YT:
    cobalt()

import re
def fx():
    """X/Twitter fallback through the public fxtwitter API (photos and videos)."""
    m = re.search(r"(?:x|twitter|fxtwitter|vxtwitter)\.com/[^/]+/status/(\d+)", URL)
    if not m: return
    try:
        d = json.loads(urllib.request.urlopen(urllib.request.Request(f"https://api.fxtwitter.com/status/{m.group(1)}",
                       headers={"User-Agent": "Mozilla/5.0 tg-downloader-bot"}), timeout=20).read())
        for i, it in enumerate(((d.get("tweet") or {}).get("media") or {}).get("all") or [], 1):
            u = it.get("url"); ext = "mp4" if it.get("type") in ("video", "gif") else "jpg"
            if u: subprocess.run(["curl", "-sSL", "-o", f"out/x_{i:02d}.{ext}", u])
    except Exception as e:
        print("fx failed", e)

UA = {"User-Agent": "Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 Chrome/124 Mobile Safari/537.36"}

def fetch(u, timeout=25):
    return urllib.request.urlopen(urllib.request.Request(u, headers=UA), timeout=timeout)

def pinterest():
    """Pinterest fallback: read the pin page for the 720p MP4 or the original image."""
    try:
        r = fetch(URL); page = r.read().decode("utf-8", "ignore"); final = r.geturl()
        vids = re.findall(r'https://v\d*\.pinimg\.com/videos/[^"\\]+?\.mp4', page)
        hls = re.findall(r'https://v\d*\.pinimg\.com/videos/[^"\\]+?\.m3u8', page)
        imgs = re.findall(r'https://i\.pinimg\.com/originals/[^"\\]+?\.(?:jpg|jpeg|png|gif|webp)', page)
        print("pinterest:", final, len(vids), len(hls), len(imgs))
        if vids:
            v = sorted(set(vids), key=lambda u: ("720p" not in u, u))[0]
            subprocess.run(["curl", "-sSL", "-A", UA["User-Agent"], "-o", "out/pin.mp4", v])
        elif hls:
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", hls[0], "-c", "copy", "out/pin.mp4"])
        elif imgs:
            u = imgs[0]
            subprocess.run(["curl", "-sSL", "-A", UA["User-Agent"], "-o", "out/pin." + u.rsplit(".", 1)[-1], u])
    except Exception as e:
        print("pinterest failed", e)

def music_title():
    """Title of a song page (SoundCloud/Spotify/Apple Music/Deezer...) to look it up on YouTube."""
    r = subprocess.run(["yt-dlp", "--no-warnings", "--skip-download", "--print", "%(artist,uploader)s - %(track,title)s", URL],
                       capture_output=True, text=True, timeout=60) if "soundcloud" in URL else subprocess.CompletedProcess([], 0, "", "")
    t = r.stdout.strip().splitlines()[-1] if r.stdout.strip() else ""
    if not t or t.startswith("NA"):
        try:
            page = fetch(URL).read().decode("utf-8", "ignore")
            m = re.search(r'<meta[^>]+property="og:title"[^>]+content="([^"]+)"', page) or re.search(r"<title>([^<]+)</title>", page)
            d = re.search(r'<meta[^>]+property="og:description"[^>]+content="([^"]+)"', page)
            t = (m.group(1) if m else "") + ((" " + d.group(1).split("·")[0]) if d and "·" in d.group(1) else "")
        except Exception as e:
            print("title failed", e)
    import html as _h
    return _h.unescape(t).replace("| Listen online for free on SoundCloud", "").strip()

MUSIC = re.search(r"(soundcloud\.com|spotify\.com|music\.apple\.com|deezer\.com|deezer\.page\.link|tidal\.com|music\.yandex|music\.youtube\.com|on\.soundcloud\.com)", URL)

def from_youtube_search(q):
    """Download the same song from YouTube search (through Tor/WARP when YouTube blocks the runner)."""
    global err
    status(f"🔎 این آهنگ مستقیم قابل دانلود نیست؛ از یوتیوب پیداش می‌کنم: {q[:60]}")
    aud = ["-x", "--audio-format", "mp3", "--audio-quality", "0", "-f", "ba[ext=m4a]/ba/b"]
    su = f"ytsearch1:{q}"
    for a in (["--proxy", "socks5://127.0.0.1:9050"] + nopot, ["--proxy", "socks5://127.0.0.1:9050"], [], ["--proxy", "socks5://127.0.0.1:40000"] + nopot):
        if "9050" in " ".join(a) and not tor_ok(): continue
        if "40000" in " ".join(a) and not warp_ok(): continue
        err = ytdlp(a + aud, su)
        if got(): return


if not got() and re.search(r"(pinterest\.|pin\.it/)", URL):
    pinterest()
if not got() and MUSIC:
    q = music_title()
    print("music title:", q)
    if q: from_youtube_search(q)

# Direct file links (anything that is not a web page)
if not got():
    try:
        h = fetch(URL, 20)
        ct = h.headers.get("Content-Type", "")
        if "text/html" not in ct:
            name = (re.search(r'filename="?([^";]+)', h.headers.get("Content-Disposition", "")) or [None, ""])[1] \
                   or urllib.parse.unquote(urllib.parse.urlparse(h.geturl()).path.rsplit("/", 1)[-1]) or "file.bin"
            h.close()
            subprocess.run(["curl", "-sSL", "-A", UA["User-Agent"], "--max-filesize", str(2000 * 1024 * 1024), "-o", f"out/{name[-80:]}", URL])
    except Exception as e:
        print("direct failed", e)

GALLERY = False
if not got() and re.search(r"(x|twitter)\.com/", URL):
    fx()
    GALLERY = len(got()) > 1 or any(f.endswith(".jpg") for f in got())
if not got():
    # Photos / carousels / pins / tweets without video: gallery-dl
    subprocess.run(["bash", "-c", "which gallery-dl || pip install -q -U gallery-dl"], capture_output=True)
    gcmd = ["gallery-dl", "-D", "out", "--range", "1-20", URL]
    if COOKIES: gcmd[1:1] = ["--cookies", COOKIES]
    r = subprocess.run(gcmd, capture_output=True, text=True)
    print("gallery-dl:", r.stdout[-800:], r.stderr[-800:])
    GALLERY = bool(got())
    if not GALLERY: err += r.stderr

if GALLERY:
    items = sorted(got())
    status(f"📤 در حال ارسال {len(items)} فایل…")
    ok = 0
    for i, p in enumerate(items, 1):
        ext = p.lower().rsplit(".", 1)[-1]
        if os.path.getsize(p) > 49 * 1024 * 1024: continue
        m, fl = (("sendPhoto", "photo") if ext in ("jpg", "jpeg", "png", "webp") and os.path.getsize(p) < 9 * 1024 * 1024
                 else ("sendVideo", "video") if ext in VID else ("sendAudio", "audio") if ext in AUD else ("sendDocument", "document"))
        ok += send(p, m, fl, last=(i == len(items)))
    if not ok: status("❌ ارسال به تلگرام نشد.")
    raise SystemExit(0)

files = got()
if not files:
    e = err.lower()
    if "drm" in e:
        why = "این آهنگ قفل DRM داره (محتوای پولی Go+) و هیچ دانلودری نمی‌تونه دانلودش کنه."
    elif "not a bot" in e or "sign in" in e:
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
