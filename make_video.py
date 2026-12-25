"""Rama Tech Ultimate: blog post -> Hindi narrated video -> YouTube (+ Instagram Reel).

Runs on GitHub Actions. For every newly published blog post it:
  1. writes a short Hindi video script (Gemini if GEMINI_API_KEY is set, otherwise Google Translate),
  2. picks stock footage per scene (Pexels if PEXELS_API_KEY is set, otherwise animated backgrounds),
  3. renders scenes with animated text, bullet points that appear with the voice, and Hindi captions,
  4. adds the presenter intro/outro clips, optional background music,
  5. uploads a 16:9 video to YouTube and a 9:16 Reel to Instagram (each only if its secrets exist).
"""
import asyncio, html, io, json, os, random, re, subprocess, tempfile, time
from pathlib import Path

import requests
from PIL import Image, ImageDraw, ImageFilter, ImageFont

SITE = os.environ.get("SITE_URL", "https://ramatechultimate.com").rstrip("/")
VOICE = os.environ.get("TTS_VOICE", "hi-IN-MadhurNeural")
LANG = os.environ.get("VIDEO_LANG", "hi")
MAX_PER_RUN = int(os.environ.get("MAX_PER_RUN", "1"))
MAKE_SHORTS = os.environ.get("MAKE_SHORTS", "0") == "1"   # also upload the 9:16 version to YouTube Shorts
MAKE_REEL = os.environ.get("MAKE_REEL", "1") == "1"       # build the 9:16 version (for Instagram)
PRIVACY = os.environ.get("YT_PRIVACY", "public")
DRY_RUN = os.environ.get("DRY_RUN", "0") == "1"
START_AFTER = os.environ.get("START_AFTER", "")
GEMINI_KEY = os.environ.get("GEMINI_API_KEY", "")
GEMINI_MODELS = [m for m in [os.environ.get("GEMINI_MODEL", ""), "gemini-flash-latest", "gemini-3.6-flash", "gemini-2.5-flash"] if m]
PEXELS_KEY = os.environ.get("PEXELS_API_KEY", "")
IG_USER = os.environ.get("IG_USER_ID", "")
IG_TOKEN = os.environ.get("IG_ACCESS_TOKEN", "")
IG_VER = os.environ.get("IG_API_VERSION", "v25.0")
STATE = Path("state.json")
UA = {"User-Agent": "RTU-Video-Bot/2.0"}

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


# ------------------------------------------------------------------ content
def clean(t):
    t = re.sub(r"<[^>]+>", " ", t or "")
    return re.sub(r"\s+", " ", html.unescape(t)).strip()


def fetch_posts():
    r = requests.get(f"{SITE}/wp-json/wp/v2/posts", params={"per_page": 10, "_embed": "wp:featuredmedia,wp:term"}, headers=UA, timeout=30)
    r.raise_for_status()
    return r.json()


def outline_from_html(p):
    """Basic English outline straight from the post: [(heading, [points])]."""
    body = p["content"]["rendered"]
    parts = re.split(r"<h2[^>]*>(.*?)</h2>", body, flags=re.S)
    out = []
    for i in range(1, len(parts) - 1, 2):
        head = clean(parts[i])
        if re.search(r"faq|frequently|conclusion", head, re.I):
            continue
        sec = parts[i + 1]
        pts = [clean(x) for x in re.findall(r"<li[^>]*>(.*?)</li>", sec, re.S)]
        pts = pts or [clean(x) for x in re.findall(r"<h3[^>]*>(.*?)</h3>", sec, re.S)]
        pts = [(b.split(":")[0] if ":" in b[:60] else b) for b in pts]
        pts = [" ".join(b.split()[:9]) for b in pts if b][:4]
        if not pts:
            paras = [clean(x) for x in re.findall(r"<p[^>]*>(.*?)</p>", sec, re.S)]
            if paras:
                pts = [" ".join(re.split(r"(?<=[.!?])\s", paras[0])[0].split()[:10])]
        out.append((head, pts))
        if len(out) >= 5:
            break
    return out


