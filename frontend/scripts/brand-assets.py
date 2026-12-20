"""Generate every TryNoBot brand asset from ONE geometry definition.

    python frontend/scripts/brand-assets.py [og]   (needs Pillow; `og` = social card only)

Writes into frontend/public/:
  favicon.svg, logo.svg                      vector mark
  icon-192.png, icon-512.png                 PWA / desktop-shortcut icons
  icon-maskable-512.png, apple-touch-icon.png
  og-image.png                               1200x630 social preview card

The mark is a dark rounded tile with a glowing blue->violet border and a bold
"TN" monogram. The monogram is plain geometry (rectangles + one diagonal), not
a font, so the SVG renders identically everywhere and the PNGs match it exactly.
Keep Logo.tsx in step with MARK_SVG below if you change the geometry.
"""
import os
from PIL import Image, ImageDraw, ImageFilter, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
PUBLIC = os.path.normpath(os.path.join(HERE, "..", "public"))

BLUE, VIOLET, CYAN = (37, 99, 235), (124, 58, 237), (6, 182, 212)
TILE_TOP, TILE_BOT = (17, 26, 48), (8, 12, 26)
MONO_TOP, MONO_BOT = (255, 255, 255), (165, 180, 252)

# --- geometry, in a 512x512 box --------------------------------------------
TILE = (14, 14, 498, 498)       # outer edge of the border
BORDER = 12
RADIUS = 120
# Letter polygons (T then N), 52px strokes, cap height 200, centred on x=256.
T_BAR = [(88, 152), (244, 152), (244, 204), (88, 204)]
T_STEM = [(142, 152), (190, 152), (190, 360), (142, 360)]
N_LEFT = [(272, 152), (322, 152), (322, 360), (272, 360)]
N_RIGHT = [(370, 152), (420, 152), (420, 360), (370, 360)]
N_DIAG = [(272, 152), (322, 152), (420, 360), (370, 360)]
LETTERS = [T_BAR, T_STEM, N_LEFT, N_RIGHT, N_DIAG]


def _pts(poly, k=1.0, ox=0, oy=0):
    return " ".join(f"{x * k + ox:g},{y * k + oy:g}" for x, y in poly)


def mark_svg(full_bleed=False, size=None):
    """The mark as an SVG string. full_bleed paints the tile to the edge (for
    maskable / apple-touch icons, which the OS crops itself)."""
    dim = f' width="{size}" height="{size}"' if size else ""
    if full_bleed:
        frame = ('<rect width="512" height="512" fill="url(#tnb-bg)"/>'
                 '<rect x="26" y="26" width="460" height="460" rx="104" fill="none" '
                 'stroke="url(#tnb-ring)" stroke-width="10"/>')
        letters_open, letters_close = '<g transform="translate(256 256) scale(.82) translate(-256 -256)">', "</g>"
    else:
        frame = (f'<rect x="{TILE[0]}" y="{TILE[1]}" width="{TILE[2]-TILE[0]}" height="{TILE[3]-TILE[1]}" '
                 f'rx="{RADIUS}" fill="url(#tnb-ring)"/>'
                 f'<rect x="{TILE[0]+BORDER}" y="{TILE[1]+BORDER}" width="{TILE[2]-TILE[0]-2*BORDER}" '
                 f'height="{TILE[3]-TILE[1]-2*BORDER}" rx="{RADIUS-BORDER}" fill="url(#tnb-bg)"/>')
        letters_open = letters_close = ""
    polys = "".join(f'<polygon points="{_pts(p)}"/>' for p in LETTERS)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512"{dim} role="img" aria-label="TryNoBot">'
        '<title>TryNoBot</title><defs>'
        # Namespaced ids: a bare id collides when several logos are inlined in one page.
        '<linearGradient id="tnb-ring" x1="0" y1="0" x2="1" y2="1">'
        '<stop offset="0" stop-color="#2563eb"/><stop offset=".55" stop-color="#7c3aed"/>'
        '<stop offset="1" stop-color="#06b6d4"/></linearGradient>'
        '<linearGradient id="tnb-bg" x1="0" y1="0" x2="0" y2="1">'
        '<stop offset="0" stop-color="#111a30"/><stop offset="1" stop-color="#080c1a"/></linearGradient>'
        '<linearGradient id="tnb-mono" x1="0" y1="0" x2="0" y2="1">'
        '<stop offset="0" stop-color="#ffffff"/><stop offset="1" stop-color="#a5b4fc"/></linearGradient>'
        '</defs>'
        f'{frame}{letters_open}'
        f'<g fill="url(#tnb-mono)" stroke="url(#tnb-mono)" stroke-width="3" stroke-linejoin="round">{polys}</g>'
        f'{letters_close}</svg>'
    )


