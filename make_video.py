"""Rama Tech Ultimate: blog post -> 30-60 second Hindi Reel (9:16) -> YouTube Shorts, Instagram, Facebook.

Runs on GitHub Actions. For every newly published blog post it:
  1. writes a short Hindi reel script (Gemini if GEMINI_API_KEY is set, otherwise Google Translate),
  2. picks a picture for every point (Pexels if PEXELS_API_KEY is set, otherwise the blog's own images),
  3. renders: presenter intro -> hook slide -> one fast "key points" slide -> presenter outro,
     with Hindi voice, Hindi captions and animated point cards,
  4. uploads it to YouTube Shorts, Instagram Reels and the Facebook Page (each only if its secrets exist).
"""
import asyncio, base64, datetime, html, io, json, os, random, re, subprocess, tempfile, time
from pathlib import Path

import requests
import socket
import urllib3.util.connection as _uc

_uc.allowed_gai_family = lambda: socket.AF_INET  # some runners have no IPv6 route: always use IPv4
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

SITE = os.environ.get("SITE_URL", "https://ramatechultimate.com").rstrip("/")
VOICE = os.environ.get("TTS_VOICE", "hi-IN-MadhurNeural")
RATE = os.environ.get("TTS_RATE", "+22%")
LANG = os.environ.get("VIDEO_LANG", "hi")
MAX_SECONDS = float(os.environ.get("MAX_SECONDS", "58"))   # whole reel incl. intro/outro
MAX_PER_RUN = int(os.environ.get("MAX_PER_RUN", "1"))
PRIVACY = os.environ.get("YT_PRIVACY", "public")
DRY_RUN = os.environ.get("DRY_RUN", "0") == "1"
START_AFTER = os.environ.get("START_AFTER", "")
GEMINI_KEY = os.environ.get("GEMINI_API_KEY", "")
GEMINI_MODELS = [m for m in [os.environ.get("GEMINI_MODEL", ""), "gemini-flash-latest", "gemini-3.6-flash", "gemini-2.5-flash"] if m]
PEXELS_KEY = os.environ.get("PEXELS_API_KEY", "")
PIXABAY_KEY = os.environ.get("PIXABAY_API_KEY", "")
IG_USER = os.environ.get("IG_USER_ID", "")
IG_TOKEN = os.environ.get("IG_ACCESS_TOKEN", "")
FB_PAGE = os.environ.get("FB_PAGE_ID", "")
FB_TOKEN = os.environ.get("FB_PAGE_TOKEN", "") or IG_TOKEN
META_VER = os.environ.get("META_API_VERSION", "v25.0")
STATE = Path("state.json")
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36",
      "Accept": "application/json, text/plain, */*", "Accept-Language": "en-IN,en;q=0.9"}
W, H = 1080, 1920

NAVY, BLUE, ORANGE, WHITE, LIGHT = (11, 31, 68), (19, 84, 196), (255, 140, 26), (255, 255, 255), (226, 234, 248)
FONT_DIRS = ["/usr/share/fonts/truetype/noto", "/usr/share/fonts/truetype/dejavu"]
DEV = re.compile(r"[\u0900-\u097F]")


def font(size, bold=False, text=""):
    if DEV.search(text or ""):
        names = ["NotoSansDevanagari-Bold.ttf" if bold else "NotoSansDevanagari-Regular.ttf"]
    else:
        names = ["NotoSans-Bold.ttf" if bold else "NotoSans-Regular.ttf", "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"]
    for n in names:
        for d in FONT_DIRS:
            p = Path(d) / n
            if p.exists():
                return ImageFont.truetype(str(p), size)
    return ImageFont.load_default()


def run(cmd):
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError("ffmpeg failed: " + r.stderr[-1500:])
    return r


def duration(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                         capture_output=True, text=True).stdout
    return float(out.strip())


# ------------------------------------------------------------------ script
def clean(t):
    t = re.sub(r"<[^>]+>", " ", t or "")
    return re.sub(r"\s+", " ", html.unescape(t)).strip()


class _Resp:
    """Tiny stand-in for a requests.Response when the page came through the reader proxy."""
    def __init__(self, text):
        self.text, self.status_code, self.headers = text, 200, {}
        self.content = text.encode()

    def json(self):
        return json.loads(self.text, strict=False)  # the reader turns \n escapes into real newlines

    def raise_for_status(self):
        pass


def _via_reader(full_url):
    """Hostinger sometimes blocks GitHub's servers outright; r.jina.ai fetches the page for us and returns it raw."""
    r = requests.get("https://r.jina.ai/" + full_url, headers={"X-Return-Format": "text", "User-Agent": UA["User-Agent"]},
                     timeout=(15, 90))
    t = r.text.strip()
    if r.status_code == 200 and t[:1] in "[{":
        return _Resp(t)
    if '"rest_post_invalid_page_number"' in t or '"code":"rest_' in t:
        x = _Resp(t)
        x.status_code = 400
        return x
    raise requests.RequestException(f"reader said {r.status_code}: {t[:80]}")


BRIDGE = os.environ.get("SITE_BRIDGE_URL", "").strip()


def _via_bridge(full_url):
    """Our own Google Apps Script fetches the page from Google's servers (the host blocks GitHub's)."""
    r = requests.get(BRIDGE, params={"u": full_url}, timeout=(15, 120))
    d = r.json()
    x = _Resp(d.get("body") or "")
    x.status_code = int(d.get("status") or 0)
    if d.get("pages"):
        x.headers = {"X-WP-TotalPages": str(d["pages"])}
    if x.status_code >= 500 or x.status_code in (0, 403, 429):
        raise requests.RequestException(f"bridge got {x.status_code}")
    return x


def site_get(url, **kw):
    """GET from the website; if the site refuses GitHub's servers, go through a reader proxy instead."""
    alt = url.replace(f"{SITE}/wp-json/", f"{SITE}/?rest_route=/") if "/wp-json/" in url else url
    for k in range(2 if BRIDGE else 3):
        u = url if k % 2 == 0 else alt
        try:
            r = requests.get(u, headers=UA, timeout=(10, 40), **kw)
            if r.status_code < 500 and r.status_code not in (403, 429):
                return r
            print("site said", r.status_code, "- retrying")
        except requests.RequestException as e:
            print("site not reachable:", str(e)[:120], "- retrying")
        time.sleep(10 * (k + 1))
    full = requests.Request("GET", url, params=kw.get("params")).prepare().url
    if BRIDGE:
        for k in range(3):
            try:
                r = _via_bridge(full)
                print("site fetched through Google bridge")
                return r
            except Exception as e:
                print("bridge failed:", str(e)[:120])
                time.sleep(10 * (k + 1))
    for k in range(4):
        try:
            r = _via_reader(full)
            print("site fetched through reader proxy")
            return r
        except Exception as e:
            print("reader proxy failed:", str(e)[:120])
            time.sleep(15 * (k + 1))
    return requests.get(url, headers=UA, timeout=(10, 40), **kw)


def fetch_posts():
    """All published posts (id + date only), every page."""
    out, page = [], 1
    while True:
        r = site_get(f"{SITE}/wp-json/wp/v2/posts", params={"per_page": 100, "page": page, "_fields": "id,date"})
        if r.status_code == 400:
            break
        r.raise_for_status()
        got = r.json()
        out += got
        total = r.headers.get("X-WP-TotalPages")
        if (total and page >= int(total)) or (not total and len(got) < 100):
            break
        page += 1
    return out


def fetch_post(pid):
    r = site_get(f"{SITE}/wp-json/wp/v2/posts/{pid}", params={"_embed": "wp:featuredmedia,wp:term"})
    r.raise_for_status()
    return r.json()


_MODELS = []


def _gemini_models():
    """Text models to try, best first (the same list for every Gemini text call)."""
    if _MODELS:
        return list(_MODELS)
    models = list(GEMINI_MODELS)
    try:
        lm = requests.get("https://generativelanguage.googleapis.com/v1beta/models", params={"key": GEMINI_KEY, "pageSize": 200}, timeout=30)
        if lm.status_code != 200:
            print("Gemini model list error:", lm.status_code, lm.text[:200])
        found = [m["name"].split("/")[-1] for m in lm.json().get("models", [])
                 if "generateContent" in m.get("supportedGenerationMethods", []) and "flash" in m["name"]
                 and not re.search(r"image|tts|audio|live|embed|thinking|exp", m["name"])]
        found.sort(key=lambda n: ("lite" in n, "preview" in n, [-int(x) for x in re.findall(r"\d+", n)[:2]]))
        models = [m for m in models if m in found or m == os.environ.get("GEMINI_MODEL")] + [m for m in found if m not in models]
    except Exception as e:
        print("Gemini model list failed:", e)
    _MODELS[:] = models
    return list(models)


