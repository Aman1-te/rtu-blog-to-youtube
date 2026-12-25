"""Rama Tech Ultimate: blog post -> narrated YouTube video (+ optional Short) -> upload.

Runs on GitHub Actions. Checks the site's latest published posts, makes a video for
each new one, uploads it to YouTube and remembers it in state.json.
"""
import asyncio, html, io, json, os, re, subprocess, sys, tempfile, textwrap
from pathlib import Path

import requests
from PIL import Image, ImageDraw, ImageFont

SITE = os.environ.get("SITE_URL", "https://ramatechultimate.com").rstrip("/")
VOICE = os.environ.get("TTS_VOICE", "en-IN-PrabhatNeural")
MAX_PER_RUN = int(os.environ.get("MAX_PER_RUN", "2"))
MAKE_SHORTS = os.environ.get("MAKE_SHORTS", "0") == "1"
PRIVACY = os.environ.get("YT_PRIVACY", "public")
DRY_RUN = os.environ.get("DRY_RUN", "0") == "1"
START_AFTER = os.environ.get("START_AFTER", "")  # ISO date; older posts are skipped
STATE = Path("state.json")
FONT_DIR = Path("/usr/share/fonts/truetype/dejavu")

NAVY, BLUE, ORANGE, WHITE, LIGHT = (11, 31, 68), (19, 84, 196), (255, 140, 26), (255, 255, 255), (226, 234, 248)
UA = {"User-Agent": "RTU-YouTube-Bot/1.0"}


def font(size, bold=False):
    name = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
    for p in (FONT_DIR / name, Path(name)):
        try:
            return ImageFont.truetype(str(p), size)
        except OSError:
            pass
    return ImageFont.load_default()


# ---------------------------------------------------------------- content
def clean(t):
    t = re.sub(r"<[^>]+>", " ", t or "")
    return re.sub(r"\s+", " ", html.unescape(t)).strip()


def fetch_posts():
    r = requests.get(f"{SITE}/wp-json/wp/v2/posts", params={"per_page": 10, "_embed": "wp:featuredmedia,wp:term"}, headers=UA, timeout=30)
    r.raise_for_status()
    return r.json()


def build_script(p):
    """Turn a post into scenes: [(heading, narration, bullets)]."""
    body = p["content"]["rendered"]
    title = clean(p["title"]["rendered"])
    excerpt = clean(p["excerpt"]["rendered"])
    parts = re.split(r"<h2[^>]*>(.*?)</h2>", body, flags=re.S)
    scenes = [(title, f"{title}. {excerpt}", [])]
    for i in range(1, len(parts) - 1, 2):
        head = clean(parts[i])
        if re.search(r"faq|frequently|conclusion", head, re.I):
            continue
        sec = parts[i + 1]
        bullets = [clean(x) for x in re.findall(r"<li[^>]*>(.*?)</li>", sec, re.S)]
        bullets = [b.split(":")[0] if len(b) > 70 and ":" in b[:60] else b for b in bullets][:5]
        subheads = [clean(x) for x in re.findall(r"<h3[^>]*>(.*?)</h3>", sec, re.S)][:5]
        paras = [clean(x) for x in re.findall(r"<p[^>]*>(.*?)</p>", sec, re.S)]
        points = bullets or subheads
        first_para = paras[0] if paras else ""
        first_sentence = re.split(r"(?<=[.!?])\s", first_para)[0] if first_para else ""
        narration = head + ". " + (first_sentence + " " if first_sentence else "")
        if points:
            narration += " ".join(pt.rstrip(".") + "." for pt in points)
        scenes.append((head, narration.strip(), points))
        if len(scenes) >= 7:
            break
    end = ("Read the full guide using the link in the description." if any(Path("assets/outro").glob("*.mp4")) else
           "Want this done for your business? Visit Rama Tech Ultimate dot com, or WhatsApp us. Read the full guide "
           "using the link in the description. Subscribe for more digital marketing tips.")
    scenes.append(("Read the full guide", end, ["Link in the description", "ramatechultimate.com"]))
    return title, excerpt, scenes