def gemini_plan(p, title, excerpt):
    text = clean(p["content"]["rendered"])[:7000]
    prompt = f"""You write scripts for short, engaging YouTube explainer videos for "Rama Tech Ultimate", a web design and
digital marketing agency in New Delhi. Turn this blog post into a video script.

Rules:
- Narration language: simple, friendly, conversational Hindi in Devanagari script, the way a young Indian expert talks.
  Keep common English tech words in English (Latin script): website, SEO, Google Ads, Instagram, leads, etc.
- 4 to 6 scenes after the hook. Each scene: a short English heading (max 6 words), 2-4 short English on-screen points
  (max 7 words each), and narration = one Hindi sentence introducing the heading followed by exactly one Hindi
  sentence per point (so len(narration) == len(points) + 1). Each sentence under 25 words.
- "visual" = 2-4 English words to search stock video footage for that scene (people, offices, phones, shops, etc.).
- Total narration about 60-110 seconds when spoken. No phone numbers, no prices you cannot see in the post.
- Return only JSON with keys: hook (Hindi, 1-2 sentences that make people keep watching), hook_visual,
  scenes [{{heading, points, narration, visual}}], yt_title (Hinglish or Hindi, max 90 chars, catchy, include the main keyword),
  description (Hindi, 2-3 sentences), hashtags (6-10 items, each starting with #), reel_caption (Hinglish, 2-3 short lines).

Title: {title}
Summary: {excerpt}
Post: {text}"""
    body = {"contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"responseMimeType": "application/json", "temperature": 0.7}}
    last = None
    for model in GEMINI_MODELS:
        try:
            r = requests.post(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                              params={"key": GEMINI_KEY}, json=body, timeout=120)
            if r.status_code != 200:
                last = f"{model}: {r.status_code}"
                continue
            raw = r.json()["candidates"][0]["content"]["parts"][0]["text"]
            plan = json.loads(raw[raw.find("{"):raw.rfind("}") + 1])
            scenes = []
            for s in plan["scenes"]:
                pts = [str(x) for x in s.get("points", [])][:4]
                nar = [str(x) for x in s.get("narration", [])]
                if len(nar) < len(pts) + 1:
                    nar += [""] * (len(pts) + 1 - len(nar))
                scenes.append({"heading": s["heading"], "points": pts, "narration": nar[:len(pts) + 1], "visual": s.get("visual", "")})
            plan["scenes"] = scenes[:6]
            print("script by", model)
            return plan
        except Exception as e:  # try the next model
            last = f"{model}: {e}"
    print("Gemini unavailable, using translation:", last)
    return None


def translate(texts):
    if LANG == "en":
        return texts
    from deep_translator import GoogleTranslator
    tr = GoogleTranslator(source="en", target=LANG)
    out = []
    for t in texts:
        try:
            out.append(tr.translate(t) if t else t)
        except Exception:
            out.append(t)
    return out


def fallback_plan(p, title, excerpt):
    scenes = []
    for head, pts in outline_from_html(p):
        eng = [head + "."] + [x.rstrip(".") + "." for x in pts]
        scenes.append({"heading": head, "points": pts, "narration": translate(eng), "visual": head})
    hook = translate([f"{title}. {excerpt}"])[0]
    return {"hook": hook, "hook_visual": title, "scenes": scenes, "yt_title": title, "description": excerpt,
            "hashtags": [], "reel_caption": title}


def make_plan(p):
    title = clean(p["title"]["rendered"])
    excerpt = clean(p["excerpt"]["rendered"])
    plan = (gemini_plan(p, title, excerpt) if GEMINI_KEY else None) or fallback_plan(p, title, excerpt)
    end = {"hi": "पूरी गाइड का link description में है। ऐसी और tips के लिए channel subscribe कीजिए।"}.get(
        LANG, "Read the full guide using the link in the description, and subscribe for more tips.")
    plan["scenes"] = [{"heading": title, "points": [], "narration": [plan.get("hook") or title],
                       "visual": plan.get("hook_visual") or title, "title": True}] + plan["scenes"] + \
                     [{"heading": "Read the full guide", "points": ["Link in the description", "ramatechultimate.com"],
                       "narration": [end, "", ""], "visual": "laptop website", "end": True}]
    plan["title"], plan["excerpt"] = title, excerpt
    return plan


# ------------------------------------------------------------------ voice + captions
async def _tts(text, out):
    import edge_tts
    words = []
    with open(out, "wb") as f:
        async for ch in edge_tts.Communicate(text, VOICE, rate="+4%", boundary="WordBoundary").stream():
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


def scene_audio(narr, work, tag):
    """Speak each narration line; return (audio path, [start time of each line], [(start, end, words)])."""
    gap = 0.25
    sil = work / "sil.mp3"
    if not sil.exists():
        run(["ffmpeg", "-y", "-f", "lavfi", "-i", "anullsrc=r=24000:cl=mono", "-t", str(gap), "-c:a", "libmp3lame", "-b:a", "48k", str(sil)])
    files, starts, caps, t = [], [], [], 0.3
    lead = work / "lead.mp3"
    if not lead.exists():
        run(["ffmpeg", "-y", "-f", "lavfi", "-i", "anullsrc=r=24000:cl=mono", "-t", "0.3", "-c:a", "libmp3lame", "-b:a", "48k", str(lead)])
    files.append(lead)
    for k, line in enumerate(narr):
        starts.append(t)
        if not line.strip():
            continue
        a = work / f"{tag}_{k}.mp3"
        words = tts(line, str(a))
        d = duration(a)
        if words:
            chunk, cs = [], None
            for (s, e, w) in words:
                if cs is None:
                    cs = s
                chunk.append(w)
                if len(" ".join(chunk)) > 32:
                    caps.append((t + cs, t + e, " ".join(chunk)))
                    chunk, cs = [], None
            if chunk:
                caps.append((t + cs, t + words[-1][1], " ".join(chunk)))
        else:  # no word timings: spread the sentence evenly
            parts = textwrap_words(line, 5)
            for j, ptxt in enumerate(parts):
                caps.append((t + d * j / len(parts), t + d * (j + 1) / len(parts), ptxt))
        files += [a, sil]
        t += d + gap
    lst = work / f"{tag}_list.txt"
    lst.write_text("".join(f"file '{f}'\n" for f in files))
    out = work / f"{tag}.m4a"
    run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(lst), "-ar", "44100", "-ac", "2", "-c:a", "aac", "-b:a", "128k", str(out)])
    return out, starts, caps, duration(out)