def gemini_plan(p, title, excerpt):
    text = clean(p["content"]["rendered"])[:7000]
    tip = bool(p.get("is_tip"))
    who = ("any Indian smartphone user (students, job seekers, shop owners, parents)" if tip else
           "small business owners AND ordinary Indians who use phones and the internet")
    prompt = f"""You write 20-35 second Instagram Reel / YouTube Shorts scripts for "Rama Tech Ultimate", a web design and
digital marketing agency in New Delhi. Turn this post into one fast, punchy reel script that does well in the Shorts FEED
(people scrolling for fun, not searching). Viewer: {who}. Use the most surprising, everyday-life angle of the topic.

Rules:
- Narration: energetic, conversational Hindi in Devanagari, like a young Indian expert talking fast to camera.
  Keep common English tech words in English (Latin script): website, SEO, Google Ads, Instagram, leads, etc.
- hook: the first 2 seconds decide everything. ONE Hindi sentence of max 10 words that the viewer
  cannot scroll past: a costly mistake they are probably making, a myth, a surprising number from the post, or a
  direct "you" question. Never start with greetings, "aaj hum", "is video mein" or the topic's name.
  Good: "आपकी website ग्राहक भगा रही है, और आपको पता भी नहीं!"  Bad: "आज हम SEO के बारे में जानेंगे।"
- points: 3 or 4 of the most useful, specific takeaways (numbers, examples, do-this-not-that). Each has text
  (English, max 4 words, shown on screen), say (ONE Hindi sentence, max 12 words, no filler) and photo
  (3-5 English words for a stock photo: a LITERAL, concrete scene with people, devices or a shop/office that shows
  this point, e.g. "shop owner using smartphone", "woman typing laptop website"; never abstract ideas, symbols, signs or icons).
- cta: 1 short Hindi line that asks viewers to comment one word or answer a quick question (e.g. "आपकी website
  कितनी पुरानी है? Comment करो!") and to follow for more.
- Total spoken words 45-70. Fast, no repetition. No phone numbers, no prices that are not in the post.
- thumb: thumbnail text, 2-4 punchy words in English or Hinglish (Latin script only), e.g. "WEBSITE = ZERO LEADS?",
  "SEO KA SECRET", "STOP THIS MISTAKE". It must make people curious to tap.
- playlist: exactly one of: "Website Tips", "SEO Tips", "Social Media Marketing", "Google & Meta Ads",
  "Tech Tips & AI Tools", "Digital Marketing Tips" (pick the closest; use the last one if none fits).
- Also: label (English, max 4 words, e.g. "5 Quick Tips"), caption (Hinglish, 2-3 short lines for Instagram/Facebook),
  hashtags (8-12, each starting with #, most relevant first).
- YouTube SEO:
  * yt_title: max 70 characters, Hinglish in Latin script, written for the Shorts feed: a curiosity hook that makes
    people stop scrolling (a mistake, a secret, a surprising result, a "you" question), then " | " and the main search
    phrase. Good: "Ye Galti Aapki Website Ko Zero Bana Rahi Hai | Website Design Tips",
    "Google Aapke Baare Mein Ye Sab Jaanta Hai | Google Privacy". Bad: "SEO Packages in India | सही पैकेज चुनें".
    Max one emoji, no ALL CAPS sentences, and it must be true to the video (no fake clickbait).
  * yt_intro: 2 sentences in Hinglish that contain the main search phrase in the first 10 words (shown in search results).
  * yt_description: 150-220 words in Hinglish (Hindi in Devanagari + English keywords), explaining the topic in more depth
    than the reel, naturally using the main phrase and 3-4 related phrases. Plain text, short paragraphs separated by \n\n.
  * yt_keywords: 12-15 search phrases people would type (mix of English, Hinglish and Hindi), most important first.
Return only JSON with keys: hook, hook_photo, thumb, playlist, label, points [{{text, say, photo}}], cta, caption, hashtags,
yt_title, yt_intro, yt_description, yt_keywords.

Title: {title}
Summary: {excerpt}
Post: {text}"""
    body = {"contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"responseMimeType": "application/json", "temperature": 0.8}}
    last = []
    models = _gemini_models()
    for rnd in range(3):  # models are often busy (503): retry a few times
        if rnd:
            time.sleep(25 * rnd)
        for model in models[:8]:
            try:
                r = requests.post(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                                  params={"key": GEMINI_KEY}, json=body, timeout=120)
                if r.status_code != 200:
                    last.append(f"{model}: {r.status_code} {r.text[:120]}")
                    continue
                raw = r.json()["candidates"][0]["content"]["parts"][0]["text"]
                plan = json.loads(raw[raw.find("{"):raw.rfind("}") + 1])
                plan["points"] = [{"text": str(x.get("text", ""))[:60], "say": str(x.get("say", "")), "photo": str(x.get("photo", ""))}
                                  for x in plan.get("points", []) if x.get("text")][:5]
                if plan["points"] and plan.get("hook"):
                    print("script by", model)
                    return plan
            except Exception as e:
                last.append(f"{model}: {e}")
    print("Gemini unavailable, using translation:", " | ".join(last)[:900])
    return None


def _tr_one(t):
    errs = []
    try:
        r = requests.get("https://translate.googleapis.com/translate_a/single",
                         params={"client": "gtx", "sl": "en", "tl": LANG, "dt": "t", "q": t}, headers=UA, timeout=30)
        r.raise_for_status()
        out = "".join(seg[0] for seg in r.json()[0] if seg and seg[0])
        if out and DEV.search(out):
            return out
        errs.append("gtx: no hindi")
    except Exception as e:
        errs.append(f"gtx: {e}")
    try:
        from deep_translator import GoogleTranslator
        out = GoogleTranslator(source="en", target=LANG).translate(t)
        if out and DEV.search(out):
            return out
        errs.append("deep: no hindi")
    except Exception as e:
        errs.append(f"deep: {e}")
    try:
        r = requests.get("https://api.mymemory.translated.net/get", params={"q": t[:480], "langpair": f"en|{LANG}"}, timeout=30)
        out = r.json()["responseData"]["translatedText"]
        if out and DEV.search(out):
            return out
        errs.append("mymemory: no hindi")
    except Exception as e:
        errs.append(f"mymemory: {e}")
    print("translate failed:", "; ".join(errs)[:300])
    return t


def translate(texts):
    if LANG == "en":
        return texts
    return [_tr_one(t) if t else t for t in texts]


def fallback_plan(p, title, excerpt):
    body = p["content"]["rendered"]
    parts = re.split(r"<h2[^>]*>(.*?)</h2>", body, flags=re.S)
    pts = []
    for i in range(1, len(parts) - 1, 2):
        head = clean(parts[i])
        if re.search(r"faq|frequently|conclusion|price|cost", head, re.I):
            continue
        sec = parts[i + 1]
        first = [clean(x) for x in re.findall(r"<li[^>]*>(.*?)</li>", sec, re.S)][:1]
        if not first:
            paras = [clean(x) for x in re.findall(r"<p[^>]*>(.*?)</p>", sec, re.S)]
            first = [re.split(r"(?<=[.!?])\s", paras[0])[0]] if paras else []
        say_en = head + (": " + first[0].split(":")[0] if first else "")
        pts.append({"text": " ".join(head.split()[:5]), "say_en": " ".join(say_en.split()[:18]), "photo": head})
        if len(pts) >= 5:
            break
    tr = translate([excerpt] + [x["say_en"] for x in pts])
    for x, s in zip(pts, tr[1:]):
        x["say"] = s
    return {"hook": tr[0], "hook_photo": title, "label": f"{len(pts)} Key Points", "points": pts,
            "cta": "पूरी गाइड का link description और bio में है। ऐसी और tips के लिए follow कीजिए।",
            "yt_title": title, "caption": title, "hashtags": []}


def _gemini_json(prompt, temp=0.8):
    """Small JSON answer from Gemini, with a hard time limit so a slow model can never hold up the run."""
    body = {"contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"responseMimeType": "application/json", "temperature": temp, "maxOutputTokens": 8192}}
    end = time.time() + 300
    for rnd in range(2):
        if rnd:
            time.sleep(15)
        for model in _gemini_models()[:4]:
            left = end - time.time()
            if left < 20:
                print("tip gemini: out of time")
                return None
            try:
                r = requests.post(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                                  params={"key": GEMINI_KEY}, json=body, timeout=(10, min(75, left)))
                if r.status_code != 200:
                    print("tip gemini:", model, r.status_code, r.text[:120])
                    continue
                cand = r.json()["candidates"][0]
                raw = "".join(x.get("text", "") for x in cand.get("content", {}).get("parts", []))
                if "{" not in raw:
                    print("tip gemini:", model, "no JSON, finish:", cand.get("finishReason"))
                    continue
                return json.loads(raw[raw.find("{"):raw.rfind("}") + 1])
            except Exception as e:
                print("tip gemini:", str(e)[:150])
    return None


def tip_post(state):
    """A 'virtual post' for a broad tech-tip Short (AI tools, phone tricks, Google, Instagram) - these get far more
    views in the Shorts feed than service topics. Returns None if Gemini is unavailable."""
    if not GEMINI_KEY:
        return None
    past = [t.get("title", "") for t in state.get("tips", [])][-60:]
    prompt = f"""Pick ONE fresh topic for a viral Hindi YouTube Short by "Rama Tech Ultimate" (a Delhi web design and digital
marketing agency) and write the facts for it. The topic must interest almost any Indian smartphone user, like these that
already went well on the channel: "Instagram par video viral kaise kare", "5 websites everyone should know",
"Google aapke baare mein kya jaanta hai", "Incognito mode actually kya karta hai", "AI ke saath kya share na kare",
"phone ki secret settings". Rotate between: free AI tools, hidden Android/iPhone settings, Google/Gmail/Chrome/WhatsApp
tricks, online safety and scams, Instagram/YouTube growth basics, useful free websites, how the internet works.
Accuracy matters more than hype: only long-established, widely known tools and features that really exist and are free;
no prices, no dates, no claims that may be outdated, nothing illegal or risky. Do NOT repeat or closely resemble these
past topics: {json.dumps(past, ensure_ascii=False)}
Return only JSON: {{"title": "English or Hinglish topic title, max 60 characters",
"summary": "one sentence", "body": "220-320 words in English: the concrete facts, steps or tool names the Short will use"}}"""
    d = _gemini_json(prompt)
    if not d or not d.get("title") or not d.get("body"):
        return None
    now = datetime.datetime.now(datetime.timezone.utc)
    paras = "".join(f"<p>{html.escape(x)}</p>" for x in str(d["body"]).split("\n") if x.strip())
    return {"id": "tip-" + now.strftime("%Y%m%d%H%M"), "is_tip": True, "link": SITE, "date": now.isoformat(),
            "title": {"rendered": html.escape(str(d["title"])[:80])},
            "excerpt": {"rendered": html.escape(str(d.get("summary", "")))},
            "content": {"rendered": paras}, "_embedded": {"wp:term": [[{"name": "Tech Tips"}]]}}


def make_plan(p):
    title = clean(p["title"]["rendered"])
    excerpt = clean(p["excerpt"]["rendered"])
    plan = (gemini_plan(p, title, excerpt) if GEMINI_KEY else None) or fallback_plan(p, title, excerpt)
    plan.setdefault("cta", "पूरी गाइड का link bio में है। ऐसी और tips के लिए follow कीजिए।")
    plan["title"], plan["excerpt"] = title, excerpt
    return plan


# ------------------------------------------------------------------ voice + captions
async def _tts(text, out):
    import edge_tts
    words = []
    with open(out, "wb") as f:
        async for ch in edge_tts.Communicate(text, VOICE, rate=RATE, boundary="WordBoundary").stream():
            if ch["type"] == "audio":
                f.write(ch["data"])
            elif ch["type"] == "WordBoundary":
                words.append((ch["offset"] / 1e7, (ch["offset"] + ch["duration"]) / 1e7, ch["text"]))
    return words


def tts(text, out):
    for attempt in range(3):
        try:
            return asyncio.run(_tts(text, out))
        except Exception as e:
            print("tts retry", attempt, e)
            time.sleep(3)
    raise RuntimeError("TTS failed")


def speak_lines(lines, work, tag):
    """TTS every line once. Returns list of (mp3, duration, words)."""
    out = []
    for k, line in enumerate(lines):
        raw = work / f"{tag}_{k}_raw.mp3"
        words = tts(line, str(raw))
        a = work / f"{tag}_{k}.mp3"
        # cut the silence the voice adds before and after each line, so lines and slides follow quickly
        st = max(0.0, words[0][0] - 0.05) if words else 0.0
        en = words[-1][1] + 0.12 if words else duration(raw)
        run(["ffmpeg", "-y", "-i", str(raw), "-ss", f"{st:.3f}", "-to", f"{en:.3f}", "-c:a", "libmp3lame", "-b:a", "64k", str(a)])
        words = [(s - st, e - st, w) for (s, e, w) in words]
        out.append((a, duration(a), words))
    return out


GEMINI_VOICE = os.environ.get("GEMINI_VOICE", "Puck")


def _fake_words(text, dur):
    """Rough word timings for captions when the voice gives none (spread by word length)."""
    ws = text.split()
    if not ws:
        return []
    total = sum(len(w) + 1 for w in ws)
    out, t = [], 0.0
    for w in ws:
        d = dur * (len(w) + 1) / total
        out.append((t, t + d * 0.95, w))
        t += d
    return out


def gemini_speak_all(lines, work, tag):
    """One natural-sounding Gemini TTS call for the whole narration, split back into lines at the pauses.
    Returns list of (mp3, duration, words) like speak_lines, or None if anything goes wrong."""
    if not GEMINI_KEY or os.environ.get("USE_GEMINI_TTS", "1") != "1":
        return None
    try:
        lm = requests.get("https://generativelanguage.googleapis.com/v1beta/models", params={"key": GEMINI_KEY, "pageSize": 200}, timeout=30)
        names = [m["name"].split("/")[-1] for m in lm.json().get("models", [])]
        tts_models = [m for m in names if "tts" in m and "pro" not in m] + [m for m in names if "tts" in m and "pro" in m]
        if not tts_models:
            return None
        prompt = ("Read this Hindi YouTube Shorts narration like a friendly, confident Indian creator: natural, warm, "
                  "lively and fairly fast, never robotic. Pronounce English tech words the Indian way. "
                  "Take a short clear pause after every line.\n\n" + "\n\n".join(lines))
        body = {"contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {"responseModalities": ["AUDIO"],
                                     "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": GEMINI_VOICE}}}}}
        data = None
        for model in tts_models[:3]:
            r = requests.post(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                              params={"key": GEMINI_KEY}, json=body, timeout=180)
            if r.status_code == 200:
                part = r.json()["candidates"][0]["content"]["parts"][0]["inlineData"]
                data = base64.b64decode(part["data"])
                print("voice by", model)
                break
            print("gemini tts", model, r.status_code, r.text[:150])
        if not data:
            return None
        pcm = work / f"{tag}_all.pcm"
        pcm.write_bytes(data)
        wav = work / f"{tag}_all.wav"
        run(["ffmpeg", "-y", "-f", "s16le", "-ar", "24000", "-ac", "1", "-i", str(pcm), str(wav)])
        total = duration(wav)
        r = subprocess.run(["ffmpeg", "-i", str(wav), "-af", "silencedetect=noise=-38dB:d=0.18", "-f", "null", "-"],
                           capture_output=True, text=True)
        ss = [float(x) for x in re.findall(r"silence_start: ([\d.]+)", r.stderr)]
        se = [float(x) for x in re.findall(r"silence_end: ([\d.]+)", r.stderr)]
        sil = [(a, b) for a, b in zip(ss, se) if a > 0.3 and b < total - 0.3]
        if len(sil) < len(lines) - 1:
            print("gemini tts: could not find the pauses, using the normal voice")
            return None
        # the longest pauses are the line breaks
        cuts = sorted(sorted(sil, key=lambda x: x[1] - x[0], reverse=True)[:len(lines) - 1])
        speech_start = se[0] if ss and ss[0] < 0.05 and se else 0.0
        speech_end = ss[-1] if ss and (len(se) < len(ss) or se[-1] >= total - 0.05) else total
        bounds = [speech_start] + [x for c in cuts for x in c] + [speech_end]
        out = []
        for k, line in enumerate(lines):
            st, en = max(0.0, bounds[2 * k] - 0.04), min(total, bounds[2 * k + 1] + 0.12)
            a = work / f"{tag}_{k}.mp3"
            run(["ffmpeg", "-y", "-i", str(wav), "-ss", f"{st:.3f}", "-to", f"{en:.3f}", "-c:a", "libmp3lame", "-b:a", "96k", str(a)])
            d = duration(a)
            out.append((a, d, _fake_words(line, d)))
        return out
    except Exception as e:
        print("gemini tts failed:", e)
        return None