# ---------------------------------------------------------------- visuals
def featured_image(p):
    try:
        url = p["_embedded"]["wp:featuredmedia"][0]["source_url"]
        return Image.open(io.BytesIO(requests.get(url, headers=UA, timeout=30).content)).convert("RGB")
    except Exception:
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


def frame(W, H, heading, bullets, idx, total, cover=None, category=""):
    img = Image.new("RGB", (W, H), NAVY)
    d = ImageDraw.Draw(img)
    vertical = H > W
    pad = int(W * 0.07)
    # accent bars
    d.rectangle([0, 0, W, int(H * 0.012)], fill=ORANGE)
    d.rectangle([0, H - int(H * 0.075), W, H], fill=BLUE)
    d.text((pad, H - int(H * 0.055)), "RAMA TECH ULTIMATE  •  ramatechultimate.com", font=font(int(H * (0.017 if vertical else 0.03)), True), fill=WHITE)
    if idx == 0 and cover is not None:  # title slide with featured image
        if vertical:
            cw = W - 2 * pad
            ch = int(cw * cover.height / cover.width)
            c = cover.resize((cw, ch))
            img.paste(c, (pad, int(H * 0.52)))
        else:
            cw = int(W * 0.42)
            ch = int(cw * cover.height / cover.width)
            c = cover.resize((cw, ch))
            img.paste(c, (W - cw - pad // 2, (H - ch) // 2 - int(H * 0.03)))
    y = int(H * (0.08 if vertical else 0.1))
    if category:
        cf = font(int(H * (0.02 if vertical else 0.03)), True)
        tw = d.textlength(category.upper(), font=cf)
        d.rounded_rectangle([pad, y, pad + tw + 40, y + int(H * (0.04 if vertical else 0.055))], 18, fill=ORANGE)
        d.text((pad + 20, y + int(H * 0.008)), category.upper(), font=cf, fill=WHITE)
        y += int(H * (0.07 if vertical else 0.09))
    text_w = (W - 2 * pad) if (vertical or idx != 0 or cover is None) else int(W * 0.44)
    hs = int(H * (0.042 if vertical else (0.068 if idx == 0 else 0.075)))
    hf = font(hs, True)
    for line in wrap(d, heading, hf, text_w)[:5]:
        d.text((pad, y), line, font=hf, fill=WHITE)
        y += int(hs * 1.25)
    y += int(hs * 0.6)
    bf = font(int(H * (0.034 if vertical else 0.052)))
    for b in bullets:
        lines = wrap(d, b, bf, text_w - 60)[:3]
        d.ellipse([pad, y + 14, pad + 22, y + 36], fill=ORANGE)
        for ln in lines:
            d.text((pad + 45, y), ln, font=bf, fill=LIGHT)
            y += int(bf.size * 1.3)
        y += int(bf.size * 0.5)
        if y > H * 0.86:
            break
    # progress
    d.rectangle([0, H - int(H * 0.075) - 8, int(W * (idx + 1) / total), H - int(H * 0.075)], fill=ORANGE)
    return img


# ---------------------------------------------------------------- audio / video
async def tts(text, out):
    import edge_tts
    await edge_tts.Communicate(text, VOICE, rate="+5%").save(out)


def duration(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path], capture_output=True, text=True).stdout
    return float(out.strip())


def _clip(folder):
    found = sorted(Path("assets", folder).glob("*.mp4"))
    return found[0] if found else Path("assets", folder, "missing.mp4")


INTRO, OUTRO = _clip("intro"), _clip("outro")


def side_panel(W, H, lines):
    """Transparent PNG with text for the right side of a 16:9 presenter clip."""
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    x, y, tw = int(W * 0.47), int(H * 0.2), int(W * 0.47)
    d.rectangle([x - 30, y - 20, x - 22, int(H * 0.75)], fill=ORANGE)
    for text, size, bold, col in lines:
        f = font(int(H * size), bold)
        for ln in wrap(d, text, f, tw)[:4]:
            d.text((x, y), ln, font=f, fill=col)
            y += int(f.size * 1.25)
        y += int(H * 0.03)
    return img


def presenter(src, W, H, workdir, name, lines):
    """Fit a vertical selfie clip into W x H. 16:9 gets a blurred backdrop and text on the right."""
    out = str(workdir / f"{name}_{W}.mp4")
    if H > W:
        vf = f"[0:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},fps=30,format=yuv420p[v]"
        inputs = ["-i", str(src)]
    else:
        png = workdir / f"{name}_panel.png"
        side_panel(W, H, lines).save(png)
        vf = (f"[0:v]split[a][b];[a]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},boxblur=30:2,"
              f"colorchannelmixer=rr=0.45:gg=0.45:bb=0.55[bg];[b]scale=-2:{H}[fg];"
              f"[bg][fg]overlay=x={int(W*0.08)}:y=0[m];[m][1:v]overlay=0:0,fps=30,format=yuv420p[v]")
        inputs = ["-i", str(src), "-loop", "1", "-i", str(png)]
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *inputs, "-filter_complex", vf + ";[0:a]loudnorm=I=-16:TP=-1.5,aresample=44100[a]",
                    "-map", "[v]", "-map", "[a]", "-t", f"{duration(str(src)):.2f}", "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
                    "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2", "-r", "30", out], check=True)
    return out


