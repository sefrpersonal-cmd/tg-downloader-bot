// Cloudflare Worker: Telegram webhook front-end. Heavy downloads run in GitHub Actions.
// Secrets: BOT_TOKEN, GH_TOKEN, SIGN_KEY, WEBHOOK_SECRET. Vars: GH_REPO (owner/repo), GH_WORKFLOW (file name)
const TG = (env, m) => `https://api.telegram.org/bot${env.BOT_TOKEN}/${m}`;
const URL_RE = /https?:\/\/\S+/;
const enc = new TextEncoder();

async function hmac(key, msg) {
  const k = await crypto.subtle.importKey("raw", enc.encode(key), { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  const s = await crypto.subtle.sign("HMAC", k, enc.encode(msg));
  return [...new Uint8Array(s)].map(b => b.toString(16).padStart(2, "0")).join("");
}
async function tg(env, method, body) {
  const r = await fetch(TG(env, method), { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) });
  return r.json();
}
async function verify(env, p) {
  if (!p.get("sig") || Number(p.get("exp")) < Date.now() / 1000) return false;
  return (await hmac(env.SIGN_KEY, `${p.get("chat_id")}|${p.get("msg_id")}|${p.get("exp")}`)) === p.get("sig");
}

export default {
  async fetch(req, env) {
    const u = new URL(req.url);

    if (u.pathname === "/setup" && u.searchParams.get("key") === env.WEBHOOK_SECRET) {
      const r = await tg(env, "setWebhook", { url: `${u.origin}/webhook`, secret_token: env.WEBHOOK_SECRET, drop_pending_updates: true, allowed_updates: ["message"] });
      return Response.json(r);
    }

    if (u.pathname === "/diag" && u.searchParams.get("key") === env.WEBHOOK_SECRET) {
      const h = { authorization: `Bearer ${env.GH_TOKEN}`, accept: "application/vnd.github+json", "user-agent": "tg-downloader-bot" };
      const a = await fetch(`https://api.github.com/repos/${env.GH_REPO}`, { headers: h });
      const b = await fetch(`https://api.github.com/repos/${env.GH_REPO}/actions/workflows/${env.GH_WORKFLOW || "download.yml"}`, { headers: h });
      const me = await tg(env, "getMe", {});
      if (u.searchParams.get("dispatch")) {
        const d = await fetch(`https://api.github.com/repos/${env.GH_REPO}/actions/workflows/${env.GH_WORKFLOW || "download.yml"}/dispatches`, { method: "POST", headers: { ...h, "content-type": "application/json" }, body: JSON.stringify({ ref: "main", inputs: { url: "https://www.w3schools.com/html/mov_bbb.mp4", chat_id: "0", msg_id: "0", exp: "0", sig: "x", callback: u.origin } }) });
        return Response.json({ dispatch: d.status, body: await d.text() });
      }
      return Response.json({ repo: a.status, wf: b.status, wfBody: (await b.text()).slice(0, 300), bot: me.ok, botUser: me.result?.username, hasGh: !!env.GH_TOKEN, hasBot: !!env.BOT_TOKEN });
    }

    if (u.pathname === "/webhook" && req.method === "POST") {
      if (req.headers.get("X-Telegram-Bot-Api-Secret-Token") !== env.WEBHOOK_SECRET) return new Response("forbidden", { status: 403 });
      const upd = await req.json();
      const m = upd.message;
      if (!m || !m.text) return new Response("ok");
      const chat = m.chat.id;
      if (m.text.startsWith("/start")) {
        await tg(env, "sendMessage", { chat_id: chat, text: "سلام! 👋\n📥 هر لینکی (یوتیوب، اینستاگرام، تیک‌تاک، توییتر، ساندکلاد، فایل مستقیم و…) بفرست تا دانلودش کنم.\n⏱ هر دانلود حدود یک دقیقه طول می‌کشه.\n📦 فایل‌های بزرگ‌تر از ۵۰ مگابایت چندتکه فرستاده می‌شن (تا ۲ گیگ)." });
        return new Response("ok");
      }
      const link = (m.text.match(URL_RE) || [])[0];
      if (!link) { await tg(env, "sendMessage", { chat_id: chat, text: "یه لینک بفرست 🙂" }); return new Response("ok"); }
      const st = await tg(env, "sendMessage", { chat_id: chat, text: "⏳ در صف دانلود…", reply_to_message_id: m.message_id });
      const msgId = st.result?.message_id || 0;
      const exp = Math.floor(Date.now() / 1000) + 3600;
      const sig = await hmac(env.SIGN_KEY, `${chat}|${msgId}|${exp}`);
      const r = await fetch(`https://api.github.com/repos/${env.GH_REPO}/actions/workflows/${env.GH_WORKFLOW || "download.yml"}/dispatches`, {
        method: "POST",
        headers: { authorization: `Bearer ${env.GH_TOKEN}`, accept: "application/vnd.github+json", "user-agent": "tg-downloader-bot", "content-type": "application/json" },
        body: JSON.stringify({ ref: "main", inputs: { url: link, chat_id: String(chat), msg_id: String(msgId), exp: String(exp), sig, callback: u.origin } }),
      });
      if (r.status >= 300) await tg(env, "editMessageText", { chat_id: chat, message_id: msgId, text: "❌ سرویس دانلود در دسترس نیست. کمی بعد دوباره امتحان کن." });
      return new Response("ok");
    }

    // Called by GitHub Actions: private YouTube cookies (kept as a Worker secret, never in the public repo or logs)
    if (u.pathname === "/cookies" && req.method === "POST") {
      if (!(await verify(env, u.searchParams))) return new Response("forbidden", { status: 403 });
      return new Response(env.YT_COOKIES || "");
    }

    // Called by GitHub Actions: status text update
    if (u.pathname === "/status" && req.method === "POST") {
      if (!(await verify(env, u.searchParams))) return new Response("forbidden", { status: 403 });
      const text = (await req.text()).slice(0, 500);
      await tg(env, "editMessageText", { chat_id: u.searchParams.get("chat_id"), message_id: Number(u.searchParams.get("msg_id")), text });
      return new Response("ok");
    }

    // Called by GitHub Actions: stream the multipart file body straight to Telegram
    if (u.pathname === "/upload" && req.method === "POST") {
      if (!(await verify(env, u.searchParams))) return new Response("forbidden", { status: 403 });
      const method = ["sendVideo", "sendAudio", "sendDocument", "sendPhoto"].includes(u.searchParams.get("method")) ? u.searchParams.get("method") : "sendDocument";
      const chat = u.searchParams.get("chat_id");
      const t = new URL(TG(env, method));
      t.searchParams.set("chat_id", chat);
      if (u.searchParams.get("caption")) t.searchParams.set("caption", u.searchParams.get("caption"));
      if (method === "sendVideo") t.searchParams.set("supports_streaming", "true");
      const r = await fetch(t, { method: "POST", headers: { "content-type": req.headers.get("content-type") }, body: req.body });
      const j = await r.json();
      if (j.ok && u.searchParams.get("last") === "1") await tg(env, "deleteMessage", { chat_id: chat, message_id: Number(u.searchParams.get("msg_id")) });
      return Response.json(j, { status: j.ok ? 200 : 502 });
    }

    return new Response("tg-downloader-bot worker is running");
  },
};