def speak_all(lines, work, tag):
    return gemini_speak_all(lines, work, tag) or speak_lines(lines, work, tag)


def join_audio(parts, work, tag, gap=0.14, lead=0.05):
    """Concatenate spoken lines; return audio path, start time of each line, caption chunks, total length."""
    sil = work / f"gap_{gap}.mp3"
    if not sil.exists():
        run(["ffmpeg", "-y", "-f", "lavfi", "-i", "anullsrc=r=24000:cl=mono", "-t", str(gap), "-c:a", "libmp3lame", "-b:a", "48k", str(sil)])
    ld = work / f"lead_{lead}.mp3"
    if not ld.exists():
        run(["ffmpeg", "-y", "-f", "lavfi", "-i", "anullsrc=r=24000:cl=mono", "-t", str(lead), "-c:a", "libmp3lame", "-b:a", "48k", str(ld)])
    files, starts, caps, t = [ld], [], [], lead
    for (a, d, words) in parts:
        starts.append(t)
        if words:
            chunk, cs = [], None
            for (s, e, w) in words:
                cs = s if cs is None else cs
                chunk.append(w)
                if len(" ".join(chunk)) > 22:
                    caps.append((t + cs, t + e, " ".join(chunk)))
                    chunk, cs = [], None
            if chunk:
                caps.append((t + cs, t + words[-1][1], " ".join(chunk)))
        files += [a, sil]
        t += d + gap
    lst = work / f"{tag}_list.txt"
    lst.write_text("".join(f"file '{f}'\n" for f in files))
    out = work / f"{tag}.m4a"
    run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(lst), "-ar", "44100", "-ac", "2", "-c:a", "aac", "-b:a", "128k", str(out)])
    return out, starts, caps, duration(out)


def ass_time(t):
    t = max(0, t)
    return f"{int(t // 3600)}:{int(t % 3600 // 60):02d}:{t % 60:05.2f}"


def write_ass(caps, path, top):
    fs = 62
    head = (f"[Script Info]\nScriptType: v4.00+\nPlayResX: {W}\nPlayResY: {H}\nWrapStyle: 0\n\n[V4+ Styles]\n"
            "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, "
            "StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
            f"Style: Cap,Noto Sans Devanagari,{fs},&H0000E1FF,&H00FFFFFF,&H00000000,&H96000000,-1,0,0,0,100,100,0,0,1,5,3,8,"
            f"60,60,{int(top)},1\n\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n")
    caps = sorted(caps)
    lines = []
    for i, (s, e, txt) in enumerate(caps):
        end = e + 0.12 if i + 1 == len(caps) else min(e + 0.12, caps[i + 1][0] - 0.01)
        lines.append(f"Dialogue: 0,{ass_time(s)},{ass_time(end)},Cap,,0,0,0,,{{\\fad(60,0)}}{txt}")
    Path(path).write_text(head + "\n".join(lines) + "\n", encoding="utf-8")