def textwrap_words(s, n):
    w = s.split()
    return [" ".join(w[i:i + n]) for i in range(0, len(w), n)] or [s]


def ass_time(t):
    t = max(0, t)
    return f"{int(t // 3600)}:{int(t % 3600 // 60):02d}:{t % 60:05.2f}"


def write_ass(caps, W, H, path):
    vertical = H > W
    fs = int(H * (0.036 if vertical else 0.05))
    mv = int(H * (0.2 if vertical else 0.1))
    head = (f"[Script Info]\nScriptType: v4.00+\nPlayResX: {W}\nPlayResY: {H}\nWrapStyle: 0\n\n[V4+ Styles]\n"
            "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, "
            "StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
            f"Style: Cap,Noto Sans Devanagari,{fs},&H00FFFFFF,&H0000FFFF,&H64000000,&H64000000,-1,0,0,0,100,100,0,0,3,14,0,2,"
            f"{int(W * 0.08)},{int(W * 0.08)},{mv},1\n\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n")
    lines = [f"Dialogue: 0,{ass_time(s)},{ass_time(e + 0.15)},Cap,,0,0,0,,{txt.replace(chr(10), ' ')}" for s, e, txt in caps]
    Path(path).write_text(head + "\n".join(lines) + "\n", encoding="utf-8")


# ------------------------------------------------------------------ visuals
def featured_image(p):
    try:
        url = p["_embedded"]["wp:featuredmedia"][0]["source_url"]
        return Image.open(io.BytesIO(requests.get(url, headers=UA, timeout=30).content)).convert("RGB")
    except Exception:
        return None


_used = set()


