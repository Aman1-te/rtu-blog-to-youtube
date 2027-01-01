"""Cartoon-style Reels for Rama Tech Ultimate.

A story (from Gemini) becomes a 9:16 animated cartoon: original characters drawn in code
(shopkeeper, customer, aunty, expert, thief, police, a website with a face, a phone with a face),
Indian everyday settings, speech bubbles, a big Hinglish headline per scene, voice + music.

Two picture modes:
  drawn  - everything drawn here with cairo (free, never "busy")
  ai     - one AI picture per scene (Pollinations, free, no key) with the same captions/bubbles;
           falls back to drawn for a scene if the picture can't be fetched
"""
import io, math, os, random, re, subprocess, urllib.parse
from pathlib import Path

import cairocffi as cairo
from PIL import Image, ImageDraw, ImageFont

W, H, FPS = 1080, 1920, 30
INK = (0.13, 0.10, 0.08)
FONT_DIR = Path(os.environ.get("CARTOON_FONT_DIR", "assets/fonts"))
SYS_FONTS = ["/usr/share/fonts/truetype/google-fonts", "/usr/share/fonts/truetype/noto", "/usr/share/fonts/truetype/dejavu"]


def hexc(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))


def pil_font(size, weight="Bold"):
    for d in [FONT_DIR] + [Path(p) for p in SYS_FONTS]:
        for n in (f"Poppins-{weight}.ttf", "Poppins-Bold.ttf", "NotoSans-Bold.ttf", "DejaVuSans-Bold.ttf"):
            p = Path(d) / n
            if p.exists():
                return ImageFont.truetype(str(p), size)
    return ImageFont.load_default()


# ------------------------------------------------------------------ cairo helpers
def rrect(c, x, y, w, h, r):
    r = min(r, w / 2, h / 2)
    c.new_sub_path()
    c.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    c.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    c.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    c.arc(x + r, y + r, r, math.pi, 1.5 * math.pi)
    c.close_path()


def fill_stroke(c, col, lw=6, stroke=True):
    c.set_source_rgb(*col)
    if stroke:
        c.fill_preserve()
        c.set_source_rgb(*INK)
        c.set_line_width(lw)
        c.stroke()
    else:
        c.fill()


def ellipse(c, x, y, rx, ry):
    c.save()
    c.translate(x, y)
    c.scale(rx, ry)
    c.new_sub_path()
    c.arc(0, 0, 1, 0, 2 * math.pi)
    c.restore()