# --- raster ------------------------------------------------------------------
def _grad(size, c0, c1, diag=True, vertical=False):
    g = Image.new("RGB", (size, size))
    px = g.load()
    for y in range(size):
        for x in range(size):
            t = (y / size) if vertical else ((x + y) / (2 * size) if diag else x / size)
            px[x, y] = tuple(int(a + (b - a) * t) for a, b in zip(c0, c1))
    return g


def _ring_grad(size):
    """blue -> violet -> cyan diagonal, matching the SVG ring."""
    g = Image.new("RGB", (size, size))
    px = g.load()
    for y in range(size):
        for x in range(size):
            t = (x + y) / (2 * size)
            if t < .55:
                u = t / .55
                c = tuple(int(a + (b - a) * u) for a, b in zip(BLUE, VIOLET))
            else:
                u = (t - .55) / .45
                c = tuple(int(a + (b - a) * u) for a, b in zip(VIOLET, CYAN))
            px[x, y] = c
    return g


def mark_png(px, full_bleed=False, glow=False):
    """Render the mark at `px` square. Supersampled 4x for clean edges."""
    S = 512 * 4
    k = S / 512

    def scaled(poly, scale=1.0):
        return [((x - 256) * scale + 256) * k for x, y in poly], [((y - 256) * scale + 256) * k for x, y in poly]

    base = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    mask = Image.new("L", (S, S), 0)
    md = ImageDraw.Draw(mask)
    if full_bleed:
        md.rectangle([0, 0, S, S], fill=255)
        bg = _grad(S, TILE_TOP, TILE_BOT, vertical=True).convert("RGBA")
        base.paste(bg, (0, 0), mask)
        ring_mask = Image.new("L", (S, S), 0)
        rd = ImageDraw.Draw(ring_mask)
        rd.rounded_rectangle([26 * k, 26 * k, 486 * k, 486 * k], radius=104 * k, outline=255, width=int(10 * k))
        base.paste(_ring_grad(S), (0, 0), ring_mask)
        ls = .82
    else:
        t = [v * k for v in TILE]
        md.rounded_rectangle(t, radius=RADIUS * k, fill=255)
        base.paste(_ring_grad(S), (0, 0), mask)
        inner = Image.new("L", (S, S), 0)
        ImageDraw.Draw(inner).rounded_rectangle(
            [t[0] + BORDER * k, t[1] + BORDER * k, t[2] - BORDER * k, t[3] - BORDER * k],
            radius=(RADIUS - BORDER) * k, fill=255)
        base.paste(_grad(S, TILE_TOP, TILE_BOT, vertical=True), (0, 0), inner)
        ls = 1.0

    # Monogram: white->lavender vertical gradient through a letters mask.
    lm = Image.new("L", (S, S), 0)
    ld = ImageDraw.Draw(lm)
    for poly in LETTERS:
        xs, ys = scaled(poly, ls)
        ld.polygon(list(zip(xs, ys)), fill=255)
    lm = lm.filter(ImageFilter.MaxFilter(5))        # the SVG's soft 3px rounding
    if glow:
        halo = lm.filter(ImageFilter.GaussianBlur(26 * k / 4))
        glow_layer = Image.new("RGBA", (S, S), (*BLUE, 0))
        glow_layer.putalpha(halo.point(lambda v: int(v * .55)))
        base = Image.alpha_composite(base, glow_layer)
    base.paste(_grad(S, MONO_TOP, MONO_BOT, vertical=True).convert("RGBA"), (0, 0), lm)
    return base.resize((px, px), Image.LANCZOS)


def write(name, data):
    with open(os.path.join(PUBLIC, name), "w", encoding="utf-8", newline="\n") as f:
        f.write(data)
    print("wrote", name)


def save(name, img, **kw):
    img.save(os.path.join(PUBLIC, name), "PNG", optimize=True, **kw)
    print("wrote", name)


# --- OG card -----------------------------------------------------------------
def font(candidates, size):
    for p in candidates:
        try:
            return ImageFont.truetype(p, size)
        except OSError:
            continue
    return ImageFont.load_default()


WIN = "C:/Windows/Fonts/"
SANS_BOLD = [WIN + "segoeuib.ttf", "/usr/share/fonts/truetype/inter-zorin-os/Inter-Bold.ttf",
             "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"]