def pexels_video(query, vertical, work, tag):
    if not PEXELS_KEY or not query:
        return None
    try:
        r = requests.get("https://api.pexels.com/videos/search", headers={"Authorization": PEXELS_KEY},
                         params={"query": query, "orientation": "portrait" if vertical else "landscape", "per_page": 8, "size": "medium"}, timeout=30)
        vids = [v for v in r.json().get("videos", []) if v["id"] not in _used and v.get("duration", 0) >= 5]
        if not vids:
            return None
        v = vids[0]
        _used.add(v["id"])
        target = 1080 if vertical else 1920
        files = [f for f in v["video_files"] if f.get("width") and f.get("file_type") == "video/mp4"]
        files.sort(key=lambda f: abs((f["height"] if vertical else f["width"]) - target))
        out = work / f"bg_{tag}.mp4"
        with requests.get(files[0]["link"], stream=True, timeout=120) as dl:
            with open(out, "wb") as fh:
                for c in dl.iter_content(1 << 20):
                    fh.write(c)
        return out
    except Exception as e:
        print("pexels skipped:", e)
        return None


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
    for f in sorted(Path("assets").iterdir()) if Path("assets").exists() else []:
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


def base_layer(W, H, sc, idx, total, cover, category):
    """Shade + heading + footer + badge. Points are drawn on separate layers so they can appear one by one."""
    vertical = H > W
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    shade = Image.new("L", (W, H), 0)
    sd = ImageDraw.Draw(shade)
    if vertical:
        for y in range(H):
            sd.line([(0, y), (W, y)], fill=int(150 + 70 * abs(y / H - 0.5) * 2))
    else:
        for x in range(W):
            sd.line([(x, 0), (x, H)], fill=int(max(70, 235 - 190 * x / W)))
    img.paste(Image.new("RGBA", (W, H), NAVY + (255,)), (0, 0), shade)
    d = ImageDraw.Draw(img)
    pad = int(W * (0.075 if vertical else 0.06))
    d.rectangle([0, 0, W, int(H * 0.008)], fill=ORANGE + (255,))
    fb = int(H * (0.04 if vertical else 0.06))
    d.rectangle([0, H - fb, W, H], fill=BLUE + (255,))
    ff = font(int(fb * 0.42), True)
    d.text((pad, H - fb + int(fb * 0.27)), "RAMA TECH ULTIMATE  •  ramatechultimate.com", font=ff, fill=WHITE)
    d.rectangle([0, H - fb - 6, int(W * (idx + 1) / total), H - fb], fill=ORANGE + (255,))
    lg = logo_image()
    if lg is not None:
        s = int(H * (0.06 if vertical else 0.1))
        lg = lg.resize((s, int(s * lg.height / lg.width)))
        img.alpha_composite(lg, (W - s - pad // 2, int(H * 0.03)))
    y = int(H * (0.1 if vertical else 0.12))
    text_w = W - 2 * pad if vertical or not (sc.get("title") and cover) else int(W * 0.46)
    if sc.get("title"):
        cf = font(int(H * (0.022 if vertical else 0.032)), True)
        lab = (category or "Guide").upper()
        tw = d.textlength(lab, font=cf)
        d.rounded_rectangle([pad, y, pad + tw + 44, y + int(cf.size * 1.9)], 20, fill=ORANGE + (255,))
        d.text((pad + 22, y + int(cf.size * 0.35)), lab, font=cf, fill=WHITE)
        y += int(cf.size * 2.8)
    hs = int(H * (0.045 if vertical else (0.07 if sc.get("title") else 0.068)))
    hf = font(hs, True, sc["heading"])
    for line in wrap(d, sc["heading"], hf, text_w)[:4]:
        d.text((pad + 3, y + 3), line, font=hf, fill=(0, 0, 0, 120))
        d.text((pad, y), line, font=hf, fill=WHITE)
        y += int(hs * 1.22)
    d.rectangle([pad, y + 8, pad + int(W * 0.08), y + 16], fill=ORANGE + (255,))
    if sc.get("title") and cover is not None:
        cw = int(W * (0.84 if vertical else 0.4))
        ch = int(cw * cover.height / cover.width)
        c = cover.resize((cw, ch)).convert("RGBA")
        m = Image.new("L", (cw, ch), 0)
        ImageDraw.Draw(m).rounded_rectangle([0, 0, cw, ch], 28, fill=255)
        sh = Image.new("RGBA", (cw + 60, ch + 60), (0, 0, 0, 0))
        ImageDraw.Draw(sh).rounded_rectangle([30, 40, cw + 30, ch + 40], 28, fill=(0, 0, 0, 140))
        sh = sh.filter(ImageFilter.GaussianBlur(18))
        x0 = (W - cw) // 2 if vertical else W - cw - int(pad * 0.9)
        y0 = int(H * 0.42) if vertical else (H - ch) // 2 - int(H * 0.02)
        img.alpha_composite(sh, (x0 - 30, y0 - 30))
        img.paste(c, (x0, y0), m)
    return img, y + int(H * 0.05)


def point_layers(W, H, points, y0):
    vertical = H > W
    pad = int(W * (0.075 if vertical else 0.06))
    width = W - 2 * pad if vertical else int(W * 0.56)
    bf = font(int(H * (0.03 if vertical else 0.045)), True)
    layers, y = [], y0
    for i, pt in enumerate(points):
        img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        bf = font(bf.size, True, pt)
        lines = wrap(d, pt, bf, width - int(bf.size * 2.6))[:2]
        h = int(bf.size * 1.3 * len(lines) + bf.size * 0.9)
        d.rounded_rectangle([pad, y, pad + width, y + h], 22, fill=(255, 255, 255, 38), outline=(255, 255, 255, 70), width=2)
        r = int(bf.size * 0.75)
        cx, cy = pad + int(bf.size * 1.1), y + h // 2
        d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=ORANGE + (255,))
        nf = font(int(bf.size * 0.9), True)
        nw = d.textlength(str(i + 1), font=nf)
        d.text((cx - nw / 2, cy - nf.size * 0.62), str(i + 1), font=nf, fill=WHITE)
        ty = y + int(bf.size * 0.45)
        for ln in lines:
            d.text((pad + int(bf.size * 2.3), ty), ln, font=bf, fill=WHITE)
            ty += int(bf.size * 1.3)
        layers.append(img)
        y += h + int(H * (0.022 if vertical else 0.03))
        if y > H * (0.68 if vertical else 0.8):
            break
    return layers


PALETTES = [("0x0b1f44", "0x1354c4", "0x2a0b44"), ("0x0b1f44", "0x0f766e", "0x1354c4"), ("0x1e1b4b", "0x1354c4", "0x0b1f44"),
            ("0x0b1f44", "0x7c2d12", "0x1354c4")]


def render_scene(sc, idx, total, W, H, work, cover, category, audio):
    a_path, starts, caps, adur = audio
    D = max(adur + 0.5, 3.0)
    tag = f"{W}_{idx}"
    vertical = H > W
    base, y0 = base_layer(W, H, sc, idx, total, cover, category)
    bp = work / f"base_{tag}.png"
    base.save(bp)
    pls = point_layers(W, H, sc["points"], y0)
    inputs, filt = [], []
    bg = pexels_video(sc.get("visual"), vertical, work, tag)
    if bg:
        inputs += ["-stream_loop", "-1", "-i", str(bg)]
        filt.append(f"[0:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1,fps=30,eq=saturation=0.9[bg]")
    elif sc.get("title") and cover is not None:
        blur = work / f"blur_{tag}.jpg"
        cover.resize((W // 4, int(W / 4 * cover.height / cover.width))).filter(ImageFilter.GaussianBlur(6)).save(blur)
        inputs += ["-loop", "1", "-framerate", "30", "-i", str(blur)]
        filt.append(f"[0:v]scale={W * 2}:{H * 2}:force_original_aspect_ratio=increase,crop={W * 2}:{H * 2},"
                    f"zoompan=z='min(zoom+0.0007,1.2)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s={W}x{H}:fps=30,setsar=1[bg]")
    else:
        c0, c1, c2 = PALETTES[idx % len(PALETTES)]
        inputs += ["-f", "lavfi", "-i", f"gradients=s={W}x{H}:c0={c0}:c1={c1}:c2={c2}:nb_colors=3:speed=0.015:rate=30:seed={idx + 3}"]
        filt.append("[0:v]setsar=1[bg]")
    inputs += ["-loop", "1", "-framerate", "30", "-t", f"{D:.2f}", "-i", str(bp)]
    filt.append("[1:v]format=rgba,fade=in:st=0:d=0.5:alpha=1[l1];[bg][l1]overlay=x='min(0,-40+t*160)':y=0[v1]")
    prev = "v1"
    for k, layer in enumerate(pls):
        lp = work / f"pt_{tag}_{k}.png"
        layer.save(lp)
        inputs += ["-loop", "1", "-framerate", "30", "-t", f"{D:.2f}", "-i", str(lp)]
        T = starts[k + 1] if k + 1 < len(starts) else 0.4 + 0.8 * k
        n = k + 2
        filt.append(f"[{n}:v]format=rgba,fade=in:st={T:.2f}:d=0.45:alpha=1[p{k}];"
                    f"[{prev}][p{k}]overlay=x='if(lt(t,{T:.2f}),0,min(0,-60+(t-{T:.2f})*240))':y=0[q{k}]")
        prev = f"q{k}"
    ass = work / f"cap_{tag}.ass"
    write_ass(caps, W, H, ass)
    na = len(inputs) // 2  # not exact for lavfi but audio index is computed below
    inputs += ["-i", str(a_path)]
    a_idx = sum(1 for x in inputs if x == "-i") - 1
    filt.append(f"[{prev}]ass='{ass}':fontsdir=/usr/share/fonts/truetype/noto,fade=in:st=0:d=0.25,"
                f"fade=out:st={D - 0.3:.2f}:d=0.3,format=yuv420p[v];[{a_idx}:a]apad[a]")
    out = work / f"scene_{tag}.mp4"
    run(["ffmpeg", "-y", *inputs, "-filter_complex", ";".join(filt), "-map", "[v]", "-map", "[a]", "-t", f"{D:.2f}",
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-r", "30", "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2", str(out)])
    return out


# ------------------------------------------------------------------ presenter clips
def _clip(folder):
    found = sorted(Path("assets", folder).glob("*.mp4"))
    return found[0] if found else None


INTRO, OUTRO = _clip("intro"), _clip("outro")


def side_panel(W, H, lines):
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    x, y, tw = int(W * 0.47), int(H * 0.2), int(W * 0.47)
    d.rectangle([x - 30, y - 20, x - 22, int(H * 0.75)], fill=ORANGE)
    for text, size, bold, col in lines:
        f = font(int(H * size), bold, text)
        for ln in wrap(d, text, f, tw)[:4]:
            d.text((x, y), ln, font=f, fill=col)
            y += int(f.size * 1.25)
        y += int(H * 0.03)
    return img


def presenter(src, W, H, work, name, lines):
    out = str(work / f"{name}_{W}.mp4")
    if H > W:
        vf = f"[0:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},fps=30,setsar=1,format=yuv420p[v]"
        inputs = ["-i", str(src)]
    else:
        png = work / f"{name}_panel.png"
        side_panel(W, H, lines).save(png)
        vf = (f"[0:v]split[a][b];[a]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},boxblur=30:2,"
              f"colorchannelmixer=rr=0.45:gg=0.45:bb=0.55[bg];[b]scale=-2:{H}[fg];"
              f"[bg][fg]overlay=x={int(W * 0.08)}:y=0[m];[m][1:v]overlay=0:0,fps=30,setsar=1,format=yuv420p[v]")
        inputs = ["-i", str(src), "-loop", "1", "-i", str(png)]
    run(["ffmpeg", "-y", *inputs, "-filter_complex", vf + ";[0:a]loudnorm=I=-16:TP=-1.5,aresample=44100[a]",
         "-map", "[v]", "-map", "[a]", "-t", f"{duration(src):.2f}", "-c:v", "libx264", "-preset", "veryfast", "-crf", "22",
         "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2", "-r", "30", out])
    return out


def render_video(plan, cover, category, W, H, work, out, audios, scene_ids):
    clips = []
    if INTRO:
        clips.append(presenter(INTRO, W, H, work, "intro", [
            ("AMAN SAHU", 0.045, True, ORANGE), ("Founder, Rama Tech Ultimate", 0.035, False, LIGHT),
            ("आज का topic:", 0.035, False, LIGHT), (plan["title"], 0.06, True, WHITE)]))
    sc_all = plan["scenes"]
    for n, i in enumerate(scene_ids):
        clips.append(str(render_scene(sc_all[i], n, len(scene_ids), W, H, work, cover, category, audios[i])))
    if OUTRO:
        clips.append(presenter(OUTRO, W, H, work, "outro", [
            ("Need a website or more leads?", 0.055, True, WHITE), ("ramatechultimate.com", 0.042, True, ORANGE),
            ("WhatsApp: +91 93108 41710", 0.038, False, LIGHT), ("Subscribe for weekly tips", 0.035, False, LIGHT)]))
    lst = work / f"list{W}.txt"
    lst.write_text("".join(f"file '{c}'\n" for c in clips))
    joined = work / f"joined{W}.mp4"
    run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", str(joined)])
    music = sorted(Path("assets/music").glob("*.mp3")) if Path("assets/music").exists() else []
    if music:
        run(["ffmpeg", "-y", "-i", str(joined), "-stream_loop", "-1", "-i", str(random.choice(music)), "-filter_complex",
             "[1:a]volume=0.07[m];[0:a][m]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[a]",
             "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-b:a", "160k", str(out)])
    else:
        Path(joined).rename(out)
    return out


# ------------------------------------------------------------------ YouTube
def youtube():
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    creds = Credentials(None, refresh_token=os.environ["YT_REFRESH_TOKEN"], token_uri="https://oauth2.googleapis.com/token",
                        client_id=os.environ["YT_CLIENT_ID"], client_secret=os.environ["YT_CLIENT_SECRET"],
                        scopes=["https://www.googleapis.com/auth/youtube.upload"])
    return build("youtube", "v3", credentials=creds, cache_discovery=False)


def yt_upload(yt, path, title, description, tags, thumb=None):
    from googleapiclient.http import MediaFileUpload
    body = {"snippet": {"title": title[:100], "description": description[:4900], "tags": tags[:15], "categoryId": "27",
                        "defaultLanguage": LANG, "defaultAudioLanguage": "hi" if LANG == "hi" else "en-IN"},
            "status": {"privacyStatus": PRIVACY, "selfDeclaredMadeForKids": False,
                       "containsSyntheticMedia": os.environ.get("YT_SYNTHETIC", "1") == "1"}}
    req = yt.videos().insert(part="snippet,status", body=body, media_body=MediaFileUpload(str(path), chunksize=-1, resumable=True))
    resp = None
    while resp is None:
        _, resp = req.next_chunk()
    vid = resp["id"]
    if thumb:
        try:
            yt.thumbnails().set(videoId=vid, media_body=MediaFileUpload(thumb)).execute()
        except Exception as e:
            print("thumbnail skipped:", e)
    return vid


# ------------------------------------------------------------------ Instagram
def ig_upload(path, caption):
    g = f"https://graph.facebook.com/{IG_VER}"
    r = requests.post(f"{g}/{IG_USER}/media", data={"media_type": "REELS", "upload_type": "resumable", "caption": caption[:2100],
                                                    "share_to_feed": "true", "access_token": IG_TOKEN}, timeout=60)
    r.raise_for_status()
    cid, uri = r.json()["id"], r.json().get("uri") or f"https://rupload.facebook.com/ig-api-upload/{IG_VER}/{r.json()['id']}"
    data = Path(path).read_bytes()
    u = requests.post(uri, headers={"Authorization": f"OAuth {IG_TOKEN}", "offset": "0", "file_size": str(len(data))}, data=data, timeout=600)
    u.raise_for_status()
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


# ------------------------------------------------------------------ main
def main():
    state = json.loads(STATE.read_text()) if STATE.exists() else {"done": {}}
    posts = sorted(fetch_posts(), key=lambda p: p["date"])
    todo = [p for p in posts if str(p["id"]) not in state["done"] and (not START_AFTER or p["date"] >= START_AFTER)][:MAX_PER_RUN]
    if not todo:
        print("No new posts.")
        return
    have_yt = bool(os.environ.get("YT_REFRESH_TOKEN"))
    have_ig = bool(IG_USER and IG_TOKEN)
    if not DRY_RUN and not (have_yt or have_ig):
        print("No YouTube or Instagram secrets yet - skipping.")
        return
    yt = youtube() if (have_yt and not DRY_RUN) else None
    for p in todo:
        plan = make_plan(p)
        terms = [t["name"] for grp in p.get("_embedded", {}).get("wp:term", []) for t in grp]
        category = html.unescape(terms[0]) if terms else "Digital Marketing"
        cover = featured_image(p)
        work = Path(tempfile.mkdtemp())
        audios = [scene_audio(sc["narration"], work, f"s{i}") for i, sc in enumerate(plan["scenes"])]
        n = len(plan["scenes"])
        long_mp4 = render_video(plan, cover, category, 1920, 1080, work, work / "video.mp4", audios, list(range(n)))
        reel_mp4 = None
        if MAKE_REEL or MAKE_SHORTS:
            reel_ids = [0] + list(range(1, min(n - 1, 4))) + [n - 1]
            reel_mp4 = render_video(plan, cover, category, 1080, 1920, work, work / "reel.mp4", audios, reel_ids)
        thumb = None
        if cover is not None:
            thumb = str(work / "thumb.jpg")
            cover.resize((1280, int(1280 * cover.height / cover.width))).save(thumb, quality=90)
        link = p["link"]
        tags_h = [h if h.startswith("#") else "#" + h for h in plan.get("hashtags", [])][:10]
        hashtags = " ".join(tags_h + ["#RamaTechUltimate", "#DigitalMarketing"])
        desc = (f"{plan.get('description') or plan['excerpt']}\n\n📖 पूरी गाइड पढ़ें: {link}\n\n"
                f"Rama Tech Ultimate – Website Design & Digital Marketing Agency, New Delhi\n"
                f"🌐 {SITE}\n📞 WhatsApp: +91 93108 41710\n📩 contact@ramatechultimate.com\n\n{hashtags}")
        tags = [category, "Rama Tech Ultimate", "digital marketing hindi", "website design", "SEO", "India"] + [t.strip("#") for t in tags_h][:6]
        yt_title = plan.get("yt_title") or plan["title"]
        entry = {"title": plan["title"], "link": link}
        if DRY_RUN:
            Path("out").mkdir(exist_ok=True)
            run(["cp", str(long_mp4), f"out/{p['id']}_youtube.mp4"])
            if reel_mp4:
                run(["cp", str(reel_mp4), f"out/{p['id']}_reel.mp4"])
            print("DRY RUN made", f"{duration(long_mp4):.0f}s", reel_mp4 and f"reel {duration(reel_mp4):.0f}s", "|", yt_title)
            continue
        if yt:
            try:
                entry["video"] = yt_upload(yt, long_mp4, yt_title, desc, tags, thumb)
                print("YouTube:", entry["video"])
                if MAKE_SHORTS and reel_mp4 and duration(reel_mp4) <= 178:
                    entry["short"] = yt_upload(yt, reel_mp4, yt_title[:90] + " #Shorts", desc, tags)
            except Exception as e:
                entry["yt_error"] = str(e)[:300]
                print("YouTube error:", e)
        if have_ig and reel_mp4:
            try:
                cap = f"{plan.get('reel_caption') or plan['title']}\n\nपूरी गाइड: link in bio 👆\n\n{hashtags}"
                entry["reel"] = ig_upload(reel_mp4, cap)
                print("Instagram:", entry["reel"])
            except Exception as e:
                entry["ig_error"] = str(e)[:300]
                print("Instagram error:", e)
        state["done"][str(p["id"])] = entry
        STATE.write_text(json.dumps(state, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
