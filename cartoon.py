"""Cartoon-style Reels for Rama Tech Ultimate (v2, detailed).

A story (from Gemini) becomes a 9:16 animated cartoon with original characters drawn in code:
shopkeeper, uncle, customer, aunty, expert, student, thief, police, and cute objects with faces
(website, phone, laptop). Detailed Indian settings (kirana shop, street, office, home, market),
speech bubbles, a headline per scene, mood effects, whip transitions, voice + music.

mode "drawn" (default) needs no outside service; mode "ai" tries an AI picture per scene and
falls back to drawn.
"""
import io, math, os, random, subprocess, urllib.parse
from pathlib import Path

import cairocffi as cairo
from PIL import Image, ImageDraw, ImageFont

W, H, FPS = 1080, 1920, 30
INK = (0.12, 0.09, 0.07)
FONT_DIR = Path(os.environ.get("CARTOON_FONT_DIR", "assets/fonts"))
SYS_FONTS = ["/usr/share/fonts/truetype/google-fonts", "/usr/share/fonts/truetype/noto", "/usr/share/fonts/truetype/dejavu"]
GROUND = 1660          # where feet stand
TRANS = 0.28           # whip transition length


def hexc(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))


def darker(col, f=0.78):
    return tuple(v * f for v in col)


def pil_font(size, weight="Bold"):
    for d in [FONT_DIR] + [Path(p) for p in SYS_FONTS]:
        for n in (f"Poppins-{weight}.ttf", "Poppins-Bold.ttf", "NotoSans-Bold.ttf", "DejaVuSans-Bold.ttf"):
            p = Path(d) / n
            if p.exists():
                return ImageFont.truetype(str(p), size)
    return ImageFont.load_default()


