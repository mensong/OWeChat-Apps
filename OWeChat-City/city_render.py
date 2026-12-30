"""Shared rendering helpers for the Q-version city map."""

from PIL import Image, ImageDraw, ImageFont

FONT_PATH = r"C:\Windows\Fonts\msyh.ttc"


def get_font(size):
    try:
        return ImageFont.truetype(FONT_PATH, size)
    except OSError:
        return ImageFont.load_default()


def _rgb(value):
    if isinstance(value, str):
        value = value.lstrip("#")
        return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4))
    return tuple(value)


def draw_buildings(image, buildings, origin_x=0, origin_y=0, tile=24):
    """Draw building footprints and name labels onto ``image`` in place.

    ``buildings`` items are dicts with absolute cell coords (x, y, w, h) and
    name/type/colour fields. ``origin_x``/``origin_y`` are the absolute cell
    coords of the image's top-left pixel (used when rendering a cropped area).
    """
    if not buildings:
        return

    # soft drop shadows
    shadow = Image.new("RGBA", image.size, (0, 0, 0, 0))
    sd = ImageDraw.Draw(shadow)
    for b in buildings:
        px = (b["x"] - origin_x) * tile
        py = (b["y"] - origin_y) * tile
        m = 2
        sd.rounded_rectangle(
            [px + m + 2, py + m + 3,
             px + b["w"] * tile - m + 2, py + b["h"] * tile - m + 3],
            radius=5,
            fill=(60, 50, 45, 55),
        )
    image.paste(shadow, (0, 0), shadow)

    # building bodies
    draw = ImageDraw.Draw(image)
    for b in buildings:
        px = (b["x"] - origin_x) * tile
        py = (b["y"] - origin_y) * tile
        pw, ph = b["w"] * tile, b["h"] * tile
        body = _rgb(b["body_color"])
        roof = _rgb(b["roof_color"])
        m = 2
        draw.rounded_rectangle(
            [px + m, py + m, px + pw - m, py + ph - m],
            radius=5, fill=body, outline=roof, width=2,
        )
        draw.rounded_rectangle(
            [px + m + 3, py + m + 3, px + pw - m - 3, py + ph - m - 3],
            radius=4, fill=roof, outline=(255, 255, 255), width=1,
        )
        if b["w"] >= 3 and b["h"] >= 3:
            wr = 2
            for wy in (py + m + 6, py + ph - m - 8):
                for wx in (px + m + 6, px + pw - m - 9):
                    draw.rectangle([wx, wy, wx + wr, wy + wr], fill=(255, 252, 235))

    # name labels on a separate layer so the semi-transparent badges look clean
    labels = Image.new("RGBA", image.size, (0, 0, 0, 0))
    ld = ImageDraw.Draw(labels)

    def fit_font(text, max_w, max_h):
        # Uniform label size as requested; long names may extend past the
        # building footprint, labels are still clamped to the image bounds.
        return get_font(13)

    for b in buildings:
        cx = (b["x"] - origin_x) * tile + b["w"] * tile / 2
        cy = (b["y"] - origin_y) * tile + b["h"] * tile / 2
        label = b.get("label") or b["name"]
        font = fit_font(label, b["w"] * tile - 8, b["h"] * tile - 8)
        multiline = "\n" in label
        if multiline:
            box = ld.multiline_textbbox((0, 0), label, font=font, spacing=2)
        else:
            box = ld.textbbox((0, 0), label, font=font)
        tw, th = box[2] - box[0], box[3] - box[1]
        bw, bh = tw + 8, th + 5
        lx = min(max(cx, bw / 2 + 10), image.width - bw / 2 - 10)
        ly = min(max(cy, bh / 2 + 10), image.height - bh / 2 - 10)
        badge = ((255, 247, 225, 240) if b.get("type") == "commercial"
                 else (255, 255, 255, 240))
        ld.rounded_rectangle(
            [lx - bw / 2, ly - bh / 2, lx + bw / 2, ly + bh / 2],
            radius=4, fill=badge, outline=(90, 90, 90, 200), width=1,
        )
        if multiline:
            ld.multiline_text(
                (lx, ly), label, font=font, fill=(55, 60, 65, 255),
                anchor="mm", align="center", spacing=2,
            )
        else:
            ld.text((lx, ly), label, font=font, fill=(55, 60, 65, 255), anchor="mm")

    image.paste(labels, (0, 0), labels)