def pil_to_surface_fast(im):
    """PIL RGBA image -> cairo surface (premultiplied BGRA)."""
    import numpy as np
    a = np.asarray(im.convert("RGBA"), dtype=np.uint16)
    al = a[..., 3:4]
    rgb = (a[..., :3] * al // 255).astype(np.uint8)
    out = np.dstack([rgb[..., 2], rgb[..., 1], rgb[..., 0], a[..., 3].astype(np.uint8)])
    data = bytearray(out.tobytes())
    return cairo.ImageSurface.create_for_data(data, cairo.FORMAT_ARGB32, im.width, im.height, im.width * 4)


# ------------------------------------------------------------------ backgrounds
PALETTES = {
    "shop": ("#F4A259", "#E76F51", "#8D5524"),
    "street": ("#8ECAE6", "#F2E8CF", "#BC6C25"),
    "office": ("#CDE7F0", "#FFFFFF", "#5C677D"),
    "home": ("#FFD6A5", "#FFADAD", "#9D6B53"),
    "market": ("#FFE5A0", "#E63946", "#457B9D"),
}


def draw_background(c, setting, t, seed):
    rnd = random.Random(seed)
    wall, accent, wood = (hexc(x) for x in PALETTES.get(setting, PALETTES["shop"]))
    c.set_source_rgb(*wall)
    c.rectangle(0, 0, W, H)
    c.fill()
    c.save()
    c.translate(0, 150)  # room for the headline and the bubble above the scene
    # subtle rays / dots pattern for depth
    c.save()
    c.set_source_rgba(1, 1, 1, 0.10)
    for i in range(14):
        a0 = i * math.pi / 7 + t * 0.05
        c.move_to(W / 2, 1000)
        c.arc(W / 2, 1000, 1600, a0, a0 + math.pi / 14)
        c.close_path()
        c.fill()
    c.restore()
    floor_y = 1430
    if setting == "shop":
        for row, y in enumerate((560, 760, 960)):
            c.set_source_rgb(*wood)
            c.rectangle(80, y, W - 160, 22)
            c.fill()
            x = 110
            while x < W - 150:
                w = rnd.choice((60, 70, 80))
                h = rnd.choice((90, 110, 130))
                col = rnd.choice(["#FFB703", "#219EBC", "#FB8500", "#8ECAE6", "#E63946", "#90BE6D"])
                rrect(c, x, y - h, w, h, 14)
                fill_stroke(c, hexc(col), 4)
                rrect(c, x + 8, y - h - 16, w - 16, 18, 5)
                fill_stroke(c, INK and hexc("#6D4C41"), 4)
                x += w + rnd.choice((14, 20, 26))
        # hanging bulb
        c.set_source_rgb(*INK)
        c.set_line_width(4)
        c.move_to(W - 180, 0)
        c.line_to(W - 180, 330 + 6 * math.sin(t * 2))
        c.stroke()
        ellipse(c, W - 180, 360 + 6 * math.sin(t * 2), 34, 40)
        fill_stroke(c, hexc("#FFE066"), 4)
    elif setting in ("street", "market"):
        c.set_source_rgb(*hexc("#8ECAE6" if setting == "street" else "#BDE0FE"))
        c.rectangle(0, 0, W, 900)
        c.fill()
        ellipse(c, 860, 330, 80, 80)
        fill_stroke(c, hexc("#FFD166"), 5)
        x = -20
        while x < W:
            w = rnd.randint(170, 260)
            h = rnd.randint(380, 640)
            col = rnd.choice(["#F4A261", "#E9C46A", "#2A9D8F", "#E76F51", "#F28482", "#84A59D"])
            c.rectangle(x, floor_y - h, w, h)
            fill_stroke(c, hexc(col), 5)
            for wy in range(floor_y - h + 40, floor_y - 160, 110):
                for wx in range(x + 30, x + w - 60, 80):
                    rrect(c, wx, wy, 50, 60, 6)
                    fill_stroke(c, hexc("#FFF3B0"), 4)
            x += w - 4
        # bunting
        c.set_source_rgb(*INK)
        c.set_line_width(4)
        c.move_to(0, 520)
        c.curve_to(300, 600, 780, 600, W, 520)
        c.stroke()
        for i in range(12):
            bx = 30 + i * 90
            by = 540 + 40 * math.sin(i / 11 * math.pi)
            c.move_to(bx, by)
            c.line_to(bx + 60, by)
            c.line_to(bx + 30, by + 60 + 6 * math.sin(t * 3 + i))
            c.close_path()
            fill_stroke(c, hexc(["#E63946", "#FFB703", "#2A9D8F", "#8338EC"][i % 4]), 3)
        if setting == "market":
            for i, col in enumerate(("#E63946", "#FFB703", "#2A9D8F")):
                tx = 60 + i * 340
                c.move_to(tx, 1050)
                c.line_to(tx + 150, 930)
                c.line_to(tx + 300, 1050)
                c.close_path()
                fill_stroke(c, hexc(col), 5)
    elif setting == "office":
        rrect(c, 140, 360, 520, 420, 18)
        fill_stroke(c, hexc("#BDE0FE"), 6)
        for bx, bh in ((180, 260), (270, 340), (380, 220), (480, 300), (570, 180)):
            c.rectangle(bx, 780 - bh, 70, bh - 6)
            fill_stroke(c, hexc("#A2D2FF"), 3)
        c.set_source_rgb(*INK)
        c.set_line_width(6)
        c.move_to(400, 360)
        c.line_to(400, 780)
        c.stroke()
        # plant
        rrect(c, 820, 1120, 120, 150, 14)
        fill_stroke(c, hexc("#E76F51"), 5)
        for k in range(5):
            ang = -math.pi / 2 + (k - 2) * 0.45 + 0.05 * math.sin(t * 2 + k)
            ellipse(c, 880 + 110 * math.cos(ang), 1110 + 110 * math.sin(ang), 38, 60)
            fill_stroke(c, hexc("#52B788"), 4)
    else:  # home
        rrect(c, 300, 380, 480, 420, 20)
        fill_stroke(c, hexc("#CAF0F8"), 6)
        for side in (0, 1):
            cx = 300 if side == 0 else 700
            c.move_to(cx - 20, 360)
            c.curve_to(cx + 40, 500, cx - 10, 650, cx + 60 * (1 if side == 0 else -1) + 20, 820)
            c.line_to(cx - 20 if side == 0 else cx + 100, 820)
            c.line_to(cx - 20 if side == 0 else cx + 100, 360)
            c.close_path()
            fill_stroke(c, hexc("#FF8FA3"), 5)
        ellipse(c, 160, 300, 60, 60)
        fill_stroke(c, hexc("#F6BD60"), 5)
    # floor
    c.rectangle(0, floor_y, W, H - floor_y)
    fill_stroke(c, tuple(min(1, v * 0.85) for v in wood), 6)
    c.set_source_rgba(0, 0, 0, 0.08)
    for i in range(0, W, 120):
        c.rectangle(i, floor_y + 6, 60, H - floor_y)
        c.fill()
    c.restore()


# ------------------------------------------------------------------ characters
SKIN = ["#F1C27D", "#E0AC69", "#C68642", "#8D5524"]
CAST = {
    "shopkeeper": dict(skin="#E0AC69", shirt="#F8F9FA", hair="#CED4DA", mustache=True, apron="#2A9D8F", bald=True, glasses=True),
    "uncle": dict(skin="#C68642", shirt="#F77F00", hair="#343A40", mustache=True),
    "customer": dict(skin="#F1C27D", shirt="#3A86FF", hair="#212529"),
    "aunty": dict(skin="#E0AC69", shirt="#D00000", hair="#212529", bun=True, bindi=True, saree="#FFBA08"),
    "expert": dict(skin="#C68642", shirt="#1D3557", hair="#111111", glasses=True, tie="#E63946"),
    "student": dict(skin="#F1C27D", shirt="#8338EC", hair="#3D2B1F", backpack=True),
    "thief": dict(skin="#E0AC69", shirt="stripes", hair="#212529", mask=True, cap="#212529"),
    "police": dict(skin="#C68642", shirt="#B08968", hair="#212529", mustache=True, cap="#8D6E63", police=True),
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


def draw_face(c, x, y, s, mood, talk, blink, look=0):
    """Eyes, brows and mouth centred at (x, y) with scale s."""
    ey = y - 10 * s
    for dx in (-38, 38):
        ex = x + dx * s
        if blink:
            c.set_source_rgb(*INK)
            c.set_line_width(5 * s)
            c.move_to(ex - 16 * s, ey)
            c.line_to(ex + 16 * s, ey)
            c.stroke()
        else:
            ellipse(c, ex, ey, 20 * s, (26 if mood == "shocked" else 22) * s)
            fill_stroke(c, (1, 1, 1), 4 * s)
            ellipse(c, ex + look * 7 * s, ey + 3 * s, 10 * s, 11 * s)
            c.set_source_rgb(*INK)
            c.fill()
            ellipse(c, ex + look * 7 * s + 4 * s, ey - 2 * s, 3.5 * s, 3.5 * s)
            c.set_source_rgb(1, 1, 1)
            c.fill()
        # brows
        c.set_source_rgb(*INK)
        c.set_line_width(7 * s)
        side = -1 if dx < 0 else 1
        by = ey - 38 * s
        if mood == "angry":
            c.move_to(ex - 18 * s * side * -1, by - 6 * s)
            c.line_to(ex + 18 * s * side * -1, by + 8 * s)
        elif mood in ("sad", "worried"):
            c.move_to(ex - 18 * s * side * -1, by + 8 * s)
            c.line_to(ex + 18 * s * side * -1, by - 6 * s)
        elif mood == "shocked":
            c.move_to(ex - 16 * s, by - 10 * s)
            c.curve_to(ex - 5 * s, by - 20 * s, ex + 5 * s, by - 20 * s, ex + 16 * s, by - 10 * s)
        else:
            c.move_to(ex - 16 * s, by)
            c.curve_to(ex - 5 * s, by - 8 * s, ex + 5 * s, by - 8 * s, ex + 16 * s, by)
        c.stroke()
    my = y + 45 * s
    c.set_source_rgb(*INK)
    c.set_line_width(6 * s)
    if talk:
        ellipse(c, x, my, 22 * s, 16 * s)
        fill_stroke(c, hexc("#7B2D26"), 5 * s)
        ellipse(c, x, my + 8 * s, 12 * s, 6 * s)
        c.set_source_rgb(*hexc("#F28482"))
        c.fill()
    elif mood == "shocked":
        ellipse(c, x, my, 14 * s, 20 * s)
        fill_stroke(c, hexc("#7B2D26"), 5 * s)
    elif mood in ("sad", "angry", "worried"):
        c.move_to(x - 26 * s, my + 10 * s)
        c.curve_to(x - 10 * s, my - 10 * s, x + 10 * s, my - 10 * s, x + 26 * s, my + 10 * s)
        c.stroke()
    else:
        c.move_to(x - 30 * s, my - 6 * s)
        c.curve_to(x - 12 * s, my + 18 * s, x + 12 * s, my + 18 * s, x + 30 * s, my - 6 * s)
        c.stroke()
    if mood in ("happy", "talking") and not talk:
        for dx in (-62, 62):
            ellipse(c, x + dx * s, y + 28 * s, 14 * s, 8 * s)
            c.set_source_rgba(*hexc("#FF758F"), 0.5)
            c.fill()


def draw_person(c, kind, x, base, s, mood, talk, blink, t, gesture, flip):
    p = CAST.get(kind, CAST["customer"])
    c.save()
    c.translate(x, base)
    if flip:
        c.scale(-1, 1)
    c.scale(s, s)
    # shadow
    ellipse(c, 0, 0, 150, 26)
    c.set_source_rgba(0, 0, 0, 0.18)
    c.fill()
    # legs
    for lx in (-50, 30):
        rrect(c, lx, -190, 44, 190, 16)
        fill_stroke(c, hexc("#343A40" if kind != "aunty" else p.get("saree", "#FFBA08")), 6)
    # body
    body_col = p["shirt"]
    rrect(c, -120, -520, 240, 350, 70)
    if body_col == "stripes":
        fill_stroke(c, (1, 1, 1), 6)
        c.save()
        rrect(c, -120, -520, 240, 350, 70)
        c.clip()
        c.set_source_rgb(*INK)
        for yy in range(-520, -160, 46):
            c.rectangle(-130, yy, 260, 22)
        c.fill()
        c.restore()
        rrect(c, -120, -520, 240, 350, 70)
        c.set_source_rgb(*INK)
        c.set_line_width(6)
        c.stroke()
    else:
        fill_stroke(c, hexc(body_col), 6)
    if kind == "aunty":  # saree drape
        c.move_to(-120, -470)
        c.line_to(110, -200)
        c.line_to(120, -330)
        c.line_to(-40, -520)
        c.close_path()
        fill_stroke(c, hexc(p["saree"]), 5)
    if p.get("apron"):
        rrect(c, -80, -420, 160, 240, 20)
        fill_stroke(c, hexc(p["apron"]), 5)
    if p.get("tie"):
        c.move_to(0, -500)
        c.line_to(22, -440)
        c.line_to(0, -330)
        c.line_to(-22, -440)
        c.close_path()
        fill_stroke(c, hexc(p["tie"]), 4)
    if p.get("police"):
        c.set_source_rgb(*hexc("#6D4C41"))
        c.rectangle(-120, -300, 240, 30)
        c.fill()
        ellipse(c, 60, -430, 18, 18)
        fill_stroke(c, hexc("#FFD166"), 4)
    if p.get("backpack"):
        rrect(c, 95, -480, 60, 200, 20)
        fill_stroke(c, hexc("#FB8500"), 5)
    # arms
    wave = math.sin(t * 6) * 0.25
    for side in (-1, 1):
        c.save()
        c.translate(side * 110, -470)
        if gesture and side == 1:
            c.rotate(-2.3 + wave)
        else:
            c.rotate(side * 0.25)
        rrect(c, -22, 0, 44, 210, 20)
        fill_stroke(c, hexc(body_col if body_col != "stripes" else "#FFFFFF"), 5)
        ellipse(c, 0, 225, 28, 28)
        fill_stroke(c, hexc(p["skin"]), 5)
        c.restore()
    # neck + head
    rrect(c, -30, -570, 60, 70, 20)
    fill_stroke(c, hexc(p["skin"]), 5)
    hy = -700 + (math.sin(t * 8) * 4 if talk else 0)
    for ex in (-122, 122):
        ellipse(c, ex, hy + 10, 22, 30)
        fill_stroke(c, hexc(p["skin"]), 5)
    ellipse(c, 0, hy, 125, 140)
    fill_stroke(c, hexc(p["skin"]), 6)
    # hair
    if p.get("bald"):
        for side in (-1, 1):
            ellipse(c, side * 110, hy - 40, 30, 50)
            fill_stroke(c, hexc(p["hair"]), 4)
    else:
        c.move_to(-128, hy - 20)
        c.curve_to(-140, hy - 170, 140, hy - 190, 128, hy - 30)
        c.curve_to(60, hy - 90, -40, hy - 70, -128, hy - 20)
        c.close_path()
        fill_stroke(c, hexc(p["hair"]), 5)
    if p.get("bun"):
        ellipse(c, 0, hy - 150, 55, 45)
        fill_stroke(c, hexc(p["hair"]), 5)
    if p.get("cap"):
        rrect(c, -130, hy - 160, 260, 90, 40)
        fill_stroke(c, hexc(p["cap"]), 5)
        rrect(c, -20 if not p.get("police") else -150, hy - 90, 170 if not p.get("police") else 300, 26, 12)
        fill_stroke(c, hexc(p["cap"]), 5)
        if p.get("police"):
            ellipse(c, 0, hy - 120, 20, 20)
            fill_stroke(c, hexc("#FFD166"), 4)
    draw_face(c, 0, hy, 1.0, mood, talk, blink, look=1)
    if p.get("mask"):
        rrect(c, -120, hy - 45, 240, 60, 28)
        c.set_source_rgb(*INK)
        c.fill()
        for ex in (-38, 38):
            ellipse(c, ex, hy - 14, 16, 14)
            c.set_source_rgb(1, 1, 1)
            c.fill()
            ellipse(c, ex + 6, hy - 12, 7, 7)
            c.set_source_rgb(*INK)
            c.fill()
    if p.get("glasses"):
        c.set_source_rgb(*INK)
        c.set_line_width(6)
        for ex in (-38, 38):
            rrect(c, ex - 30, hy - 38, 60, 52, 14)
            c.stroke()
        c.move_to(-8, hy - 14)
        c.line_to(8, hy - 14)
        c.stroke()
    if p.get("mustache"):
        c.move_to(-50, hy + 32)
        c.curve_to(-30, hy + 10, -5, hy + 20, 0, hy + 30)
        c.curve_to(5, hy + 20, 30, hy + 10, 50, hy + 32)
        c.curve_to(25, hy + 45, 5, hy + 38, 0, hy + 36)
        c.curve_to(-5, hy + 38, -25, hy + 45, -50, hy + 32)
        c.close_path()
        fill_stroke(c, hexc("#495057" if p.get("bald") else "#212529"), 3)
    if p.get("bindi"):
        ellipse(c, 0, hy - 60, 9, 9)
        c.set_source_rgb(*hexc("#D00000"))
        c.fill()
    c.restore()


def draw_object(c, kind, x, base, s, mood, talk, blink, t):
    c.save()
    c.translate(x, base)
    c.scale(s, s)
    ellipse(c, 0, 0, 170, 26)
    c.set_source_rgba(0, 0, 0, 0.18)
    c.fill()
    bob = math.sin(t * 3) * 10
    if kind == "phone":
        rrect(c, -150, -760 + bob, 300, 560, 50)
        fill_stroke(c, hexc("#212529"), 7)
        rrect(c, -125, -730 + bob, 250, 500, 30)
        fill_stroke(c, hexc("#CAF0F8" if mood not in ("sad", "angry", "worried") else "#FFCCD5"), 5)
        draw_face(c, 0, -500 + bob, 1.0, mood, talk, blink)
        for lx in (-80, 50):
            rrect(c, lx, -204 + bob, 30, 204 - bob, 12)
            fill_stroke(c, hexc("#212529"), 5)
    else:
        w, h = (420, 330) if kind == "website" else (400, 280)
        top = -700 + bob
        rrect(c, -w / 2, top, w, h, 28)
        fill_stroke(c, hexc("#FFFFFF" if mood not in ("sad", "angry", "worried") else "#FFE5EC"), 7)
        c.rectangle(-w / 2, top, w, 60)
        c.save()
        rrect(c, -w / 2, top, w, h, 28)
        c.clip()
        c.set_source_rgb(*hexc("#4361EE" if kind == "website" else "#343A40"))
        c.rectangle(-w / 2, top, w, 60)
        c.fill()
        c.restore()
        for i, col in enumerate(("#FF595E", "#FFCA3A", "#8AC926")):
            ellipse(c, -w / 2 + 36 + i * 34, top + 30, 11, 11)
            fill_stroke(c, hexc(col), 3)
        draw_face(c, 0, top + h / 2 + 30, 0.95, mood, talk, blink)
        if kind == "laptop":
            c.move_to(-w / 2 - 40, top + h + 10)
            c.line_to(w / 2 + 40, top + h + 10)
            c.line_to(w / 2 + 10, top + h + 60)
            c.line_to(-w / 2 - 10, top + h + 60)
            c.close_path()
            fill_stroke(c, hexc("#ADB5BD"), 6)
            # little table under the laptop
            rrect(c, -w / 2 - 60, top + h + 60, w + 120, 36, 10)
            fill_stroke(c, hexc("#A47148"), 6)
            for lx in (-w / 2 - 30, w / 2 + 6):
                c.rectangle(lx, top + h + 96, 24, -(top + h + 96))
                fill_stroke(c, hexc("#A47148"), 5)
        else:
            # little legs
            for lx in (-90, 60):
                rrect(c, lx, top + h - 4, 30, -(top + h) + 4, 12)
                fill_stroke(c, hexc("#4361EE"), 5)
        if mood in ("sad", "worried"):
            ellipse(c, 90, top + h / 2 + 40 + (t * 90) % 60, 10, 16)
            c.set_source_rgb(*hexc("#48CAE4"))
            c.fill()
        if mood == "angry":
            for k in range(3):
                c.set_source_rgb(*hexc("#E63946"))
                c.set_line_width(8)
                c.move_to(w / 2 - 20 + k * 20, top - 30 - k * 8)
                c.line_to(w / 2 + k * 20, top - 60 - k * 8)
                c.stroke()
    c.restore()


def draw_char(c, kind, x, base, s, mood, talk, blink, t, gesture=False, flip=False):
    if kind in OBJECTS:
        draw_object(c, kind, x, base, s, mood, talk, blink, t)
    else:
        draw_person(c, kind, x, base, s, mood, talk, blink, t, gesture, flip)


# ------------------------------------------------------------------ text layers (PIL, rendered once per scene)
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


def headline_layer(text, color="#FFD60A"):
    """Big Hinglish headline on a tilted card, last line highlighted."""
    im = Image.new("RGBA", (W, 560), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    size = 96
    while size > 56:
        fnt = pil_font(size, "ExtraBold") if (FONT_DIR / "Poppins-ExtraBold.ttf").exists() else pil_font(size)
        lines = wrap(d, text, fnt, W - 200)
        if len(lines) <= 3:
            break
        size -= 8
    lh = int(size * 1.28)
    total = lh * len(lines) + 60
    y0 = (560 - total) // 2
    d.rounded_rectangle((70, y0, W - 70, y0 + total), 36, fill=(255, 255, 255, 245), outline=(33, 26, 20, 255), width=8)
    y = y0 + 30
    for i, ln in enumerate(lines):
        tw = d.textlength(ln, font=fnt)
        x = (W - tw) / 2
        if i == len(lines) - 1 and len(lines) > 1:
            d.rounded_rectangle((x - 20, y - 6, x + tw + 20, y + lh - 4), 16, fill=color)
        d.text((x, y), ln, font=fnt, fill=(33, 26, 20))
        y += lh
    return im.rotate(-2, resample=Image.BICUBIC, expand=False)


def bubble_layer(text, tail_x, tail_dir):
    """Speech bubble image (W x 420) with a tail pointing down towards tail_x."""
    im = Image.new("RGBA", (W, 420), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    fnt = pil_font(62)
    lines = wrap(d, text, fnt, 700)[:3]
    lh = 78
    bw = int(max(d.textlength(l, font=fnt) for l in lines)) + 110
    bh = lh * len(lines) + 70
    bx = int(min(max(tail_x - bw / 2, 50), W - 50 - bw))
    by = 20
    tx = int(min(max(tail_x, bx + 60), bx + bw - 60))
    d.polygon([(tx - 40, by + bh - 10), (tx + 40, by + bh - 10), (tx + tail_dir * 50, by + bh + 90)], fill=(33, 26, 20))
    d.rounded_rectangle((bx, by, bx + bw, by + bh), 50, fill=(255, 255, 255), outline=(33, 26, 20), width=8)
    d.polygon([(tx - 30, by + bh - 14), (tx + 30, by + bh - 14), (tx + tail_dir * 44, by + bh + 74)], fill=(255, 255, 255))
    y = by + 35
    for ln in lines:
        tw = d.textlength(ln, font=fnt)
        d.text((bx + (bw - tw) / 2, y), ln, font=fnt, fill=(33, 26, 20))
        y += lh
    return im


def brand_layer(handle="@ramatechultimate"):
    im = Image.new("RGBA", (W, 130), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    fnt = pil_font(40)
    tw = d.textlength(handle, font=fnt)
    d.rounded_rectangle(((W - tw) / 2 - 30, 30, (W + tw) / 2 + 30, 100), 35, fill=(33, 26, 20, 220))
    d.text(((W - tw) / 2, 38), handle, font=fnt, fill=(255, 214, 10))
    return im


# ------------------------------------------------------------------ AI pictures (optional mode)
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
                im = Image.open(io.BytesIO(r.content)).convert("RGB")
                p = work / f"ai_{idx}.png"
                im.save(p)
                return im
        except Exception as e:
            print("ai picture:", str(e)[:120])
    return None


# ------------------------------------------------------------------ render
def render(story, durations, audio, out, work, mode="drawn", music=None, handle="@ramatechultimate"):
    """story: dict with scenes[{setting,left,right,mood_left,mood_right,speaker,bubble,caption,image_prompt}].
    durations: seconds per scene (from the narration). audio: wav/mp3 path of the whole narration."""
    work = Path(work)
    scenes = story["scenes"]
    seed = abs(hash(story.get("title", ""))) % 10000
    heads = [pil_to_surface_fast(headline_layer(s.get("caption") or "")) for s in scenes]
    bubbles, tails = [], []
    for s in scenes:
        spk = s.get("speaker", "left")
        tx = 300 if spk == "left" else 780
        bubbles.append(pil_to_surface_fast(bubble_layer(s.get("bubble") or "", tx, 1 if spk == "left" else -1))
                       if s.get("bubble") else None)
    brand = pil_to_surface_fast(brand_layer(handle))
    cta = pil_to_surface_fast(headline_layer(story.get("cta_text") or "Follow karo, roz nayi tip!"))
    ai_imgs = {}
    if mode == "ai":
        for i, s in enumerate(scenes):
            im = ai_picture(s.get("image_prompt") or s.get("caption", ""), seed + i, work, i)
            if im is not None:
                ai_imgs[i] = im.resize((W, int(im.height * W / im.width)), Image.LANCZOS)
        ai_surf = {i: pil_to_surface_fast(im) for i, im in ai_imgs.items()}
    starts, acc = [], 0.0
    for d in durations:
        starts.append(acc)
        acc += d
    total = acc + 1.2  # end card
    n = int(total * FPS)
    video = work / "cartoon_silent.mp4"
    proc = subprocess.Popen(["ffmpeg", "-nostdin", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "bgra",
                             "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-", "-c:v", "libx264", "-preset", "veryfast",
                             "-crf", "21", "-pix_fmt", "yuv420p", str(video)], stdin=subprocess.PIPE)
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, W, H)
    c = cairo.Context(surf)
    for f in range(n):
        t = f / FPS
        i = max(k for k in range(len(scenes)) if starts[k] <= t) if t < acc else len(scenes) - 1
        s = scenes[i]
        lt = t - starts[i]
        dur = durations[i]
        end_card = t >= acc
        c.save()
        # gentle camera push-in per scene
        z = 1.0 + 0.04 * min(1, lt / max(dur, 0.1))
        c.translate(W / 2, H / 2)
        c.scale(z, z)
        c.translate(-W / 2, -H / 2)
        if i in ai_imgs:
            c.set_source_rgb(*hexc("#FFF3E0"))
            c.paint()
            c.set_source_surface(ai_surf[i], 0, 560)
            c.paint()
        else:
            draw_background(c, s.get("setting", "shop"), t, seed + i)
            left, right = norm_char(s.get("left")), norm_char(s.get("right"))
            spk = s.get("speaker", "left")
            enter = min(1, lt / 0.35) if i == 0 or s.get("left") != scenes[i - 1].get("left") else 1
            ease = 1 - (1 - enter) ** 3
            talk_on = (int(t * 8) % 2 == 0) and lt < dur - 0.2
            blink = (t % 3.1) < 0.12
            shake = 8 * math.sin(t * 40) if s.get("mood_right") == "shocked" and lt < 0.5 else 0
            draw_char(c, left, 290 - (1 - ease) * 500, 1790, 1.0, s.get("mood_left", "happy"),
                      talk_on and spk == "left", blink, t, gesture=spk == "left")
            draw_char(c, right, 800 + (1 - ease) * 500 + shake, 1790, 1.0, s.get("mood_right", "happy"),
                      talk_on and spk == "right", (t % 3.7) < 0.12, t, gesture=spk == "right", flip=True)
        c.restore()
        if end_card:
            c.set_source_rgba(*hexc("#212529"), 0.85)
            c.paint()
            c.set_source_surface(cta, 0, 650)
            c.paint()
        else:
            # headline drops in
            pop = min(1, lt / 0.25)
            c.save()
            c.translate(0, 110 - (1 - pop) * 80)
            c.set_source_surface(heads[i], 0, 0)
            c.paint_with_alpha(pop)
            c.restore()
            if bubbles[i] is not None and lt > 0.25:
                bp = min(1, (lt - 0.25) / 0.2)
                sc = 0.6 + 0.4 * (1 - (1 - bp) ** 2)
                c.save()
                c.translate(W / 2, 600 + 210)
                c.scale(sc, sc)
                c.translate(-W / 2, -210)
                c.set_source_surface(bubbles[i], 0, 0)
                c.paint_with_alpha(bp)
                c.restore()
        c.set_source_surface(brand, 0, H - 170)
        c.paint()
        surf.flush()
        proc.stdin.write(bytes(surf.get_data()))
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