def to_surface(im):
    """PIL RGBA image -> cairo surface (premultiplied BGRA)."""
    import numpy as np
    a = np.asarray(im.convert("RGBA"), dtype=np.uint16)
    al = a[..., 3:4]
    rgb = (a[..., :3] * al // 255).astype(np.uint8)
    out = np.ascontiguousarray(np.dstack([rgb[..., 2], rgb[..., 1], rgb[..., 0], a[..., 3].astype(np.uint8)]))
    data = bytearray(out.tobytes())
    return cairo.ImageSurface.create_for_data(data, cairo.FORMAT_ARGB32, im.width, im.height, im.width * 4)


# ------------------------------------------------------------------ cairo helpers
def rrect(c, x, y, w, h, r):
    if h < 0:
        y, h = y + h, -h
    r = max(0.1, min(r, w / 2, h / 2))
    c.new_sub_path()
    c.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    c.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    c.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    c.arc(x + r, y + r, r, math.pi, 1.5 * math.pi)
    c.close_path()


def ellipse(c, x, y, rx, ry):
    c.save()
    c.translate(x, y)
    c.scale(max(rx, 0.1), max(ry, 0.1))
    c.new_sub_path()
    c.arc(0, 0, 1, 0, 2 * math.pi)
    c.restore()


def paint(c, col, lw=6, shade=None, alpha=1.0):
    """Fill the current path, optional cel-shade on the right part, then ink outline."""
    path = c.copy_path()
    c.set_source_rgba(*col, alpha)
    c.fill_preserve()
    if shade:
        x1, y1, x2, y2 = c.fill_extents()
        c.save()
        c.clip()
        c.set_source_rgba(0, 0, 0, 0.13)
        c.rectangle(x1 + (x2 - x1) * shade, y1 - 5, (x2 - x1), (y2 - y1) + 10)
        c.fill()
        c.restore()
        c.append_path(path)
    if lw:
        c.set_source_rgb(*INK)
        c.set_line_width(lw)
        c.set_line_join(cairo.LINE_JOIN_ROUND)
        c.set_line_cap(cairo.LINE_CAP_ROUND)
        c.stroke()
    else:
        c.new_path()


def line(c, pts, lw=6, col=INK):
    c.set_source_rgb(*col)
    c.set_line_width(lw)
    c.set_line_cap(cairo.LINE_CAP_ROUND)
    c.set_line_join(cairo.LINE_JOIN_ROUND)
    c.move_to(*pts[0])
    for p in pts[1:]:
        c.line_to(*p)
    c.stroke()


# ------------------------------------------------------------------ backgrounds (drawn once per scene)
SHOP_NAMES = ["Sharma General Store", "Gupta Kirana", "Verma Traders", "Agarwal Store", "Singh Super Mart",
              "Bansal Kirana Bhandar", "Jain Departmental", "Yadav General Store"]
OFFICE_NAMES = ["Digital Seva", "Rama Tech Ultimate", "Web Solutions"]


def _text_on(c, text, x, y, w, h, size, fg="#FFFFFF", bold="ExtraBold"):
    im = Image.new("RGBA", (int(w), int(h)), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    fnt = pil_font(size, bold)
    while d.textlength(text, font=fnt) > w - 20 and size > 18:
        size -= 2
        fnt = pil_font(size, bold)
    tw = d.textlength(text, font=fnt)
    d.text(((w - tw) / 2, (h - size * 1.25) / 2), text, font=fnt, fill=fg)
    c.set_source_surface(to_surface(im), x, y)
    c.paint()


def bg_shop(c, rnd):
    wall = hexc(rnd.choice(["#F4A259", "#F6BD60", "#E9C46A", "#F28482"]))
    c.set_source_rgb(*wall)
    c.paint()
    # wall texture: vertical planks
    c.set_source_rgba(0, 0, 0, 0.05)
    for x in range(0, W, 90):
        c.rectangle(x, 0, 45, H)
    c.fill()
    # signboard
    rrect(c, 60, 250, W - 120, 150, 20)
    paint(c, hexc(rnd.choice(["#2A9D8F", "#264653", "#D62828", "#3A0CA3"])), 8)
    _text_on(c, rnd.choice(SHOP_NAMES), 80, 262, W - 160, 126, 64, "#FFD166")
    for bx in (140, W - 140):
        line(c, [(bx, 250), (bx, 190)], 6)
    # shelves with products
    for y in (600, 800, 1000):
        rrect(c, 50, y, W - 100, 26, 6)
        paint(c, hexc("#8D5524"), 5, shade=0.0)
        x = 80
        while x < W - 140:
            kind = rnd.random()
            w = rnd.choice((58, 66, 74))
            h = rnd.choice((96, 116, 136))
            col = hexc(rnd.choice(["#FFB703", "#219EBC", "#FB8500", "#8ECAE6", "#E63946", "#90BE6D", "#F72585", "#4CC9F0"]))
            if kind < 0.45:   # jar
                rrect(c, x, y - h, w, h, 16)
                paint(c, col, 4, shade=0.65)
                rrect(c, x + 6, y - h - 18, w - 12, 20, 6)
                paint(c, hexc("#6D4C41"), 4)
                rrect(c, x + 10, y - h * 0.62, w - 20, h * 0.3, 4)
                paint(c, (1, 1, 1), 0, alpha=0.85)
            elif kind < 0.8:  # box
                rrect(c, x, y - h + 20, w + 10, h - 20, 4)
                paint(c, col, 4, shade=0.7)
                line(c, [(x + 10, y - h + 50), (x + w, y - h + 50)], 4, (1, 1, 1))
            else:             # bottle
                c.move_to(x + w * 0.35, y - h - 10)
                c.line_to(x + w * 0.65, y - h - 10)
                c.line_to(x + w * 0.65, y - h + 20)
                c.line_to(x + w, y - h + 40)
                c.line_to(x + w, y)
                c.line_to(x, y)
                c.line_to(x, y - h + 40)
                c.line_to(x + w * 0.35, y - h + 20)
                c.close_path()
                paint(c, col, 4, shade=0.65)
            x += w + rnd.choice((12, 18, 24))
    # hanging packet strips
    for hx in (120, 940):
        line(c, [(hx, 420), (hx, 560)], 4)
        for k in range(3):
            rrect(c, hx - 28, 440 + k * 44, 56, 38, 8)
            paint(c, hexc(rnd.choice(["#FF006E", "#FFBE0B", "#3A86FF", "#8338EC"])), 3)
    # counter in front (lower part)
    rrect(c, -20, 1330, W + 40, 90, 10)
    paint(c, hexc("#A0522D"), 7, shade=0.0)
    c.rectangle(-20, 1410, W + 40, 300)
    paint(c, hexc("#8D5524"), 7)
    for x in range(40, W, 200):
        rrect(c, x, 1440, 150, 180, 12)
        paint(c, hexc("#7B4A22"), 5)
    # weighing scale on the counter
    rrect(c, 820, 1270, 170, 60, 12)
    paint(c, hexc("#ADB5BD"), 5, shade=0.6)
    ellipse(c, 905, 1250, 90, 22)
    paint(c, hexc("#CED4DA"), 5)
    # bulb
    line(c, [(W / 2, 0), (W / 2, 470)], 4)
    ellipse(c, W / 2, 500, 36, 42)
    paint(c, hexc("#FFE066"), 4)
    c.set_source_rgba(1, 0.95, 0.6, 0.18)
    ellipse(c, W / 2, 520, 260, 200)
    c.fill()


def bg_street(c, rnd, market=False):
    sky = c.get_target()
    grad = cairo.LinearGradient(0, 0, 0, 1100)
    grad.add_color_stop_rgb(0, *hexc("#74C0FC"))
    grad.add_color_stop_rgb(1, *hexc("#D0EBFF"))
    c.set_source(grad)
    c.paint()
    ellipse(c, 870, 330, 90, 90)
    paint(c, hexc("#FFD43B"), 5)
    for cx, cy in ((220, 300), (560, 220)):
        for dx, r in ((-50, 45), (0, 60), (55, 45)):
            ellipse(c, cx + dx, cy, r, r * 0.8)
            paint(c, (1, 1, 1), 0)
    # row of shops
    x = -30
    while x < W:
        w = rnd.randint(230, 300)
        h = rnd.randint(620, 780)
        top = 1350 - h
        col = hexc(rnd.choice(["#F4A261", "#E9C46A", "#2A9D8F", "#E76F51", "#F28482", "#84A59D", "#B5838D"]))
        c.rectangle(x, top, w, h)
        paint(c, col, 6, shade=0.82)
        # windows
        for wy in range(top + 50, top + h - 420, 120):
            for wx in range(x + 30, x + w - 70, 90):
                rrect(c, wx, wy, 60, 74, 6)
                paint(c, hexc("#FFF3BF"), 4)
                line(c, [(wx + 30, wy), (wx + 30, wy + 74)], 3)
        # shop front: awning + board + shutter
        aw = hexc(rnd.choice(["#E63946", "#1D3557", "#2B9348", "#FF8500"]))
        for k in range(int(w / 50) + 1):
            c.move_to(x + k * 50, 1350 - 360)
            c.line_to(x + k * 50 + 50, 1350 - 360)
            c.line_to(x + k * 50 + 50, 1350 - 300)
            c.curve_to(x + k * 50 + 35, 1350 - 280, x + k * 50 + 15, 1350 - 280, x + k * 50, 1350 - 300)
            c.close_path()
            paint(c, aw if k % 2 == 0 else (1, 1, 1), 4)
        rrect(c, x + 20, 1350 - 440, w - 40, 70, 8)
        paint(c, hexc("#FFFFFF"), 5)
        _text_on(c, rnd.choice(["Mobile Shop", "Tailor", "Sweets", "Chai", "Medical", "Kirana", "Bakery", "Cyber Cafe"]),
                 x + 24, 1350 - 436, w - 48, 62, 38, "#1D3557")
        rrect(c, x + 30, 1350 - 280, w - 60, 280, 6)
        paint(c, hexc("#ADB5BD"), 5)
        for sy in range(1350 - 260, 1350, 26):
            line(c, [(x + 36, sy), (x + w - 36, sy)], 2, darker(hexc("#ADB5BD"), 0.8))
        x += w - 6
    # bunting
    line(c, [(0, 560), (W, 560)], 3)
    for i in range(13):
        bx = i * 85
        c.move_to(bx, 560)
        c.line_to(bx + 60, 560)
        c.line_to(bx + 30, 620)
        c.close_path()
        paint(c, hexc(["#E63946", "#FFB703", "#2A9D8F", "#8338EC"][i % 4]), 3)
    # lamp post
    rrect(c, 60, 700, 22, 660, 8)
    paint(c, hexc("#495057"), 5)
    rrect(c, 30, 660, 90, 50, 14)
    paint(c, hexc("#FFE066"), 5)
    if market:
        for i, col in enumerate(("#E63946", "#FFB703", "#2A9D8F")):
            tx = 40 + i * 350
            c.move_to(tx, 1250)
            c.line_to(tx + 165, 1130)
            c.line_to(tx + 330, 1250)
            c.close_path()
            paint(c, hexc(col), 5)
            rrect(c, tx + 20, 1250, 290, 110, 10)
            paint(c, hexc("#A0522D"), 5)
            for k in range(7):
                ellipse(c, tx + 50 + k * 38, 1240, 20, 18)
                paint(c, hexc(rnd.choice(["#F77F00", "#D62828", "#80B918", "#FCBF49"])), 3)
    # road / ground
    c.rectangle(0, 1350, W, H - 1350)
    paint(c, hexc("#CED4DA"), 6)
    c.rectangle(0, 1350, W, 30)
    paint(c, hexc("#ADB5BD"), 5)


def bg_office(c, rnd):
    c.set_source_rgb(*hexc("#DDEFF7"))
    c.paint()
    c.rectangle(0, 0, W, 240)
    paint(c, hexc("#C5E4F1"), 0)
    # big window with city
    rrect(c, 90, 380, 560, 520, 18)
    paint(c, hexc("#A5D8FF"), 8)
    for bx, bh, col in ((120, 300, "#74C0FC"), (210, 400, "#4DABF7"), (320, 260, "#74C0FC"), (420, 360, "#339AF0"), (530, 220, "#74C0FC")):
        c.rectangle(bx, 900 - bh, 90, bh - 8)
        paint(c, hexc(col), 3)
        for wy in range(900 - bh + 20, 880, 40):
            c.rectangle(bx + 15, wy, 20, 20)
            c.rectangle(bx + 50, wy, 20, 20)
        c.set_source_rgba(1, 1, 1, 0.6)
        c.fill()
    line(c, [(370, 380), (370, 900)], 8)
    line(c, [(90, 640), (650, 640)], 8)
    # wall clock
    ellipse(c, 850, 470, 80, 80)
    paint(c, (1, 1, 1), 7)
    line(c, [(850, 470), (850, 415)], 6)
    line(c, [(850, 470), (890, 490)], 6)
    # company poster
    rrect(c, 740, 620, 240, 300, 12)
    paint(c, hexc("#FFFFFF"), 6)
    _text_on(c, rnd.choice(OFFICE_NAMES), 750, 640, 220, 60, 30, "#1D3557")
    for k in range(3):
        rrect(c, 770, 730 + k * 55, 180 - k * 40, 26, 8)
        paint(c, hexc(["#4361EE", "#F72585", "#4CC9F0"][k]), 0)
    # desk
    rrect(c, -20, 1260, W + 40, 60, 10)
    paint(c, hexc("#B08968"), 7, shade=0.0)
    c.rectangle(-20, 1320, W + 40, 60)
    paint(c, hexc("#9C6644"), 7)
    # monitor on desk
    rrect(c, 380, 1040, 300, 190, 14)
    paint(c, hexc("#343A40"), 7)
    rrect(c, 398, 1058, 264, 154, 8)
    paint(c, hexc("#4CC9F0"), 0)
    rrect(c, 505, 1230, 50, 32, 4)
    paint(c, hexc("#495057"), 5)
    # plant
    rrect(c, 880, 1130, 120, 130, 16)
    paint(c, hexc("#E76F51"), 6, shade=0.6)
    for k in range(6):
        ang = -math.pi / 2 + (k - 2.5) * 0.42
        ellipse(c, 940 + 100 * math.cos(ang), 1110 + 100 * math.sin(ang), 34, 62)
        paint(c, hexc("#52B788"), 4)
    c.rectangle(0, 1380, W, H - 1380)
    paint(c, hexc("#8D99AE"), 6)


def bg_home(c, rnd):
    c.set_source_rgb(*hexc(rnd.choice(["#FFD6A5", "#FDE2E4", "#E2ECE9"])))
    c.paint()
    # wallpaper dots
    c.set_source_rgba(1, 1, 1, 0.35)
    for y in range(40, 1300, 90):
        for x in range(40 + (y // 90 % 2) * 45, W, 90):
            ellipse(c, x, y, 8, 8)
    c.fill()
    # window with curtains
    rrect(c, 300, 360, 480, 440, 20)
    paint(c, hexc("#CAF0F8"), 8)
    ellipse(c, 640, 470, 50, 50)
    paint(c, hexc("#FFD43B"), 4)
    for side in (0, 1):
        x0 = 270 if side == 0 else 650
        c.move_to(x0, 340)
        c.curve_to(x0 + 80, 500, x0 + 20, 700, x0 + 90, 830)
        c.line_to(x0 + 160, 830)
        c.curve_to(x0 + 120, 650, x0 + 160, 480, x0 + 160, 340)
        c.close_path()
        paint(c, hexc("#FF8FA3"), 6, shade=0.6)
    rrect(c, 240, 320, 600, 30, 10)
    paint(c, hexc("#8D5524"), 6)
    # photo frames
    for fx, fy in ((80, 420), (900, 460)):
        rrect(c, fx, fy, 110, 140, 8)
        paint(c, hexc("#F4A261"), 6)
        rrect(c, fx + 14, fy + 14, 82, 112, 4)
        paint(c, hexc("#A8DADC"), 3)
    # sofa
    rrect(c, 40, 1050, W - 80, 220, 40)
    paint(c, hexc("#6A4C93"), 7, shade=0.8)
    for k in range(3):
        rrect(c, 90 + k * 310, 1100, 280, 130, 30)
        paint(c, hexc("#8B5FBF"), 5)
    rrect(c, 20, 1120, 90, 220, 30)
    paint(c, hexc("#6A4C93"), 7)
    rrect(c, W - 110, 1120, 90, 220, 30)
    paint(c, hexc("#6A4C93"), 7)
    # floor + rug
    c.rectangle(0, 1340, W, H - 1340)
    paint(c, hexc("#C08552"), 6)
    ellipse(c, W / 2, 1620, 480, 120)
    paint(c, hexc("#E63946"), 5)
    ellipse(c, W / 2, 1620, 380, 80)
    paint(c, hexc("#FFB703"), 4)


def draw_background(c, setting, seed):
    rnd = random.Random(seed)
    c.save()
    if setting == "street":
        bg_street(c, rnd)
    elif setting == "market":
        bg_street(c, rnd, market=True)
    elif setting == "office":
        bg_office(c, rnd)
    elif setting == "home":
        bg_home(c, rnd)
    else:
        bg_shop(c, rnd)
    c.restore()
    # soft vignette for depth
    g = cairo.RadialGradient(W / 2, H * 0.55, 300, W / 2, H * 0.55, 1250)
    g.add_color_stop_rgba(0, 0, 0, 0, 0)
    g.add_color_stop_rgba(1, 0, 0, 0, 0.28)
    c.set_source(g)
    c.paint()


# ------------------------------------------------------------------ characters
CAST = {
    "shopkeeper": dict(skin="#E0AC69", shirt="#F8F9FA", pants="#495057", hair="#DEE2E6", bald=True, mustache=True,
                       glasses=True, apron="#2A9D8F", kurta=True),
    "uncle": dict(skin="#C68642", shirt="#F77F00", pants="#343A40", hair="#212529", mustache=True, kurta=True,
                  tilak=True),
    "customer": dict(skin="#F1C27D", shirt="#3A86FF", pants="#1D3557", hair="#212529", style="spiky", collar=True),
    "aunty": dict(skin="#E0AC69", shirt="#D00000", pants="#FFBA08", hair="#212529", bun=True, bindi=True, saree="#FFBA08",
                  bangles=True),
    "expert": dict(skin="#C68642", shirt="#F8F9FA", pants="#1D3557", hair="#111111", glasses=True, tie="#E63946",
                   blazer="#1D3557", style="side"),
    "student": dict(skin="#F1C27D", shirt="#8338EC", pants="#495057", hair="#3D2B1F", backpack=True, style="messy"),
    "thief": dict(skin="#E0AC69", shirt="stripes", pants="#212529", hair="#212529", mask=True, beanie="#212529",
                  bag=True),
    "police": dict(skin="#C68642", shirt="#C9A227", pants="#8D6E63", hair="#212529", mustache=True, cap="#8D6E63",
                   police=True),
}
OBJECTS = ("website", "phone", "laptop")
ALIASES = {"owner": "shopkeeper", "dukaandar": "shopkeeper", "man": "customer", "boy": "student", "woman": "aunty",
           "lady": "aunty", "agency": "expert", "developer": "expert", "hacker": "thief", "chor": "thief",
           "browser": "website", "site": "website", "mobile": "phone", "computer": "laptop", "doctor": "uncle",
           "teacher": "expert", "seller": "shopkeeper", "buyer": "customer", "girl": "aunty"}


def norm_char(name):
    n = (name or "").strip().lower()
    n = ALIASES.get(n, n)
    return n if (n in CAST or n in OBJECTS) else ("website" if "web" in n else "customer")


def draw_eyes_mouth(c, x, y, s, mood, talk, blink, look=0.0):
    ey = y - 6 * s
    for dx in (-42, 42):
        ex = x + dx * s
        if blink:
            line(c, [(ex - 18 * s, ey + 2 * s), (ex, ey + 8 * s), (ex + 18 * s, ey + 2 * s)], 5 * s)
        else:
            ry = (30 if mood == "shocked" else 26) * s
            ellipse(c, ex, ey, 22 * s, ry)
            paint(c, (1, 1, 1), 4.5 * s)
            px = ex + look * 7 * s
            ellipse(c, px, ey + 4 * s, 12 * s, 14 * s)
            c.set_source_rgb(*hexc("#3D2B1F"))
            c.fill()
            ellipse(c, px, ey + 5 * s, 7 * s, 8 * s)
            c.set_source_rgb(*INK)
            c.fill()
            ellipse(c, px + 4 * s, ey - 1 * s, 4 * s, 4 * s)
            c.set_source_rgb(1, 1, 1)
            c.fill()
            if mood in ("sad", "worried", "angry"):  # heavy eyelid
                c.save()
                ellipse(c, ex, ey, 22 * s, ry)
                c.clip()
                c.set_source_rgba(*INK, 0.85)
                if mood == "angry":
                    c.move_to(ex - 30 * s * (1 if dx < 0 else -1), ey - 34 * s)
                    c.line_to(ex + 30 * s * (1 if dx < 0 else -1), ey - 8 * s)
                    c.line_to(ex + 30 * s * (1 if dx < 0 else -1), ey - 40 * s)
                else:
                    c.move_to(ex - 30 * s * (1 if dx < 0 else -1), ey - 10 * s)
                    c.line_to(ex + 30 * s * (1 if dx < 0 else -1), ey - 30 * s)
                    c.line_to(ex + 30 * s * (1 if dx < 0 else -1), ey - 40 * s)
                    c.line_to(ex - 30 * s * (1 if dx < 0 else -1), ey - 40 * s)
                c.close_path()
                c.fill()
                c.restore()
        # brows
        side = -1 if dx < 0 else 1
        by = ey - 44 * s
        if mood == "angry":
            pts = [(ex - side * 22 * s, by - 8 * s), (ex + side * 20 * s, by + 10 * s)]
        elif mood in ("sad", "worried"):
            pts = [(ex - side * 22 * s, by + 8 * s), (ex + side * 20 * s, by - 8 * s)]
        elif mood == "shocked":
            pts = [(ex - 20 * s, by - 10 * s), (ex, by - 20 * s), (ex + 20 * s, by - 10 * s)]
        else:
            pts = [(ex - 20 * s, by), (ex, by - 8 * s), (ex + 20 * s, by)]
        line(c, pts, 8 * s)
    # nose
    c.set_source_rgba(*INK, 0.7)
    c.set_line_width(4.5 * s)
    c.move_to(x - 4 * s, y + 14 * s)
    c.curve_to(x + 10 * s, y + 24 * s, x + 8 * s, y + 34 * s, x - 6 * s, y + 34 * s)
    c.stroke()
    my = y + 62 * s
    if talk:
        ellipse(c, x, my, 26 * s, 20 * s)
        paint(c, hexc("#6A040F"), 5 * s)
        ellipse(c, x, my + 10 * s, 14 * s, 7 * s)
        c.set_source_rgb(*hexc("#F28482"))
        c.fill()
        rrect(c, x - 16 * s, my - 18 * s, 32 * s, 9 * s, 3 * s)
        c.set_source_rgb(1, 1, 1)
        c.fill()
    elif mood == "shocked":
        ellipse(c, x, my, 15 * s, 22 * s)
        paint(c, hexc("#6A040F"), 5 * s)
    elif mood in ("sad", "worried"):
        line(c, [(x - 26 * s, my + 10 * s), (x, my - 4 * s), (x + 26 * s, my + 10 * s)], 6 * s)
    elif mood == "angry":
        rrect(c, x - 30 * s, my - 10 * s, 60 * s, 22 * s, 8 * s)
        paint(c, (1, 1, 1), 5 * s)
        line(c, [(x - 30 * s, my + 1 * s), (x + 30 * s, my + 1 * s)], 3 * s)
    else:
        c.move_to(x - 34 * s, my - 8 * s)
        c.curve_to(x - 14 * s, my + 24 * s, x + 14 * s, my + 24 * s, x + 34 * s, my - 8 * s)
        c.close_path()
        paint(c, hexc("#6A040F"), 5 * s)
        c.save()
        c.move_to(x - 34 * s, my - 8 * s)
        c.curve_to(x - 14 * s, my + 24 * s, x + 14 * s, my + 24 * s, x + 34 * s, my - 8 * s)
        c.close_path()
        c.clip()
        c.rectangle(x - 40 * s, my - 10 * s, 80 * s, 10 * s)
        c.set_source_rgb(1, 1, 1)
        c.fill()
        c.restore()
    if mood in ("happy",) or talk:
        for dx in (-70, 70):
            ellipse(c, x + dx * s, y + 34 * s, 16 * s, 9 * s)
            c.set_source_rgba(*hexc("#FF758F"), 0.45)
            c.fill()


def mood_fx(c, x, top, mood, t):
    """Little comic effects above a character's head."""
    if mood == "angry":
        for k in range(3):
            ph = (t * 1.6 + k / 3) % 1
            ellipse(c, x - 60 + k * 60, top - 30 - ph * 90, 22 + ph * 20, 18 + ph * 14)
            c.set_source_rgba(0.85, 0.85, 0.85, 1 - ph)
            c.fill()
        for k in range(2):
            ang = -0.6 + k * 1.2
            c.save()
            c.translate(x + 120 * math.cos(ang - 1.57), top + 30)
            c.set_source_rgb(*hexc("#E63946"))
            c.set_line_width(9)
            for dx, dy in ((-14, -14), (14, -14), (-14, 14), (14, 14)):
                c.move_to(dx * 0.3, dy * 0.3)
                c.line_to(dx, dy)
            c.stroke()
            c.restore()
    elif mood == "shocked":
        for k, dx in enumerate((-70, 0, 70)):
            c.save()
            c.translate(x + dx, top - 40 - 8 * math.sin(t * 12 + k))
            c.rotate((k - 1) * 0.3)
            rrect(c, -9, -60, 18, 46, 9)
            paint(c, hexc("#FFD60A"), 4)
            ellipse(c, 0, 0, 10, 10)
            paint(c, hexc("#FFD60A"), 4)
            c.restore()
    elif mood in ("sad", "worried"):
        yy = top + 80 + (t * 80) % 50
        c.move_to(x + 125, yy - 30)
        c.curve_to(x + 150, yy, x + 140, yy + 22, x + 125, yy + 22)
        c.curve_to(x + 110, yy + 22, x + 100, yy, x + 125, yy - 30)
        c.close_path()
        paint(c, hexc("#74C0FC"), 4)
    elif mood == "happy":
        for k in range(3):
            ph = (t * 1.2 + k * 0.33) % 1
            sx, sy = x - 130 + k * 130, top - 20 - 30 * math.sin(ph * math.pi)
            r = 16 * math.sin(ph * math.pi) + 4
            c.save()
            c.translate(sx, sy)
            c.move_to(0, -r * 2)
            for a in range(1, 8):
                rr = r * 2 if a % 2 == 0 else r * 0.7
                ang = -math.pi / 2 + a * math.pi / 4
                c.line_to(rr * math.cos(ang), rr * math.sin(ang))
            c.close_path()
            paint(c, hexc("#FFD60A"), 3)
            c.restore()


def hand(c, x, y, r, skin, s=1.0):
    ellipse(c, x, y, r, r * 0.95)
    paint(c, hexc(skin), 5 * s)
    ellipse(c, x - r * 0.75, y - r * 0.35, r * 0.38, r * 0.5)
    paint(c, hexc(skin), 4 * s)


def draw_person(c, kind, x, base, s, mood, talk, blink, t, gesture, flip):
    p = CAST.get(kind, CAST["customer"])
    skin = p["skin"]
    c.save()
    c.translate(x, base)
    breathe = 1 + 0.012 * math.sin(t * 2.4)
    c.scale(s * (-1 if flip else 1), s * breathe)
    shirt = p["shirt"]
    shirt_col = (1, 1, 1) if shirt == "stripes" else hexc(shirt)
    # shadow
    ellipse(c, 0, 0, 170, 28)
    c.set_source_rgba(0, 0, 0, 0.22)
    c.fill()
    # legs + shoes
    for lx in (-58, 18):
        rrect(c, lx, -240, 50, 225, 18)
        paint(c, hexc(p["pants"]), 6, shade=0.6)
        ellipse(c, lx + 30, -12, 48, 22)
        paint(c, hexc("#3D2B1F" if kind != "police" else "#212529"), 5)
    # torso
    top = -560
    if p.get("kurta") or kind == "aunty":
        c.move_to(-118, top + 40)
        c.curve_to(-130, top + 200, -150, top + 330, -140, top + 380)
        c.line_to(140, top + 380)
        c.curve_to(150, top + 330, 130, top + 200, 118, top + 40)
        c.curve_to(80, top, -80, top, -118, top + 40)
        c.close_path()
        paint(c, shirt_col, 6, shade=0.62)
    else:
        rrect(c, -125, top, 250, 360, 70)
        if shirt == "stripes":
            paint(c, shirt_col, 6)
            c.save()
            rrect(c, -125, top, 250, 360, 70)
            c.clip()
            c.set_source_rgb(*INK)
            for yy in range(top, top + 360, 48):
                c.rectangle(-130, yy + 10, 260, 22)
            c.fill()
            c.restore()
            rrect(c, -125, top, 250, 360, 70)
            paint(c, (1, 1, 1), 6, alpha=0)
        else:
            paint(c, shirt_col, 6, shade=0.62)
    if p.get("blazer"):
        for side in (-1, 1):
            c.move_to(side * 125, top + 60)
            c.line_to(side * 125, top + 330)
            c.line_to(side * 40, top + 330)
            c.line_to(side * 20, top + 20)
            c.curve_to(side * 80, top + 10, side * 120, top + 30, side * 125, top + 60)
            c.close_path()
            paint(c, hexc(p["blazer"]), 6, shade=None)
    if p.get("tie"):
        c.move_to(-16, top + 20)
        c.line_to(16, top + 20)
        c.line_to(10, top + 50)
        c.line_to(26, top + 210)
        c.line_to(0, top + 240)
        c.line_to(-26, top + 210)
        c.line_to(-10, top + 50)
        c.close_path()
        paint(c, hexc(p["tie"]), 4)
    if p.get("collar"):
        for side in (-1, 1):
            c.move_to(0, top + 20)
            c.line_to(side * 60, top + 4)
            c.line_to(side * 48, top + 70)
            c.close_path()
            paint(c, (1, 1, 1), 4)
        for by in (top + 110, top + 170, top + 230):
            ellipse(c, 0, by, 7, 7)
            paint(c, (1, 1, 1), 3)
        rrect(c, 40, top + 100, 50, 50, 8)
        paint(c, darker(shirt_col, 0.9), 4)
    if p.get("kurta"):
        line(c, [(0, top + 10), (0, top + 150)], 4)
        for by in (top + 50, top + 95, top + 140):
            ellipse(c, 10, by, 6, 6)
            paint(c, hexc("#FFD166"), 2.5)
    if kind == "aunty":
        c.move_to(-118, top + 30)
        c.line_to(120, top + 330)
        c.line_to(140, top + 200)
        c.line_to(-20, top)
        c.close_path()
        paint(c, hexc(p["saree"]), 5, shade=0.7)
        for k in range(4):
            line(c, [(-100 + k * 60, top + 50 + k * 70), (-40 + k * 60, top + 20 + k * 70)], 4, hexc("#D00000"))
    if p.get("apron"):
        rrect(c, -90, top + 120, 180, 280, 24)
        paint(c, hexc(p["apron"]), 5, shade=0.65)
        rrect(c, -50, top + 200, 100, 70, 10)
        paint(c, darker(hexc(p["apron"]), 0.85), 4)
        line(c, [(-80, top + 120), (-40, top + 20)], 5)
        line(c, [(80, top + 120), (40, top + 20)], 5)
    if p.get("police"):
        rrect(c, -125, top + 250, 250, 34, 6)
        paint(c, hexc("#6D4C41"), 5)
        rrect(c, -20, top + 252, 40, 30, 4)
        paint(c, hexc("#FFD166"), 4)
        c.move_to(40, top + 70)
        for k in range(5):
            ang = -math.pi / 2 + k * 2 * math.pi / 5
            c.line_to(70 + 24 * math.cos(ang), top + 100 + 24 * math.sin(ang))
            ang2 = ang + math.pi / 5
            c.line_to(70 + 10 * math.cos(ang2), top + 100 + 10 * math.sin(ang2))
        c.close_path()
        paint(c, hexc("#FFD166"), 3)
        for side in (-1, 1):
            rrect(c, side * 125 - (40 if side > 0 else 0), top + 10, 40, 24, 6)
            paint(c, hexc("#6D4C41"), 4)
    if p.get("backpack"):
        rrect(c, -40, top + 20, 18, 180, 8)
        paint(c, hexc("#FB8500"), 4)
    if p.get("bag"):
        c.move_to(110, top + 180)
        c.curve_to(230, top + 120, 240, top + 330, 130, top + 350)
        c.close_path()
        paint(c, hexc("#ADB5BD"), 6, shade=0.5)
        _ = None
    # arms (right arm gestures when speaking)
    wave = math.sin(t * 7) * 0.18
    sleeve = hexc(p["blazer"]) if p.get("blazer") else shirt_col
    for side in (-1, 1):
        c.save()
        c.translate(side * 112, top + 60)
        if gesture and side == 1:
            c.rotate(-2.35 + wave)
        elif kind == "aunty" and side == -1:
            c.rotate(0.35)
        else:
            c.rotate(side * 0.18 + 0.04 * math.sin(t * 2 + side))
        rrect(c, -24, -6, 48, 130, 22)
        paint(c, sleeve, 5, shade=0.6)
        c.translate(0, 120)
        c.rotate(-0.35 if (gesture and side == 1) else side * 0.1)
        rrect(c, -20, -8, 40, 110, 18)
        paint(c, hexc(skin) if p.get("kurta") is None and shirt != "stripes" and False else sleeve, 5, shade=0.6)
        if p.get("bangles"):
            for k in range(3):
                rrect(c, -22, 70 + k * 10, 44, 8, 4)
                paint(c, hexc(["#FFD166", "#E63946", "#2A9D8F"][k]), 2)
        hand(c, 0, 118, 28, skin)
        c.restore()
    # neck + head
    rrect(c, -32, top - 60, 64, 80, 20)
    paint(c, hexc(skin), 5, shade=0.55)
    hy = top - 190 + (math.sin(t * 9) * 5 if talk else 0)
    tilt = 0.06 * math.sin(t * 1.7) + (0.08 if mood in ("sad", "worried") else 0)
    c.save()
    c.translate(0, hy)
    c.rotate(tilt)
    # back hair / bun
    if p.get("bun"):
        ellipse(c, 0, -160, 62, 52)
        paint(c, hexc(p["hair"]), 5)
        ellipse(c, 40, -175, 16, 16)
        paint(c, hexc("#FF006E"), 3)
    if kind == "aunty":
        c.move_to(-140, -40)
        c.curve_to(-160, 100, -120, 160, -80, 170)
        c.line_to(80, 170)
        c.curve_to(120, 160, 160, 100, 140, -40)
        c.close_path()
        paint(c, hexc(p["hair"]), 5)
    # ears
    for ex in (-134, 134):
        ellipse(c, ex, 12, 24, 34)
        paint(c, hexc(skin), 5)
        ellipse(c, ex, 12, 10, 16)
        c.set_source_rgba(0, 0, 0, 0.12)
        c.fill()
    # face
    ellipse(c, 0, 0, 138, 152)
    paint(c, hexc(skin), 6, shade=0.72)
    # hair styles
    hair = hexc(p["hair"])
    if p.get("bald"):
        for side in (-1, 1):
            c.move_to(side * 132, -10)
            c.curve_to(side * 150, -80, side * 120, -110, side * 90, -100)
            c.curve_to(side * 110, -60, side * 110, -30, side * 132, -10)
            c.close_path()
            paint(c, hair, 4)
        c.set_source_rgba(1, 1, 1, 0.35)
        ellipse(c, -40, -110, 40, 18)
        c.fill()
    elif not p.get("beanie"):
        style = p.get("style", "neat")
        c.move_to(-142, 10)
        c.curve_to(-160, -150, -60, -200, 10, -190)
        c.curve_to(110, -190, 170, -120, 142, 10)
        if style == "spiky":
            c.line_to(120, -60)
            for k in range(6):
                c.line_to(100 - k * 44, -110 + (k % 2) * 30)
            c.line_to(-130, -40)
        elif style == "side":
            c.curve_to(120, -60, 40, -100, -20, -80)
            c.curve_to(-80, -70, -120, -40, -142, 10)
        elif style == "messy":
            c.curve_to(130, -50, 90, -90, 60, -70)
            c.curve_to(40, -100, 0, -80, -20, -95)
            c.curve_to(-60, -70, -100, -80, -142, 10)
        else:
            c.curve_to(100, -80, -60, -90, -142, 10)
        c.close_path()
        paint(c, hair, 5)
        c.set_source_rgba(1, 1, 1, 0.18)
        ellipse(c, -50, -150, 50, 16)
        c.fill()
    if p.get("beanie"):
        c.move_to(-145, -20)
        c.curve_to(-150, -200, 150, -200, 145, -20)
        c.close_path()
        paint(c, hexc(p["beanie"]), 5)
        rrect(c, -150, -50, 300, 44, 18)
        paint(c, darker(hexc(p["beanie"]), 1.6), 5)
    if p.get("cap"):
        c.move_to(-140, -60)
        c.curve_to(-140, -230, 140, -230, 140, -60)
        c.close_path()
        paint(c, hexc(p["cap"]), 5, shade=0.7)
        rrect(c, -170, -80, 340, 36, 14)
        paint(c, darker(hexc(p["cap"]), 0.75), 5)
        ellipse(c, 0, -140, 26, 26)
        paint(c, hexc("#FFD166"), 4)
    draw_eyes_mouth(c, 0, 10, 1.0, mood, talk, blink, look=0.8)
    if p.get("mask"):
        rrect(c, -145, -60, 290, 70, 30)
        paint(c, INK, 0)
        for ex in (-42, 42):
            ellipse(c, ex, -28, 24, 20)
            c.set_source_rgb(1, 1, 1)
            c.fill()
            ellipse(c, ex + 7, -26, 10, 10)
            c.set_source_rgb(*INK)
            c.fill()
    if p.get("glasses"):
        for ex in (-42, 42):
            rrect(c, ex - 36, -36, 72, 62, 18)
            c.set_source_rgba(0.75, 0.9, 1, 0.25)
            c.fill_preserve()
            c.set_source_rgb(*INK)
            c.set_line_width(7)
            c.stroke()
        line(c, [(-6, -10), (6, -10)], 7)
    if p.get("mustache"):
        c.move_to(-62, 52)
        c.curve_to(-40, 26, -8, 34, 0, 46)
        c.curve_to(8, 34, 40, 26, 62, 52)
        c.curve_to(34, 66, 8, 58, 0, 56)
        c.curve_to(-8, 58, -34, 66, -62, 52)
        c.close_path()
        paint(c, hexc("#ADB5BD") if p.get("bald") else hexc("#212529"), 3)
    if p.get("bindi"):
        ellipse(c, 0, -70, 10, 10)
        c.set_source_rgb(*hexc("#D00000"))
        c.fill()
    if p.get("tilak"):
        rrect(c, -7, -110, 14, 40, 6)
        c.set_source_rgb(*hexc("#F77F00"))
        c.fill()
    c.restore()
    c.restore()
    return base + (hy - 160) * s  # top of head, for effects


def draw_object(c, kind, x, base, s, mood, talk, blink, t):
    c.save()
    c.translate(x, base)
    c.scale(s, s)
    ellipse(c, 0, 0, 180, 28)
    c.set_source_rgba(0, 0, 0, 0.22)
    c.fill()
    bob = math.sin(t * 3) * 12
    sad = mood in ("sad", "angry", "worried")
    if kind == "phone":
        top = -800 + bob
        for lx in (-80, 50):
            rrect(c, lx, top + 560, 30, -(top + 560), 12)
            paint(c, hexc("#343A40"), 5)
            ellipse(c, lx + 15, -10, 36, 16)
            paint(c, hexc("#343A40"), 4)
        rrect(c, -160, top, 320, 580, 56)
        paint(c, hexc("#212529"), 8, shade=0.8)
        rrect(c, -134, top + 40, 268, 500, 34)
        paint(c, hexc("#FFCCD5" if sad else "#CAF0F8"), 5)
        rrect(c, -40, top + 14, 80, 14, 7)
        paint(c, hexc("#495057"), 0)
        for k in range(3):
            rrect(c, -100, top + 380 + k * 42, 200 - k * 50, 24, 10)
            paint(c, hexc(["#4361EE", "#4CC9F0", "#F72585"][k]), 0, alpha=0.7)
        draw_eyes_mouth(c, 0, top + 230, 1.0, mood, talk, blink)
        head_top = top
        # little arms
        for side in (-1, 1):
            line(c, [(side * 160, top + 300), (side * 220, top + 360 + (math.sin(t * 6) * 30 if talk and side == 1 else 0))], 9)
            ellipse(c, side * 222, top + 366 + (math.sin(t * 6) * 30 if talk and side == 1 else 0), 18, 18)
            paint(c, hexc("#343A40"), 4)
    else:
        w, h = (460, 360) if kind == "website" else (430, 300)
        top = -760 + bob
        if kind == "website":
            for lx in (-100, 66):
                rrect(c, lx, top + h - 4, 34, -(top + h) + 4, 14)
                paint(c, hexc("#4361EE"), 5, shade=0.6)
                ellipse(c, lx + 17, -12, 40, 18)
                paint(c, hexc("#3D2B1F"), 4)
            for side in (-1, 1):
                ang = (math.sin(t * 6) * 0.5 - 0.9) if (talk and side == 1) else 0.4
                ax, ay = side * w / 2, top + h * 0.55
                ex, ey = ax + side * 90 * math.cos(ang), ay + 90 * math.sin(ang)
                line(c, [(ax, ay), (ex, ey)], 12, hexc("#4361EE"))
                line(c, [(ax, ay), (ex, ey)], 0.1)
                ellipse(c, ex, ey, 22, 22)
                paint(c, (1, 1, 1), 5)
        else:
            rrect(c, -w / 2 - 70, top + h + 62, w + 140, 40, 10)
            paint(c, hexc("#A47148"), 6, shade=0.0)
            for lx in (-w / 2 - 40, w / 2 + 14):
                rrect(c, lx, top + h + 100, 26, -(top + h + 100), 6)
                paint(c, hexc("#8D5524"), 5)
            c.move_to(-w / 2 - 40, top + h + 8)
            c.line_to(w / 2 + 40, top + h + 8)
            c.line_to(w / 2 + 10, top + h + 60)
            c.line_to(-w / 2 - 10, top + h + 60)
            c.close_path()
            paint(c, hexc("#ADB5BD"), 6, shade=0.7)
        rrect(c, -w / 2, top, w, h, 30)
        paint(c, hexc("#FFE5EC" if sad else "#FFFFFF"), 8, shade=0.85)
        c.save()
        rrect(c, -w / 2, top, w, h, 30)
        c.clip()
        c.set_source_rgb(*hexc("#4361EE" if kind == "website" else "#343A40"))
        c.rectangle(-w / 2, top, w, 64)
        c.fill()
        rrect(c, -w / 2 + 130, top + 16, w - 170, 32, 16)
        c.set_source_rgb(1, 1, 1)
        c.fill()
        c.restore()
        for i, col in enumerate(("#FF595E", "#FFCA3A", "#8AC926")):
            ellipse(c, -w / 2 + 38 + i * 34, top + 32, 11, 11)
            paint(c, hexc(col), 3)
        if mood == "angry":
            c.save()
            rrect(c, -w / 2, top, w, h, 30)
            c.clip()
            c.set_source_rgba(1, 0, 0, 0.12)
            c.paint()
            c.restore()
        draw_eyes_mouth(c, 0, top + h / 2 + 20, 0.95, mood, talk, blink)
        head_top = top
    c.restore()
    return base + head_top * s


def draw_char(c, kind, x, base, s, mood, talk, blink, t, gesture=False, flip=False):
    if kind in OBJECTS:
        top = draw_object(c, kind, x, base, s, mood, talk, blink, t)
    else:
        top = draw_person(c, kind, x, base, s, mood, talk, blink, t, gesture, flip)
    mood_fx(c, x, top, mood, t)


# ------------------------------------------------------------------ text layers
def wrap(draw, text, fnt, width):
    words, lines, cur = text.split(), [], ""
    for w in words:
        test = (cur + " " + w).strip()
        if draw.textlength(test, font=fnt) <= width or not cur:
            cur = test
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def headline_layer(text, color="#FFD60A", tag=None):
    im = Image.new("RGBA", (W, 560), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    size = 92
    while size > 54:
        fnt = pil_font(size, "ExtraBold")
        lines = wrap(d, text, fnt, W - 210)
        if len(lines) <= 3:
            break
        size -= 6
    lh = int(size * 1.28)
    total = lh * len(lines) + 64
    y0 = (560 - total) // 2 + (26 if tag else 0)
    d.rounded_rectangle((78, y0 + 12, W - 62, y0 + total + 12), 38, fill=(33, 26, 20, 255))
    d.rounded_rectangle((70, y0, W - 70, y0 + total), 38, fill=(255, 255, 255, 255), outline=(33, 26, 20, 255), width=8)
    if tag:
        tf = pil_font(36, "Bold")
        tw = d.textlength(tag, font=tf)
        d.rounded_rectangle((110, y0 - 40, 110 + tw + 50, y0 + 18), 20, fill=(230, 57, 70), outline=(33, 26, 20), width=5)
        d.text((135, y0 - 34), tag, font=tf, fill=(255, 255, 255))
    y = y0 + 32
    for i, ln in enumerate(lines):
        tw = d.textlength(ln, font=fnt)
        x = (W - tw) / 2
        if i == len(lines) - 1 and len(lines) > 1:
            d.rounded_rectangle((x - 20, y - 4, x + tw + 20, y + lh - 6), 16, fill=color)
        d.text((x, y), ln, font=fnt, fill=(33, 26, 20))
        y += lh
    return im.rotate(-1.5, resample=Image.BICUBIC, expand=False)


def bubble_layer(text, tail_x, tail_dir):
    im = Image.new("RGBA", (W, 430), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    fnt = pil_font(60, "Bold")
    lines = wrap(d, text, fnt, 720)[:3]
    lh = 76
    bw = int(max(d.textlength(l, font=fnt) for l in lines)) + 110
    bh = lh * len(lines) + 70
    bx = int(min(max(tail_x - bw / 2, 40), W - 40 - bw))
    by = 20
    tx = int(min(max(tail_x, bx + 70), bx + bw - 70))
    d.rounded_rectangle((bx + 8, by + 10, bx + bw + 8, by + bh + 10), 52, fill=(33, 26, 20, 90))
    d.polygon([(tx - 42, by + bh - 12), (tx + 42, by + bh - 12), (tx + tail_dir * 55, by + bh + 95)], fill=(33, 26, 20))
    d.rounded_rectangle((bx, by, bx + bw, by + bh), 52, fill=(255, 255, 255), outline=(33, 26, 20), width=8)
    d.polygon([(tx - 32, by + bh - 16), (tx + 32, by + bh - 16), (tx + tail_dir * 48, by + bh + 78)], fill=(255, 255, 255))
    y = by + 34
    for ln in lines:
        tw = d.textlength(ln, font=fnt)
        d.text((bx + (bw - tw) / 2, y), ln, font=fnt, fill=(33, 26, 20))
        y += lh
    return im


def brand_layer(handle):
    im = Image.new("RGBA", (W, 120), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    fnt = pil_font(38, "Bold")
    tw = d.textlength(handle, font=fnt)
    d.rounded_rectangle(((W - tw) / 2 - 30, 26, (W + tw) / 2 + 30, 92), 33, fill=(33, 26, 20, 225))
    d.text(((W - tw) / 2, 33), handle, font=fnt, fill=(255, 214, 10))
    return im


# ------------------------------------------------------------------ AI pictures (optional)
def ai_picture(prompt, seed, work, idx):
    import requests
    style = ("flat 2D cartoon illustration, Indian everyday setting, warm bright colors, thick dark outlines, "
             "cute expressive characters, vertical poster composition, no text, no letters, no watermark")
    url = ("https://image.pollinations.ai/prompt/" + urllib.parse.quote(f"{prompt}, {style}") +
           f"?width=1080&height=1344&nologo=true&seed={seed}&model=flux")
    for _ in range(3):
        try:
            r = requests.get(url, timeout=(15, 120))
            if r.status_code == 200 and r.headers.get("content-type", "").startswith("image"):
                return Image.open(io.BytesIO(r.content)).convert("RGB")
        except Exception as e:
            print("ai picture:", str(e)[:120])
    return None


# ------------------------------------------------------------------ render
def scene_static(s, idx, seed, ai_img=None):
    """Background surface for one scene (drawn once)."""
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, W, H)
    c = cairo.Context(surf)
    if ai_img is not None:
        c.set_source_rgb(*hexc("#FFF3E0"))
        c.paint()
        c.set_source_surface(to_surface(ai_img.resize((W, int(ai_img.height * W / ai_img.width)))), 0, 560)
        c.paint()
    else:
        draw_background(c, s.get("setting", "shop"), seed + idx * 17)
    return surf


def render(story, durations, audio, out, work, mode="drawn", music=None, handle="@ramatechultimate"):
    work = Path(work)
    scenes = story["scenes"]
    seed = sum(map(ord, story.get("title", "x"))) % 10000
    tags = story.get("tags") or []
    heads = [to_surface(headline_layer(s.get("caption") or "", tag=(tags[i] if i < len(tags) else None)))
             for i, s in enumerate(scenes)]
    bubbles = []
    for s in scenes:
        spk = s.get("speaker", "left")
        bubbles.append(to_surface(bubble_layer(s.get("bubble") or "", 290 if spk == "left" else 800,
                                               1 if spk == "left" else -1)) if s.get("bubble") else None)
    brand = to_surface(brand_layer(handle))
    cta = to_surface(headline_layer(story.get("cta_text") or "Follow karo, roz nayi tip!"))
    statics = []
    for i, s in enumerate(scenes):
        img = ai_picture(s.get("image_prompt") or s.get("caption", ""), seed + i, work, i) if mode == "ai" else None
        statics.append(scene_static(s, i, seed, img))
    ai_flags = [mode == "ai" and False for _ in scenes]
    starts, acc = [], 0.0
    for d in durations:
        starts.append(acc)
        acc += d
    total = acc + 1.3
    n = int(total * FPS)
    video = work / "cartoon_silent.mp4"
    proc = subprocess.Popen(["ffmpeg", "-nostdin", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "bgra",
                             "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-", "-c:v", "libx264", "-preset", "veryfast",
                             "-crf", "20", "-pix_fmt", "yuv420p", str(video)], stdin=subprocess.PIPE)
    frame = cairo.ImageSurface(cairo.FORMAT_ARGB32, W, H)
    scene_img = cairo.ImageSurface(cairo.FORMAT_ARGB32, W, H)
    prev = cairo.ImageSurface(cairo.FORMAT_ARGB32, W, H)
    last_i = -1
    for f in range(n):
        t = f / FPS
        end_card = t >= acc
        i = len(scenes) - 1 if end_card else max(k for k in range(len(scenes)) if starts[k] <= t)
        s = scenes[i]
        lt = t - starts[i]
        dur = durations[i]
        if i != last_i and last_i >= 0:
            pc = cairo.Context(prev)
            pc.set_source_surface(frame, 0, 0)
            pc.paint()
        last_i = i
        # ---- scene layer
        c = cairo.Context(scene_img)
        c.save()
        z = 1.0 + 0.035 * min(1, lt / max(dur, 0.1))
        c.translate(W / 2, H * 0.6)
        c.scale(z, z)
        c.translate(-W / 2, -H * 0.6)
        c.set_source_surface(statics[i], 0, 0)
        c.paint()
        left, right = norm_char(s.get("left")), norm_char(s.get("right"))
        spk = s.get("speaker", "left")
        new_left = i == 0 or norm_char(scenes[i - 1].get("left")) != left
        new_right = i == 0 or norm_char(scenes[i - 1].get("right")) != right
        e = 1 - (1 - min(1, lt / 0.45)) ** 3
        hop = abs(math.sin(min(1, lt / 0.45) * math.pi)) * 40
        talk_on = (int(t * 9) % 2 == 0) and lt < dur - 0.15
        shake = 7 * math.sin(t * 45) if (s.get("mood_right") == "shocked" or s.get("mood_left") == "shocked") and lt < 0.6 else 0
        lx = 285 - ((1 - e) * 600 if new_left else 0)
        rx = 800 + ((1 - e) * 600 if new_right else 0)
        draw_char(c, left, lx + (shake if s.get("mood_left") == "shocked" else 0), GROUND - (hop if new_left else 0), 0.95,
                  s.get("mood_left", "happy"), talk_on and spk == "left", (t % 3.1) < 0.12, t, gesture=spk == "left")
        draw_char(c, right, rx + (shake if s.get("mood_right") == "shocked" else 0), GROUND - (hop if new_right else 0), 0.95,
                  s.get("mood_right", "happy"), talk_on and spk == "right", (t % 3.7) < 0.12, t,
                  gesture=spk == "right", flip=True)
        c.restore()
        if end_card:
            c.set_source_rgba(*hexc("#1D1D1D"), min(0.88, (t - acc) / 0.25 * 0.88))
            c.paint()
            pop = min(1, (t - acc) / 0.25)
            c.save()
            c.translate(W / 2, 900)
            c.scale(0.7 + 0.3 * pop, 0.7 + 0.3 * pop)
            c.translate(-W / 2, -280)
            c.set_source_surface(cta, 0, 0)
            c.paint_with_alpha(pop)
            c.restore()
        else:
            pop = min(1, lt / 0.3)
            c.save()
            c.translate(0, 100 - (1 - pop) ** 2 * 120)
            c.set_source_surface(heads[i], 0, 0)
            c.paint_with_alpha(pop)
            c.restore()
            if bubbles[i] is not None and lt > 0.35:
                bp = min(1, (lt - 0.35) / 0.22)
                sc = 0.5 + 0.5 * (1 - (1 - bp) ** 2) + 0.06 * math.sin(bp * math.pi)
                c.save()
                c.translate(W / 2, 640 + 215)
                c.scale(sc, sc)
                c.translate(-W / 2, -215)
                c.set_source_surface(bubbles[i], 0, 0)
                c.paint_with_alpha(bp)
                c.restore()
        c.set_source_surface(brand, 0, H - 150)
        c.paint()
        # ---- whip transition from the previous scene
        fc = cairo.Context(frame)
        if i > 0 and lt < TRANS and not end_card:
            e2 = 1 - (1 - lt / TRANS) ** 3
            fc.set_source_surface(prev, -W * e2, 0)
            fc.paint()
            fc.set_source_surface(scene_img, W * (1 - e2), 0)
            fc.paint()
            fc.set_source_rgba(1, 1, 1, 0.25 * (1 - e2))
            fc.paint()
        else:
            fc.set_source_surface(scene_img, 0, 0)
            fc.paint()
        frame.flush()
        proc.stdin.write(bytes(frame.get_data()))
    proc.stdin.close()
    proc.wait()
    cmd = ["ffmpeg", "-nostdin", "-y", "-loglevel", "error", "-i", str(video)]
    if audio:
        cmd += ["-i", str(audio)]
    if music:
        cmd += ["-stream_loop", "-1", "-i", str(music)]
    if audio and music:
        cmd += ["-filter_complex", "[2:a]volume=0.08[m];[1:a][m]amix=inputs=2:duration=first:normalize=0[a]",
                "-map", "0:v", "-map", "[a]"]
    elif audio:
        cmd += ["-map", "0:v", "-map", "1:a"]
    cmd += ["-t", f"{total:.2f}", "-c:v", "copy", "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", str(out)]
    subprocess.run(cmd, check=True)
    return out