def render(scenes, cover, category, W, H, workdir, out):
    clips = []
    if INTRO.exists():
        clips.append(presenter(INTRO, W, H, workdir, "intro", [
            ("AMAN SAHU", 0.045, True, ORANGE), ("Founder, Rama Tech Ultimate", 0.035, False, LIGHT),
            ("Today's topic:", 0.035, False, LIGHT), (scenes[0][0], 0.06, True, WHITE)]))
    for i, (head, narr, bullets) in enumerate(scenes):
        a = str(workdir / f"a{i}.mp3")
        asyncio.run(tts(narr, a))
        png = workdir / f"f{W}_{i}.png"
        frame(W, H, head, bullets, i, len(scenes), cover, category if i == 0 else "").save(png)
        c = str(workdir / f"c{W}_{i}.mp4")
        dur = duration(a) + 0.6
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-loop", "1", "-framerate", "30", "-i", str(png), "-i", a,
                        "-filter_complex", f"[0]scale={W}:{H},zoompan=z='min(zoom+0.0004,1.06)':d=1:s={W}x{H}:fps=30,format=yuv420p[v];[1]apad[a]",
                        "-map", "[v]", "-map", "[a]", "-t", f"{dur:.2f}", "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
                        "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2", "-r", "30", c], check=True)
        clips.append(c)
    if OUTRO.exists():
        clips.append(presenter(OUTRO, W, H, workdir, "outro", [
            ("Need a website or more leads?", 0.055, True, WHITE), ("ramatechultimate.com", 0.042, True, ORANGE),
            ("WhatsApp: +91 93108 41710", 0.038, False, LIGHT), ("Subscribe for weekly tips", 0.035, False, LIGHT)]))
    lst = workdir / f"list{W}.txt"
    lst.write_text("".join(f"file '{c}'\n" for c in clips))
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", out], check=True)
    return out


# ---------------------------------------------------------------- youtube
def youtube():
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    creds = Credentials(None, refresh_token=os.environ["YT_REFRESH_TOKEN"], token_uri="https://oauth2.googleapis.com/token",
                        client_id=os.environ["YT_CLIENT_ID"], client_secret=os.environ["YT_CLIENT_SECRET"],
                        scopes=["https://www.googleapis.com/auth/youtube.upload"])
    return build("youtube", "v3", credentials=creds, cache_discovery=False)