# ------------------------------------------------------------------ pictures
def load_img(url):
    tries = [url]
    if url.startswith(SITE):  # images on our own site: if the site blocks GitHub, get them through Jetpack's image CDN
        tries.append("https://i0.wp.com/" + url.split("://", 1)[1])
    for u in tries:
        try:
            r = requests.get(u, headers=UA, timeout=(10, 40))
            return ImageOps.exif_transpose(Image.open(io.BytesIO(r.content))).convert("RGB")
        except Exception:
            continue
    return None


def featured_image(p):
    try:
        return load_img(p["_embedded"]["wp:featuredmedia"][0]["source_url"])
    except Exception:
        return None


def post_images(p):
    urls = re.findall(r'<img[^>]+src="([^"]+)"', p["content"]["rendered"])
    imgs = [load_img(u) for u in urls[:6]]
    return [i for i in imgs if i is not None and i.width >= 400]


_used = set()
BAD_PHOTO = {"sign", "signs", "symbol", "icon", "flag", "radiation", "radioactive", "hazard", "warning", "nuclear", "toxic",
             "skull", "abstract", "texture", "pattern", "wallpaper", "background", "weapon", "gun", "blood", "drug", "cigarette"}


def _photo_ok(text, query):
    words = set(re.findall(r"[a-z]+", (text or "").lower()))
    if words & BAD_PHOTO:
        return False
    q = {w for w in re.findall(r"[a-z]+", query.lower()) if len(w) > 2}
    return not text or not q or bool(words & q)


def pexels_photo(query):
    if not PEXELS_KEY or not query:
        return None
    try:
        r = requests.get("https://api.pexels.com/v1/search", headers={"Authorization": PEXELS_KEY},
                         params={"query": query, "per_page": 10, "orientation": "landscape"}, timeout=30)
        for ph in r.json().get("photos", []):
            if ph["id"] in _used or not _photo_ok(ph.get("alt", ""), query):
                continue
            _used.add(ph["id"])
            return load_img(ph["src"]["large"])
    except Exception as e:
        print("pexels skipped:", e)
    return None


def pixabay_photo(query):
    if not PIXABAY_KEY or not query:
        return None
    try:
        r = requests.get("https://pixabay.com/api/", params={"key": PIXABAY_KEY, "q": query[:90], "image_type": "photo",
                                                            "orientation": "horizontal", "safesearch": "true", "per_page": 10}, timeout=30)
        for h in r.json().get("hits", []):
            if ("pb", h["id"]) in _used or not _photo_ok(h.get("tags", ""), query):
                continue
            _used.add(("pb", h["id"]))
            return load_img(h.get("largeImageURL") or h["webformatURL"])
    except Exception as e:
        print("pixabay skipped:", e)
    return None


def openverse_photo(query):
    """Public-domain / CC0 photos, no key needed."""
    if not query:
        return None
    try:
        r = requests.get("https://api.openverse.org/v1/images/", headers=UA,
                         params={"q": query[:80], "license": "cc0,pdm", "page_size": 10, "aspect_ratio": "wide"}, timeout=30)
        for h in r.json().get("results", []):
            if ("ov", h["id"]) in _used or (h.get("width") or 0) < 800 or not _photo_ok(h.get("title", ""), query):
                continue
            _used.add(("ov", h["id"]))
            im = load_img(h["url"])
            if im is not None:
                return im
    except Exception as e:
        print("openverse skipped:", e)
    return None


def pexels_video(query, work, tag):
    if not PEXELS_KEY or not query:
        return None
    try:
        r = requests.get("https://api.pexels.com/videos/search", headers={"Authorization": PEXELS_KEY},
                         params={"query": query, "orientation": "portrait", "per_page": 8, "size": "medium"}, timeout=30)
        vids = [v for v in r.json().get("videos", []) if v.get("duration", 0) >= 5]
        if not vids:
            return None
        files = [f for f in vids[0]["video_files"] if f.get("height") and f.get("file_type") == "video/mp4"]
        files.sort(key=lambda f: abs(f["height"] - 1920))
        out = work / f"bgv_{tag}.mp4"
        with requests.get(files[0]["link"], stream=True, timeout=120) as dl, open(out, "wb") as fh:
            for c in dl.iter_content(1 << 20):
                fh.write(c)
        return out
    except Exception as e:
        print("pexels video skipped:", e)
        return None


# ------------------------------------------------------------------ layers
PAD = 70
IMG_BOX = (PAD, 290, W - PAD, 290 + int((W - 2 * PAD) * 0.74))     # picture panel
CAP_TOP = IMG_BOX[3] + 26                                          # captions just under the picture
CARDS_TOP = CAP_TOP + 200


def wrap(draw, text, fnt, width):
    words, lines, cur = text.split(), [], ""
    for w in words:
        test = (cur + " " + w).strip()
        if draw.textlength(test, font=fnt) <= width:
            cur = test
        else:
            if cur:
                lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def logo_image():
    if not Path("assets").exists():
        return None
    for f in sorted(Path("assets").iterdir()):
        if "logo" in f.name.lower() and f.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp"):
            try:
                im = Image.open(f).convert("RGBA")
            except Exception:
                continue
            s = max(im.size)
            card = Image.new("RGBA", (int(s * 1.12), int(s * 1.12)), (0, 0, 0, 0))
            ImageDraw.Draw(card).rounded_rectangle([0, 0, card.width - 1, card.height - 1], int(s * 0.18), fill=(255, 255, 255, 255))
            card.alpha_composite(im, ((card.width - im.width) // 2, (card.height - im.height) // 2))
            return card
    return None


def base_layer(heading, tagline):
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    shade = Image.new("L", (W, H), 0)
    sd = ImageDraw.Draw(shade)
    for y in range(H):
        sd.line([(0, y), (W, y)], fill=int(150 + 80 * abs(y / H - 0.45)))
    img.paste(Image.new("RGBA", (W, H), NAVY + (255,)), (0, 0), shade)
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, W, 12], fill=ORANGE + (255,))
    lg = logo_image()
    if lg is not None:
        s = 120
        lg = lg.resize((s, int(s * lg.height / lg.width)))
        img.alpha_composite(lg, (W - s - PAD + 10, 60))
    tf = font(34, True, tagline)
    tw = d.textlength(tagline.upper(), font=tf)
    d.rounded_rectangle([PAD, 70, PAD + tw + 44, 70 + 62], 31, fill=ORANGE + (255,))
    d.text((PAD + 22, 79), tagline.upper(), font=tf, fill=WHITE)
    hf = font(52, True, heading)
    y = 150
    for line in wrap(d, heading, hf, W - 2 * PAD - 140)[:2]:
        d.text((PAD + 3, y + 3), line, font=hf, fill=(0, 0, 0, 140))
        d.text((PAD, y), line, font=hf, fill=WHITE)
        y += 66
    fb = 70
    d.rectangle([0, H - fb, W, H], fill=BLUE + (255,))
    ff = font(30, True)
    d.text((PAD, H - fb + 18), "RAMA TECH ULTIMATE  •  ramatechultimate.com", font=ff, fill=WHITE)
    return img