SANS_BLACK = [WIN + "seguibl.ttf"] + SANS_BOLD
SANS_SEMI = [WIN + "segoeuisb.ttf", WIN + "segoeuib.ttf"] + SANS_BOLD
SANS_REG = [WIN + "segoeui.ttf", "/usr/share/fonts/truetype/inter-zorin-os/Inter-Regular.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"]
MONO_BOLD = [WIN + "consolab.ttf", "/usr/share/fonts/truetype/jetbrains-mono-zorin-os/JetBrainsMono-Bold.ttf"]
MONO_MED = [WIN + "consola.ttf", "/usr/share/fonts/truetype/jetbrains-mono-zorin-os/JetBrainsMono-Medium.ttf"]


def og_card():
    W, H = 1200, 630
    NAVY, NAVY_2 = (9, 14, 28), (15, 24, 48)
    WHITE, MUTED, DIM = (255, 255, 255), (160, 170, 190), (110, 120, 140)
    GREEN, RED = (52, 211, 153), (248, 113, 113)

    img = Image.new("RGB", (W, H), NAVY)
    d = ImageDraw.Draw(img, "RGBA")
    for y in range(H):
        t = y / H
        d.line([(0, y), (W, y)], fill=tuple(int(a + (b - a) * t) for a, b in zip(NAVY, NAVY_2)))
    for x in range(0, W, 40):
        d.line([(x, 0), (x, H)], fill=(255, 255, 255, 6))
    for y in range(0, H, 40):
        d.line([(0, y), (W, y)], fill=(255, 255, 255, 6))

    # Glow behind the mark, right side: blue + violet.
    glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse([760, 70, 1160, 470], fill=(*BLUE, 90))
    gd.ellipse([880, 190, 1240, 550], fill=(*VIOLET, 70))
    glow = glow.filter(ImageFilter.GaussianBlur(70))
    img = Image.alpha_composite(img.convert("RGBA"), glow)

    # The mark, large, on the right.
    big = mark_png(360, glow=True)
    img.alpha_composite(big, (790, 110))
    d = ImageDraw.Draw(img, "RGBA")

    # Wordmark.
    img.alpha_composite(mark_png(64), (72, 58))
    d.text((152, 91), "TryNoBot", font=font(SANS_BOLD, 34), fill=WHITE, anchor="lm")

    # Headline (left column, clear of the mark).
    hf = font(SANS_BLACK, 66)
    d.text((72, 224), "Stop paying for", font=hf, fill=WHITE, anchor="ls")
    d.text((72, 300), "bot clicks on", font=hf, fill=WHITE, anchor="ls")
    d.text((72, 376), "your ads.", font=hf, fill=(96, 140, 255), anchor="ls")

    sf = font(SANS_REG, 25)
    d.text((72, 430), "Score every visitor 0-100 in real time. Block bots",
           font=sf, fill=MUTED, anchor="ls")
    d.text((72, 464), "and click fraud on Google & Microsoft Ads.",
           font=sf, fill=MUTED, anchor="ls")

    chips = [("REAL PEOPLE", "your page", GREEN), ("BOTS", "a decoy", RED), ("VPN / RDP", "blocked", CYAN)]
    x = 72
    lf, vf = font(MONO_BOLD, 15), font(SANS_SEMI, 18)
    for label, value, colour in chips:
        w = max(d.textlength(label, font=lf), d.textlength(value, font=vf)) + 46
        # Translucent fills must go on their own layer and be composited: drawing
        # an RGBA fill straight onto an RGBA image REPLACES the pixels (solid white).
        chip = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        ImageDraw.Draw(chip).rounded_rectangle([x, 512, x + w, 582], radius=14,
                                               fill=(255, 255, 255, 14), outline=(*colour, 120), width=1)
        img = Image.alpha_composite(img, chip)
        d = ImageDraw.Draw(img, "RGBA")
        d.ellipse([x + 20, 530, x + 28, 538], fill=colour)
        d.text((x + 38, 534), label, font=lf, fill=colour, anchor="lm")
        d.text((x + 20, 562), value, font=vf, fill=WHITE, anchor="lm")
        x += w + 14

    d.text((W - 72, 560), "trynobot.com", font=font(MONO_MED, 24), fill=(150, 160, 180), anchor="rm")
    img.convert("RGB").save(os.path.join(PUBLIC, "og-image.png"), "PNG", optimize=True)
    print("wrote og-image.png")


if __name__ == "__main__":
    import sys
    if sys.argv[1:] == ["og"]:          # just the social card (icons are slow to render)
        og_card()
        sys.exit(0)
    write("favicon.svg", mark_svg())
    write("logo.svg", mark_svg(size=512))
    save("icon-512.png", mark_png(512, glow=True))
    save("icon-192.png", mark_png(192, glow=True))
    save("icon-maskable-512.png", mark_png(512, full_bleed=True, glow=True))
    save("apple-touch-icon.png", mark_png(180, full_bleed=True, glow=True))
    og_card()