def upload(yt, path, title, description, tags, thumb=None):
    from googleapiclient.http import MediaFileUpload
    body = {"snippet": {"title": title[:100], "description": description[:4900], "tags": tags[:15], "categoryId": "27",
                        "defaultLanguage": "en", "defaultAudioLanguage": "en-IN"},
            "status": {"privacyStatus": PRIVACY, "selfDeclaredMadeForKids": False, "containsSyntheticMedia": os.environ.get("YT_SYNTHETIC", "1") == "1"}}
    req = yt.videos().insert(part="snippet,status", body=body, media_body=MediaFileUpload(path, chunksize=-1, resumable=True))
    resp = None
    while resp is None:
        _, resp = req.next_chunk()
    vid = resp["id"]
    if thumb:
        try:
            yt.thumbnails().set(videoId=vid, media_body=MediaFileUpload(thumb)).execute()
        except Exception as e:  # needs a verified channel
            print("thumbnail skipped:", e)
    return vid


# ---------------------------------------------------------------- main
def main():
    state = json.loads(STATE.read_text()) if STATE.exists() else {"done": {}}
    posts = sorted(fetch_posts(), key=lambda p: p["date"])
    todo = [p for p in posts if str(p["id"]) not in state["done"] and (not START_AFTER or p["date"] >= START_AFTER)][:MAX_PER_RUN]
    if not todo:
        print("No new posts.")
        return
    if not DRY_RUN and not os.environ.get("YT_REFRESH_TOKEN"):
        print("YouTube secrets not set yet - skipping upload.")
        return
    yt = None if DRY_RUN else youtube()
    for p in todo:
        title, excerpt, scenes = build_script(p)
        link = p["link"]
        terms = [t["name"] for grp in p.get("_embedded", {}).get("wp:term", []) for t in grp]
        category = html.unescape(terms[0]) if terms else "Digital Marketing"
        cover = featured_image(p)
        work = Path(tempfile.mkdtemp())
        long_mp4 = render(scenes, cover, category, 1920, 1080, work, str(work / "video.mp4"))
        thumb = None
        if cover is not None:
            thumb = str(work / "thumb.jpg")
            cover.resize((1280, int(1280 * cover.height / cover.width))).save(thumb, quality=90)
        desc = (f"{excerpt}\n\n📖 Read the full guide: {link}\n\n"
                f"Rama Tech Ultimate – Website Design & Digital Marketing Agency, New Delhi\n"
                f"🌐 {SITE}\n📞 WhatsApp: +91 93108 41710\n📩 contact@ramatechultimate.com\n\n"
                f"#{category.replace(' ', '')} #DigitalMarketing #RamaTechUltimate")
        tags = [category, "Rama Tech Ultimate", "digital marketing", "website design", "SEO", "India"] + title.split(":")[0].split()[:6]
        entry = {"title": title, "link": link}
        if DRY_RUN:
            Path("out").mkdir(exist_ok=True)
            subprocess.run(["cp", long_mp4, f"out/{p['id']}.mp4"], check=True)
            entry["file"] = long_mp4
            print("DRY RUN made", long_mp4, f"{duration(long_mp4):.0f}s")
        else:
            entry["video"] = upload(yt, long_mp4, title, desc, tags, thumb)
            print("Uploaded", title, entry["video"])
            if MAKE_SHORTS:
                short_scenes = [scenes[0]] + scenes[1:3] + [scenes[-1]]
                short_mp4 = render(short_scenes, cover, category, 1080, 1920, work, str(work / "short.mp4"))
                if duration(short_mp4) <= 178:
                    entry["short"] = upload(yt, short_mp4, (title[:90] + " #Shorts"), desc, tags)
        state["done"][str(p["id"])] = entry
        STATE.write_text(json.dumps(state, indent=1))


if __name__ == "__main__":
    main()