def picture_layer(pic):
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    x0, y0, x1, y1 = IMG_BOX
    bw, bh = x1 - x0, y1 - y0
    r_box, r_pic = bw / bh, pic.width / pic.height
    if abs(r_pic - r_box) / r_box < 0.12:
        pic = ImageOps.fit(pic, (bw, bh), Image.LANCZOS)
    else:  # show the whole picture (no cropping) on a blurred copy of itself
        bg = ImageOps.fit(pic, (bw // 4, bh // 4)).filter(ImageFilter.GaussianBlur(8)).resize((bw, bh))
        bg = Image.blend(bg, Image.new("RGB", (bw, bh), NAVY), 0.35)
        fitted = ImageOps.contain(pic, (bw, bh), Image.LANCZOS)
        bg.paste(fitted, ((bw - fitted.width) // 2, (bh - fitted.height) // 2))
        pic = bg
    m = Image.new("L", (bw, bh), 0)
    ImageDraw.Draw(m).rounded_rectangle([0, 0, bw - 1, bh - 1], 34, fill=255)
    sh = Image.new("RGBA", (bw + 80, bh + 80), (0, 0, 0, 0))
    ImageDraw.Draw(sh).rounded_rectangle([40, 52, bw + 40, bh + 52], 34, fill=(0, 0, 0, 150))
    img.alpha_composite(sh.filter(ImageFilter.GaussianBlur(20)), (x0 - 40, y0 - 40))
    img.paste(pic.convert("RGBA"), (x0, y0), m)
    ImageDraw.Draw(img).rounded_rectangle([x0, y0, x1 - 1, y1 - 1], 34, outline=ORANGE + (255,), width=5)
    return img


def card_layer(i, text, y, active=True):
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    bf = font(50, True, text)
    lines = wrap(d, text, bf, W - 2 * PAD - 130)[:2]
    h = int(bf.size * 1.28 * len(lines) + 40)
    d.rounded_rectangle([PAD, y, W - PAD, y + h], 24, fill=(255, 255, 255, 46), outline=(255, 255, 255, 90), width=2)
    r = 30
    cx, cy = PAD + 52, y + h // 2
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=ORANGE + (255,))
    nf = font(36, True)
    nw = d.textlength(str(i + 1), font=nf)
    d.text((cx - nw / 2, cy - 25), str(i + 1), font=nf, fill=WHITE)
    ty = y + 14
    for ln in lines:
        d.text((PAD + 110, ty), ln, font=bf, fill=WHITE)
        ty += int(bf.size * 1.28)
    return img, h


PALETTES = [("0x0b1f44", "0x1354c4", "0x2a0b44"), ("0x0b1f44", "0x0f766e", "0x1354c4"), ("0x1e1b4b", "0x1354c4", "0x7c2d12")]


def render_scene(idx, heading, tagline, pics, pic_times, cards, card_times, audio, work, bg_query, max_len=None):
    a_path, _, caps, adur = audio
    D = adur + 0.12
    if max_len:
        D = min(D, max_len)
    tag = f"s{idx}"
    inputs, filt = [], []
    bgv = pexels_video(bg_query, work, tag)
    if bgv:
        inputs += ["-stream_loop", "-1", "-i", str(bgv)]
        filt.append(f"[0:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1,fps=30,boxblur=6:1[bg]")
    else:
        c0, c1, c2 = PALETTES[idx % len(PALETTES)]
        inputs += ["-f", "lavfi", "-i", f"gradients=s={W}x{H}:c0={c0}:c1={c1}:c2={c2}:nb_colors=3:speed=0.03:rate=30:seed={idx + 5}"]
        filt.append("[0:v]setsar=1[bg]")
    n = 1

    def add_png(im, name):
        nonlocal n
        p = work / f"{tag}_{name}.png"
        im.save(p)
        inputs.extend(["-loop", "1", "-framerate", "30", "-t", f"{D:.2f}", "-i", str(p)])
        n += 1
        return n - 1

    b = add_png(base_layer(heading if cards else "", tagline), "base")
    fade = ",fade=in:st=0:d=0.15:alpha=1" if idx else ""  # the first scene shows at once: no blank first frame
    filt.append(f"[{b}:v]format=rgba{fade}[l0];[bg][l0]overlay=0:0[v0]")
    prev = "v0"
    # pictures: each fades in over the previous one, with a small pop-in
    for k, (pic, T) in enumerate(zip(pics, pic_times)):
        j = add_png(picture_layer(pic), f"pic{k}")
        filt.append(f"[{j}:v]format=rgba,fade=in:st={T:.2f}:d=0.3:alpha=1[pi{k}];"
                    f"[{prev}][pi{k}]overlay=x=0:y='if(lt(t,{T:.2f}),0,max(0,40-(t-{T:.2f})*200))'[pv{k}]")
        prev = f"pv{k}"
    if not cards:  # hook slide: big title under the captions
        im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        tf = font(76, True, heading)
        ty = CARDS_TOP
        for line in wrap(d, heading, tf, W - 2 * PAD)[:4]:
            d.text((PAD + 4, ty + 4), line, font=tf, fill=(0, 0, 0, 150))
            d.text((PAD, ty), line, font=tf, fill=WHITE)
            ty += 96
        d.rectangle([PAD, ty + 14, PAD + 160, ty + 26], fill=ORANGE + (255,))
        j = add_png(im, "title")
        filt.append(f"[{j}:v]format=rgba,fade=in:st=0.15:d=0.35:alpha=1[tt];[{prev}][tt]overlay=x=0:y='max(0,60-t*300)'[tv]")
        prev = "tv"
    y = CARDS_TOP
    for k, (txt, T) in enumerate(zip(cards, card_times)):
        im, h = card_layer(k, txt, y)
        j = add_png(im, f"card{k}")
        filt.append(f"[{j}:v]format=rgba,fade=in:st={T:.2f}:d=0.25:alpha=1[c{k}];"
                    f"[{prev}][c{k}]overlay=x='if(lt(t,{T:.2f}),0,min(0,-80+(t-{T:.2f})*500))':y=0[cv{k}]")
        prev = f"cv{k}"
        y += h + 20
    ass = work / f"{tag}.ass"
    write_ass(caps, ass, CAP_TOP)
    inputs += ["-i", str(a_path)]
    filt.append(f"[{prev}]ass='{ass}':fontsdir=/usr/share/fonts/truetype/noto,format=yuv420p[v];[{n}:a]apad[a]")
    out = work / f"{tag}.mp4"
    run(["ffmpeg", "-y", *inputs, "-filter_complex", ";".join(filt), "-map", "[v]", "-map", "[a]", "-t", f"{D:.2f}",
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-r", "30", "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2", str(out)])
    return out


# ------------------------------------------------------------------ presenter clips
def _clip(folder):
    found = sorted(Path("assets", folder).glob("*.mp4"))
    return found[0] if found else None


# the intro is off by default: Shorts must open on the hook, or people swipe away in the first second
INTRO = _clip("intro") if os.environ.get("USE_INTRO", "0") == "1" else None
OUTRO = _clip("outro") if os.environ.get("USE_OUTRO", "1") == "1" else None


def speech_bounds(src):
    """Start and end of speech in a clip (skips silent lead-in and tail)."""
    r = subprocess.run(["ffmpeg", "-i", str(src), "-af", "silencedetect=noise=-35dB:d=0.2", "-f", "null", "-"],
                       capture_output=True, text=True)
    total = duration(src)
    ss = [float(x) for x in re.findall(r"silence_start: ([\d.]+)", r.stderr)]
    se = [float(x) for x in re.findall(r"silence_end: ([\d.]+)", r.stderr)]
    start = se[0] if ss and ss[0] < 0.05 and se else 0.0
    end = ss[-1] if ss and (len(se) < len(ss) or se[-1] >= total - 0.05) else total
    start, end = max(0.0, start - 0.15), min(total, end + 0.25)
    return (start, end) if end - start > 1 else (0.0, total)


def presenter(src, work, name):
    out = work / f"{name}.mp4"
    st, en = speech_bounds(src)
    run(["ffmpeg", "-y", "-ss", f"{st:.2f}", "-to", f"{en:.2f}", "-i", str(src), "-filter_complex",
         f"[0:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},fps=30,setsar=1,format=yuv420p[v];"
         "[0:a]loudnorm=I=-16:TP=-1.5,aresample=44100[a]", "-map", "[v]", "-map", "[a]",
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2", "-r", "30", str(out)])
    return out


def build_reel(p, plan, work):
    cover = featured_image(p)
    terms = [t["name"] for grp in p.get("_embedded", {}).get("wp:term", []) for t in grp]
    category = html.unescape(terms[0]) if terms else "Digital Marketing"
    extra = post_images(p)
    intro = presenter(INTRO, work, "intro") if INTRO else None
    outro = presenter(OUTRO, work, "outro") if OUTRO else None
    fixed = (duration(intro) if intro else 0) + (duration(outro) if outro else 0)

    pts = plan["points"]
    lines = [x["say"] for x in pts] + [plan["cta"]]
    spoken = speak_all([plan["hook"]] + lines, work, "nar")
    hook_part, parts = spoken[:1], spoken[1:]
    # keep the reel inside MAX_SECONDS: drop points from the end while too long
    budget = MAX_SECONDS - fixed - hook_part[0][1] - 0.4
    while len(pts) > 2 and sum(d + 0.14 for _, d, _ in parts) > budget:
        pts = pts[:-1]
        parts = parts[:len(pts)] + [parts[-1]]
    hook_audio = join_audio(hook_part, work, "hookA")
    pts_audio = join_audio(parts, work, "ptsA")

    # pictures: hook = featured image; points = Pexels photo per point, else blog images, else featured image
    pics = []
    for k, x in enumerate(pts):
        q = x.get("photo") or x["text"]
        pic = pexels_photo(q) or pixabay_photo(q)
        if pic is None and k < len(extra):
            pic = extra[k]
        if pic is None:
            pic = openverse_photo(q)
        pics.append(pic or cover)
    hook_pic = cover or pexels_photo(plan.get("hook_photo") or plan["title"])
    clips = [intro] if intro else []
    clips.append(render_scene(0, plan["title"], category, [hook_pic] if hook_pic else [], [0.0], [], [], hook_audio, work,
                              plan.get("hook_photo")))
    starts = pts_audio[1]
    pic_list = [pc for pc in pics if pc is not None]
    pic_t = [0.0] + starts[1:len(pic_list)] if pic_list else []
    clips.append(render_scene(1, plan.get("label") or "Key Points", category, pic_list, pic_t[:len(pic_list)],
                              [x["text"] for x in pts], starts[:len(pts)], pts_audio, work, pts[0].get("photo") if pts else None))
    if outro:
        clips.append(outro)
    lst = work / "list.txt"
    lst.write_text("".join(f"file '{c}'\n" for c in clips))
    joined = work / "joined.mp4"
    run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", str(joined)])
    out = work / "reel.mp4"
    music = sorted(Path("assets/music").glob("*.mp3")) if Path("assets/music").exists() else []
    if music:
        run(["ffmpeg", "-y", "-i", str(joined), "-stream_loop", "-1", "-i", str(random.choice(music)), "-filter_complex",
             "[1:a]volume=0.08[m];[0:a][m]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[a]",
             "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", str(out)])
    else:
        run(["ffmpeg", "-y", "-i", str(joined), "-c", "copy", "-movflags", "+faststart", str(out)])
    return out, hook_pic


# ------------------------------------------------------------------ thumbnail
def presenter_face():
    """A square crop of the presenter's face from the intro clip (used on thumbnails)."""
    src = _clip("intro")
    if src is None:
        return None
    out = Path(tempfile.gettempdir()) / "rtu_face.jpg"
    if not out.exists():
        try:
            run(["ffmpeg", "-y", "-ss", "2.5", "-i", str(src), "-frames:v", "1", str(out)])
        except Exception:
            return None
    try:
        im = Image.open(out).convert("RGB")
    except Exception:
        return None
    w, h = im.size
    side = int(w * 0.62)
    cx, cy = w // 2, int(h * 0.25)
    return im.crop((cx - side // 2, max(0, cy - side // 2), cx + side // 2, max(0, cy - side // 2) + side))


def make_thumb(plan, pic, work):
    """1080x1920 eye-catching cover: bright gradient, framed blog photo, huge text on a yellow bar, presenter face."""
    img = Image.new("RGB", (W, H))
    top, bot = (20, 48, 140), (110, 18, 120)
    g = ImageDraw.Draw(img)
    for y in range(H):
        t = y / H
        g.line([(0, y), (W, y)], fill=tuple(int(top[i] + (bot[i] - top[i]) * t) for i in range(3)))
    ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    od = ImageDraw.Draw(ov)
    for k in range(-H, W, 90):  # light diagonal stripes
        od.line([(k, 0), (k + H, H)], fill=(255, 255, 255, 14), width=34)
    od.ellipse([W - 520, -260, W + 260, 520], fill=(255, 140, 26, 60))
    od.ellipse([-300, H - 700, 420, H + 20], fill=(0, 200, 255, 45))
    img = Image.alpha_composite(img.convert("RGBA"), ov)
    d = ImageDraw.Draw(img)

    # photo panel, slightly tilted, with white frame and shadow
    if pic is not None:
        pw, ph = W - 140, 760
        ph_img = ImageOps.fit(pic.convert("RGB"), (pw, ph), Image.LANCZOS)
        fr = Image.new("RGBA", (pw + 28, ph + 28), (255, 255, 255, 255))
        m = Image.new("L", ph_img.size, 0)
        ImageDraw.Draw(m).rounded_rectangle([0, 0, pw - 1, ph - 1], 28, fill=255)
        fr.paste(ph_img, (14, 14), m)
        fm = Image.new("L", fr.size, 0)
        ImageDraw.Draw(fm).rounded_rectangle([0, 0, fr.width - 1, fr.height - 1], 38, fill=255)
        fr.putalpha(fm)
        fr = fr.rotate(-3, resample=Image.BICUBIC, expand=True)
        sh = Image.new("RGBA", (fr.width + 80, fr.height + 80), (0, 0, 0, 0))
        sh.paste((0, 0, 0, 170), (40, 56), fr.split()[3])
        sh = sh.filter(ImageFilter.GaussianBlur(22))
        x0, y0 = (W - fr.width) // 2, 120
        img.alpha_composite(sh, (x0 - 40, y0 - 40))
        img.alpha_composite(fr, (x0, y0))
    d = ImageDraw.Draw(img)

    # red tag
    tag = str(plan.get("label") or "MUST WATCH").upper()
    tf = font(46, True, tag)
    tw = d.textlength(tag, font=tf)
    d.rounded_rectangle([60, 870, 60 + tw + 60, 870 + 84], 20, fill=(226, 32, 40))
    d.text((90, 880), tag, font=tf, fill=WHITE)

    # headline: white lines + last line on a yellow bar
    text = str(plan.get("thumb") or plan.get("title")).strip().upper()
    size = 150
    while size > 72:
        f = font(size, True, text)
        lines = wrap(d, text, f, W - 2 * PAD)
        if len(lines) <= 3 and len(lines) * (int(size * 1.18) + 14) <= 600:
            break
        size -= 8
    lh = int(size * 1.18)
    y = 1000
    for k, line in enumerate(lines):
        lw = d.textlength(line, font=f)
        x = (W - lw) // 2
        if k == len(lines) - 1:
            bar = Image.new("RGBA", (int(lw) + 70, lh + 10), (255, 214, 10, 255))
            bar = bar.rotate(2, resample=Image.BICUBIC, expand=True)
            img.alpha_composite(bar, (int(x) - 35, y - 8))
            d = ImageDraw.Draw(img)
            d.text((x, y), line, font=f, fill=(15, 15, 30))
        else:
            d.text((x, y), line, font=f, fill=WHITE, stroke_width=9, stroke_fill=(0, 0, 0))
        y += lh + 14

    # presenter face in a ring, bottom right; brand at bottom left
    face = presenter_face()
    if face is not None:
        s = 250
        fc = face.resize((s, s), Image.LANCZOS)
        cm = Image.new("L", (s, s), 0)
        ImageDraw.Draw(cm).ellipse([0, 0, s - 1, s - 1], fill=255)
        ring = Image.new("RGBA", (s + 36, s + 36), (0, 0, 0, 0))
        ImageDraw.Draw(ring).ellipse([0, 0, s + 35, s + 35], fill=ORANGE + (255,))
        ImageDraw.Draw(ring).ellipse([10, 10, s + 25, s + 25], fill=WHITE + (255,))
        ring.paste(fc, (18, 18), cm)
        img.alpha_composite(ring, (W - s - 90, H - s - 62))
    d = ImageDraw.Draw(img)
    lg = logo_image()
    bx = 60
    if lg is not None:
        ls = 110
        lg = lg.resize((ls, int(ls * lg.height / lg.width)))
        img.alpha_composite(lg, (60, H - 118 - lg.height // 2 - 10))
        bx = 60 + ls + 20
    bf = font(40, True)
    d.text((bx, H - 200), "RAMA TECH", font=bf, fill=WHITE)
    d.text((bx, H - 150), "ULTIMATE", font=bf, fill=(255, 214, 10))
    d.rectangle([0, H - 16, W, H], fill=ORANGE)
    out = work / "thumb.jpg"
    rgb = img.convert("RGB")
    q = 90
    rgb.save(out, quality=q)
    while out.stat().st_size > 1_900_000 and q > 50:
        q -= 10
        rgb.save(out, quality=q)
    return out


def put_cover(reel, thumb, work, secs=0.6):
    """Show the thumbnail design for the first moment of the reel (YouTube often uses an early frame as the Shorts cover)."""
    out = work / "reel_cover.mp4"
    dur = duration(reel)
    cmd = ["ffmpeg", "-nostdin", "-y", "-i", str(reel), "-i", str(thumb), "-filter_complex",
           f"[1:v]scale={W}:{H},format=yuv420p[c];[0:v][c]overlay=0:0:eof_action=repeat:enable='lt(t,{secs})'[v]",
           "-map", "[v]", "-map", "0:a", "-t", f"{dur:.3f}", "-c:v", "libx264", "-preset", "veryfast", "-crf", "21",
           "-pix_fmt", "yuv420p", "-c:a", "copy", "-movflags", "+faststart", str(out)]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=300, stdin=subprocess.DEVNULL)
    if r.returncode:
        raise RuntimeError("cover ffmpeg failed: " + r.stderr[-800:])
    return out


# ------------------------------------------------------------------ YouTube Shorts
PLAYLISTS = {
    "Website Tips": ("website", "web design", "wordpress", "landing page", "domain", "hosting", "news portal", "ecommerce"),
    "SEO Tips": ("seo", "google ranking", "rank", "keyword", "backlink", "local seo", "google business"),
    "Social Media Marketing": ("instagram", "facebook", "social media", "reels", "youtube", "linkedin", "whatsapp"),
    "Google & Meta Ads": ("ads", "ppc", "campaign", "meta ads", "google ads", "lead generation"),
    "Cartoon Kahaniyan": (),
    "Tech Tips & AI Tools": ("ai tool", "chatgpt", "gemini", "smartphone", "android", "iphone", "phone trick", "gmail",
                             "google trick", "tech tip", "app "),
    "Digital Marketing Tips": (),
}


def pick_playlist(text, suggested=None):
    if suggested in PLAYLISTS:
        return suggested
    t = (text or "").lower()
    for name, words in PLAYLISTS.items():
        if any(w in t for w in words):
            return name
    return "Digital Marketing Tips"


_PL_CACHE = {}


def yt_playlist_id(yt, name):
    if not _PL_CACHE:
        req = yt.playlists().list(part="snippet", mine=True, maxResults=50)
        while req is not None:
            resp = req.execute()
            for it in resp.get("items", []):
                _PL_CACHE[it["snippet"]["title"]] = it["id"]
            req = yt.playlists().list_next(req, resp)
        _PL_CACHE.setdefault("__loaded__", "1")
    if name not in _PL_CACHE:
        body = {"snippet": {"title": name, "description": f"{name} in Hindi - short, practical tips by Rama Tech Ultimate. "
                                                           f"Website: {SITE}", "defaultLanguage": LANG},
                "status": {"privacyStatus": "public"}}
        _PL_CACHE[name] = yt.playlists().insert(part="snippet,status", body=body).execute()["id"]
    return _PL_CACHE[name]


def yt_add_to_playlist(yt, video_id, name):
    pid = yt_playlist_id(yt, name)
    body = {"snippet": {"playlistId": pid, "resourceId": {"kind": "youtube#video", "videoId": video_id}}}
    last = None
    for k in range(5):  # YouTube often answers 409 for a moment after a playlist/video is new: check, wait, retry
        try:
            have = yt.playlistItems().list(part="id", playlistId=pid, videoId=video_id, maxResults=1).execute()
            if have.get("items"):
                return name
        except Exception:
            pass
        try:
            yt.playlistItems().insert(part="snippet", body=body).execute()
            return name
        except Exception as e:
            last = e
            if "409" not in str(e) and "SERVICE_UNAVAILABLE" not in str(e):
                raise
            time.sleep(6 * (k + 1))
    raise last


def youtube():
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    creds = Credentials(None, refresh_token=os.environ["YT_REFRESH_TOKEN"], token_uri="https://oauth2.googleapis.com/token",
                        client_id=os.environ["YT_CLIENT_ID"], client_secret=os.environ["YT_CLIENT_SECRET"],
                        scopes=None)
    return build("youtube", "v3", credentials=creds, cache_discovery=False)


def yt_upload(yt, path, title, description, tags):
    from googleapiclient.http import MediaFileUpload
    body = {"snippet": {"title": title[:100], "description": description[:4900], "tags": tags[:30], "categoryId": "27",
                        "defaultLanguage": LANG, "defaultAudioLanguage": "hi" if LANG == "hi" else "en-IN"},
            "status": {"privacyStatus": PRIVACY, "selfDeclaredMadeForKids": False,
                       "containsSyntheticMedia": os.environ.get("YT_SYNTHETIC", "0") == "1"}}
    req = yt.videos().insert(part="snippet,status", body=body, media_body=MediaFileUpload(str(path), chunksize=-1, resumable=True))
    resp = None
    while resp is None:
        _, resp = req.next_chunk()
    return resp["id"]


# ------------------------------------------------------------------ Instagram Reels
BUFFER_KEY = os.environ.get("BUFFER_API_KEY", "")
BUFFER_ORG = os.environ.get("BUFFER_ORG_ID", "6b13171c063e55f42c81dfc8")
BUFFER_IG = os.environ.get("BUFFER_IG_CHANNEL", "6b1318388541f09ecb48d498")
# which Shorts of the day also go to Instagram (1 = first of the day, the tech-tip one)
IG_SLOTS = {int(x) for x in os.environ.get("IG_SLOTS", "1,5,8").split(",") if x.strip()}


def _gql_str(t):
    return json.dumps(t, ensure_ascii=False)


def _buffer_gql(query):
    r = requests.post("https://api.buffer.com", json={"query": query},
                      headers={"Authorization": f"Bearer {BUFFER_KEY}", "Content-Type": "application/json"}, timeout=(15, 90))
    d = r.json()
    if r.status_code != 200 or d.get("errors"):
        raise RuntimeError(f"buffer api {r.status_code}: {str(d)[:300]}")
    return d["data"]


def buffer_ig_upload(path, caption):
    """Instagram Reel through Buffer (Instagram is connected there; no Facebook login needed)."""
    b64 = lambda t: base64.b64encode(t.encode()).decode()
    size = os.path.getsize(path)
    with open(path, "rb") as fh:
        r = requests.post("https://uploads.buffer.com/uploads", data=fh, timeout=(20, 600), headers={
            "Authorization": f"Bearer {BUFFER_KEY}", "Tus-Resumable": "1.0.0",
            "Content-Type": "application/offset+octet-stream", "Upload-Length": str(size),
            "Upload-Metadata": f"filename {b64('reel.mp4')},organizationId {b64(BUFFER_ORG)}"})
    if r.status_code not in (200, 201):
        raise RuntimeError(f"buffer upload {r.status_code}: {r.text[:300]}")
    asset = r.json()
    aid, status = asset["id"], asset.get("status")
    wait, t0 = 5, time.time()
    while status != "ready":
        if status == "failed" or time.time() - t0 > 900:
            raise RuntimeError(f"buffer asset {aid} not ready: {status}")
        time.sleep(wait)
        wait = min(wait * 2, 60)
        d = _buffer_gql(f'query {{ assets(input: {{ organizationId: {_gql_str(BUFFER_ORG)}, ids: [{_gql_str(aid)}] }}) '
                        '{ edges { node { id status } } } }')
        edges = d["assets"]["edges"]
        status = edges[0]["node"]["status"] if edges else status
    d = _buffer_gql(f'mutation {{ createPost(input: {{ text: {_gql_str(caption[:2100])}, channelId: {_gql_str(BUFFER_IG)}, '
                    'schedulingType: automatic, mode: shareNow, '
                    f'assets: [{{ video: {{ id: {_gql_str(aid)} }} }}], '
                    'metadata: { instagram: { type: reel, shouldShareToFeed: true } } }) '
                    '{ ... on PostActionSuccess { post { id } } ... on MutationError { message } } }')
    res = d["createPost"]
    if not res.get("post"):
        raise RuntimeError("buffer post: " + str(res.get("message") or res)[:300])
    return "buffer:" + res["post"]["id"]


def ig_upload(path, caption):
    g = f"https://graph.facebook.com/{META_VER}"
    r = requests.post(f"{g}/{IG_USER}/media", data={"media_type": "REELS", "upload_type": "resumable", "caption": caption[:2100],
                                                    "share_to_feed": "true", "access_token": IG_TOKEN}, timeout=60)
    r.raise_for_status()
    cid = r.json()["id"]
    uri = r.json().get("uri") or f"https://rupload.facebook.com/ig-api-upload/{META_VER}/{cid}"
    data = Path(path).read_bytes()
    requests.post(uri, headers={"Authorization": f"OAuth {IG_TOKEN}", "offset": "0", "file_size": str(len(data))},
                  data=data, timeout=600).raise_for_status()
    for _ in range(60):
        st = requests.get(f"{g}/{cid}", params={"fields": "status_code,status", "access_token": IG_TOKEN}, timeout=30).json()
        if st.get("status_code") == "FINISHED":
            break
        if st.get("status_code") == "ERROR":
            raise RuntimeError(f"Instagram processing failed: {st}")
        time.sleep(10)
    p = requests.post(f"{g}/{IG_USER}/media_publish", data={"creation_id": cid, "access_token": IG_TOKEN}, timeout=60)
    p.raise_for_status()
    return p.json()["id"]


# ------------------------------------------------------------------ Facebook Page Reels
def fb_upload(path, description):
    g = f"https://graph.facebook.com/{META_VER}/{FB_PAGE}/video_reels"
    s = requests.post(g, data={"upload_phase": "start", "access_token": FB_TOKEN}, timeout=60)
    s.raise_for_status()
    vid = s.json()["video_id"]
    data = Path(path).read_bytes()
    requests.post(f"https://rupload.facebook.com/video-upload/{META_VER}/{vid}",
                  headers={"Authorization": f"OAuth {FB_TOKEN}", "offset": "0", "file_size": str(len(data))},
                  data=data, timeout=600).raise_for_status()
    f = requests.post(g, data={"upload_phase": "finish", "video_id": vid, "video_state": "PUBLISHED",
                               "description": description[:2000], "access_token": FB_TOKEN}, timeout=60)
    f.raise_for_status()
    return vid


# ------------------------------------------------------------------ main
IST = datetime.timedelta(hours=5, minutes=30)
CARTOON = os.environ.get("CARTOON_REELS", "1") == "1"


def build_cartoon(p, work):
    """A cartoon story reel (cartoon.py) about this blog post / tip. Returns (video, plan, thumbnail)."""
    import cartoon, cartoon_sample as cs
    title = clean(p["title"]["rendered"])
    body = clean(p["content"]["rendered"])[:1500]
    story = cs.make_story(f"{title}. {body}")
    audio, durs = cs.voice(story, work)
    music = sorted(Path("assets/music").glob("*.mp3"))
    reel = work / "cartoon.mp4"
    cartoon.render(story, durs, audio, reel, work, mode="drawn", music=random.choice(music) if music else None)
    thumb = work / "cartoon_thumb.jpg"
    subprocess.run(["ffmpeg", "-nostdin", "-y", "-loglevel", "error", "-ss", f"{max(0.5, min(durs[0] - 0.3, 1.6)):.2f}",
                    "-i", str(reel), "-frames:v", "1", "-q:v", "3", str(thumb)], check=True, timeout=120)
    sc = story["scenes"]
    plan = {"title": story.get("title") or title, "yt_title": story.get("yt_title") or title,
            "caption": story.get("ig_caption") or title, "hashtags": story.get("hashtags") or [],
            "hook": sc[0].get("caption", ""), "excerpt": clean(p["excerpt"]["rendered"]) or title,
            "points": [{"text": x.get("caption", ""), "say": x.get("bubble", "")} for x in sc],
            "yt_intro": story.get("ig_caption") or title, "cartoon": True}
    return reel, plan, thumb
SLOTS = [tuple(int(x) for x in t.split(":")) for t in
         os.environ.get("SLOTS", "07:20,09:05,10:50,12:35,14:20,16:05,17:50,19:35,21:20").split(",") if t.strip()]


def day_slots(now, ups):
    """Shorts go out 7 AM - 11 PM IST at fixed slots. Returns (uploads since today's 7 AM IST, slots passed so far)."""
    ist = (now + IST).replace(tzinfo=None)
    day0 = ist.replace(hour=7, minute=0, second=0, microsecond=0)
    if ist < day0:
        day0 -= datetime.timedelta(days=1)
    passed = sum(1 for h, m in SLOTS if day0.replace(hour=h, minute=m) <= ist)
    done = sum(1 for t in ups if (t + IST).replace(tzinfo=None) >= day0)
    return done, passed


def main():
    import faulthandler, sys
    faulthandler.dump_traceback_later(240, repeat=True, file=sys.stderr)  # if a step hangs, the log shows where
    state = json.loads(STATE.read_text()) if STATE.exists() else {"done": {}}
    # catch-up: GitHub sometimes skips scheduled runs, so a run may make 2 videos, but never more than DAILY_MAX a day
    now = datetime.datetime.now(datetime.timezone.utc)
    ups = [datetime.datetime.fromisoformat(t) for t in state.get("uploads", [])]
    ups = [t for t in ups if now - t < datetime.timedelta(days=2)]
    state["uploads"] = [t.isoformat() for t in ups]
    done_today, passed = day_slots(now, ups)
    left = int(os.environ.get("DAILY_MAX", "9")) - done_today
    if left <= 0 and not DRY_RUN:
        print("Today's Shorts are all done - skipping this run.")
        return
    # catch-up: if 2+ slots were missed (GitHub skipped runs), make 2 videos in this run
    per_run = max(1, min(MAX_PER_RUN if passed - done_today >= 2 else 1, left)) if not DRY_RUN else 1
    posts = [p for p in fetch_posts() if str(p["id"]) not in state["done"] and (not START_AFTER or p["date"] >= START_AFTER)]
    # brand-new blogs (last 2 days) first, newest first; then the old backlog, oldest first
    recent = (now + datetime.timedelta(hours=5, minutes=30) - datetime.timedelta(days=2)).replace(tzinfo=None).isoformat()
    new_p = sorted([p for p in posts if p["date"] >= recent], key=lambda p: p["date"], reverse=True)
    old_p = sorted([p for p in posts if p["date"] < recent], key=lambda p: p["date"])
    tips_day = [t for t in state.get("tips", []) if now - datetime.datetime.fromisoformat(t["at"]) < datetime.timedelta(days=1)]
    want_tips = int(os.environ.get("TIPS_PER_DAY", "1")) if posts else int(os.environ.get("TIPS_WHEN_NO_BLOGS", "4"))
    todo = []
    if len(tips_day) < want_tips:
        tp = tip_post(state)
        if tp:
            todo.append(tp)
            print("tech-tip Short:", clean(tp["title"]["rendered"]))
    todo += [fetch_post(p["id"]) for p in (new_p + old_p)[:per_run - len(todo)]]
    print(f"{len(posts)} blogs still waiting for a video")
    if not todo:
        print("No new posts.")
        return
    have_yt = bool(os.environ.get("YT_REFRESH_TOKEN"))
    have_ig = bool(IG_USER and IG_TOKEN)
    have_fb = bool(FB_PAGE and FB_TOKEN)
    if not DRY_RUN and not (have_yt or have_ig or have_fb):
        print("No YouTube / Instagram / Facebook secrets yet - skipping.")
        return
    yt = youtube() if (have_yt and not DRY_RUN) else None
    day_count = done_today
    for p in todo:
        work = Path(tempfile.mkdtemp())
        plan = None
        # the Shorts that also go to Instagram are made as cartoon story reels
        if CARTOON and (day_count + 1) in IG_SLOTS:
            try:
                reel, plan, thumb = build_cartoon(p, work)
                print("cartoon reel ->", plan["title"])
            except Exception as e:
                print("cartoon failed, making a normal Short:", str(e)[:300])
                plan = None
        if plan is None:
            plan = make_plan(p)
            if p.get("is_tip") and not plan.get("points"):
                print("tech-tip script failed - skipped")
                continue
            reel, thumb_pic = build_reel(p, plan, work)
            try:
                thumb = make_thumb(plan, thumb_pic, work)
            except Exception as e:
                thumb = None
                print("thumbnail make error:", e)
            if thumb and os.environ.get("COVER_FRAME", "1") == "1":
                try:
                    reel = put_cover(reel, thumb, work)
                except Exception as e:
                    print("cover frame skipped:", e)
        link = p["link"]
        is_tip = bool(p.get("is_tip"))
        tags_h = [h if h.startswith("#") else "#" + h for h in plan.get("hashtags", [])][:10]
        hashtags = " ".join(tags_h + ["#RamaTechUltimate", "#DigitalMarketing", "#Shorts"])
        ig_tags = [h for h in dict.fromkeys(tags_h + ["#RamaTechUltimate"]) if h.lower() != "#shorts"][:8]
        caption = (f"{plan.get('caption') or plan['title']}\n\n" + ("" if (is_tip or plan.get("cartoon")) else "📖 पूरी गाइड: link in bio\n\n")
                   + " ".join(ig_tags))
        no_s = [h for h in tags_h if h.lower() != "#shorts"]
        yt_tags_h = no_s[:3] + ["#Shorts"]
        point_lines = "\n".join(f"✅ {pt.get('text', '')} – {pt.get('say', '')}" for pt in plan.get("points", []))
        intro = plan.get("yt_intro") or plan.get("caption") or plan["excerpt"]
        long_d = plan.get("yt_description") or plan["excerpt"]
        keywords = [k.strip() for k in plan.get("yt_keywords", []) if isinstance(k, str) and k.strip()]
        desc = (f"{intro}\n\n" + ("" if is_tip else f"📖 पूरी गाइड पढ़ें: {link}\n\n") +
                f"🎯 इस Short में आप जानेंगे:\n{point_lines}\n\n"
                f"📝 {plan['title']}\n{long_d}\n\n"
                + (f"🔎 Related searches: {', '.join(keywords[:12])}\n\n" if keywords else "")
                + "🏢 Rama Tech Ultimate – Website Design & Digital Marketing Agency, New Delhi\n"
                "हम छोटे business, startups, schools, clinics और coaches के लिए website design, SEO, "
                "Google Ads, social media marketing और news portal development करते हैं।\n\n"
                f"🌐 Website: {SITE}\n📞 WhatsApp: +91 93108 41710\n"
                "🔔 ऐसी और digital marketing tips के लिए channel subscribe करें!\n\n"
                f"{' '.join(yt_tags_h)} {' '.join(no_s[3:])} #RamaTechUltimate #DigitalMarketing")
        yt_title = (plan.get("yt_title") or plan["title"]).strip()[:85]
        if "#shorts" not in yt_title.lower():
            yt_title = yt_title + " #Shorts"
        tags, total = [], 0
        for t in keywords + [t.strip("#") for t in tags_h] + ["Rama Tech Ultimate", "digital marketing hindi",
                                                               "website design", "SEO"]:
            if t.lower() not in [x.lower() for x in tags] and total + len(t) + 3 < 480:
                tags.append(t); total += len(t) + 3
        entry = {"title": plan["title"], "link": link}
        if DRY_RUN:
            Path("out").mkdir(exist_ok=True)
            run(["cp", str(reel), f"out/{p['id']}_reel.mp4"])
            if thumb:
                run(["cp", str(thumb), f"out/{p['id']}_thumb.jpg"])
            print("DRY RUN made reel", f"{duration(reel):.0f}s", "|", yt_title, "|", plan["hook"])
            continue
        ig_now = bool(BUFFER_KEY) and (day_count + 1) in IG_SLOTS
        for name, ok, fn in (("youtube", yt is not None, lambda: yt_upload(yt, reel, yt_title, desc, tags)),
                             ("instagram", ig_now or have_ig, lambda: buffer_ig_upload(reel, caption) if ig_now else ig_upload(reel, caption)),
                             ("facebook", have_fb, lambda: fb_upload(reel, f"{caption}\n\n{link}"))):
            if not ok:
                continue
            try:
                entry[name] = fn()
                print(name, "->", entry[name])
            except Exception as e:
                entry[name + "_error"] = str(e)[:300]
                print(name, "error:", e)
        if entry.get("youtube"):
            vid = entry["youtube"]
            if thumb:
                try:
                    from googleapiclient.http import MediaFileUpload
                    yt.thumbnails().set(videoId=vid, media_body=MediaFileUpload(str(thumb), mimetype="image/jpeg")).execute()
                    entry["thumb"] = True
                    print("thumbnail -> set")
                except Exception as e:
                    print("thumbnail error:", str(e)[:300])
            try:
                entry["playlist"] = yt_add_to_playlist(yt, vid, "Cartoon Kahaniyan" if plan.get("cartoon") else "Tech Tips & AI Tools" if is_tip else
                                                       pick_playlist(plan["title"] + " " + yt_title, plan.get("playlist")))
                print("playlist ->", entry["playlist"])
            except Exception as e:
                entry["playlist_error"] = str(e)[:200]
                print("playlist error:", str(e)[:300])
            state.setdefault("uploads", []).append(datetime.datetime.now(datetime.timezone.utc).isoformat())
            day_count += 1
            if is_tip:
                state.setdefault("tips", []).append({"at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                                                     "title": plan["title"], "youtube": vid})
                state["tips"] = state["tips"][-120:]
        if not is_tip:
            state["done"][str(p["id"])] = entry
        STATE.write_text(json.dumps(state, indent=1, ensure_ascii=False))
    if yt is not None:  # put older Shorts into playlists too, up to 8 per run
        n = 0
        for e in state["done"].values():
            if n >= 8:
                break
            if e.get("youtube") and not e.get("playlist") and e.get("pl_tries", 0) < 3:
                e["pl_tries"] = e.get("pl_tries", 0) + 1
                try:
                    e["playlist"] = yt_add_to_playlist(yt, e["youtube"], pick_playlist(e.get("title", "")))
                    e.pop("playlist_error", None)
                    n += 1
                except Exception as ex:
                    e["playlist_error"] = str(ex)[:200]
                    print("playlist backfill error:", str(ex)[:300])
                    if "403" in str(ex) or "quota" in str(ex).lower():
                        break
        if n:
            print("added", n, "older Shorts to playlists")
        STATE.write_text(json.dumps(state, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
