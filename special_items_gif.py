from __future__ import annotations

import math
from io import BytesIO
from pathlib import Path
from typing import Optional
from PIL import Image, ImageDraw, ImageFont, ImageFilter

WIDTH, HEIGHT = 1040, 560

BG = (25, 24, 35, 255)
PANEL = (31, 29, 45, 255)
PANEL_INNER = (36, 33, 53, 255)
BORDER = (74, 57, 111, 255)
PURPLE = (151, 91, 255, 255)
PURPLE_LIGHT = (190, 151, 255, 255)
TEXT = (239, 234, 250, 255)
MUTED = (157, 147, 184, 255)
GREEN = (119, 224, 132, 255)
RED = (242, 95, 112, 255)

TOTAL_FRAMES = 28
FRAME_DURATION_MS = 55
DEFAULT_COIN_PATH = "assets/coin.png"


def _font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = (
        [
            "C:/Windows/Fonts/segoeuib.ttf",
            "C:/Windows/Fonts/arialbd.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        ]
        if bold
        else [
            "C:/Windows/Fonts/segoeui.ttf",
            "C:/Windows/Fonts/arial.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        ]
    )
    for path in candidates:
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            pass
    return ImageFont.load_default()


def _rounded(draw: ImageDraw.ImageDraw, box, radius: int, fill, outline=None, width: int = 1):
    draw.rounded_rectangle(box, radius=radius, fill=fill, outline=outline, width=width)


def _draw_sparkle(draw: ImageDraw.ImageDraw, cx: int, cy: int, r: int, fill):
    inner = max(2, int(r * 0.28))
    points = [
        (cx, cy - r), (cx + inner, cy - inner),
        (cx + r, cy), (cx + inner, cy + inner),
        (cx, cy + r), (cx - inner, cy + inner),
        (cx - r, cy), (cx - inner, cy - inner),
    ]
    draw.polygon(points, fill=fill)


def _draw_coin_fallback(canvas: Image.Image, cx: int, cy: int, radius: int):
    """Резервная векторная отрисовка монеты, если PNG-исходник не найден."""
    scale = 4
    size = radius * 2 * scale
    coin_img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(coin_img)

    c = size // 2
    r_outer = size // 2 - 2
    ring_w = max(4, int(r_outer * 0.20))

    d.ellipse(
        (c - r_outer, c - r_outer, c + r_outer, c + r_outer),
        fill=(115, 115, 115, 255),
        outline=(192, 192, 192, 255),
        width=ring_w,
    )

    r_inner = r_outer - ring_w
    r_main = int(r_inner * 0.88)
    r_diag = int(r_inner * 0.54)
    r_base = max(4, int(r_inner * 0.17))

    points = []
    for k in range(16):
        angle = math.radians(k * 22.5 - 90)
        if k % 4 == 0:
            r = r_main
        elif k % 2 == 0:
            r = r_diag
        else:
            r = r_base
        points.append((c + math.cos(angle) * r, c + math.sin(angle) * r))

    d.polygon(points, fill=(255, 255, 255, 255))
    coin_resized = coin_img.resize((radius * 2, radius * 2), Image.Resampling.LANCZOS)
    canvas.alpha_composite(coin_resized, (cx - radius, cy - radius))


def _paste_coin_icon(canvas: Image.Image, cx: int, cy: int, radius: int = 10, coin_path: Optional[str] = DEFAULT_COIN_PATH):
    """Вставляет исходник монеты (с автообрезкой по кругу, если у PNG непрозрачный фон)."""
    if coin_path and Path(coin_path).is_file():
        coin = Image.open(coin_path).convert("RGBA")
        w, h = coin.size
        corners = [
            coin.getpixel((0, 0)),
            coin.getpixel((w - 1, 0)),
            coin.getpixel((0, h - 1)),
            coin.getpixel((w - 1, h - 1)),
        ]
        if all(c[3] > 200 for c in corners):
            mask = Image.new("L", (w, h), 0)
            md = ImageDraw.Draw(mask)
            pad = int(min(w, h) * 0.03)
            md.ellipse((pad, pad, w - pad, h - pad), fill=255)
            coin.putalpha(mask)

        coin = coin.resize((radius * 2, radius * 2), Image.Resampling.LANCZOS)
        canvas.alpha_composite(coin, (cx - radius, cy - radius))
        return

    _draw_coin_fallback(canvas, cx, cy, radius)


def _draw_up_arrow(draw: ImageDraw.ImageDraw, cx: int, cy: int, size: int, fill):
    w = size // 2
    shaft = max(2, size // 5)
    points = [
        (cx, cy - w), (cx + w, cy), (cx + shaft, cy),
        (cx + shaft, cy + w), (cx - shaft, cy + w),
        (cx - shaft, cy), (cx - w, cy),
    ]
    draw.polygon(points, fill=fill)


def _wrap_text(draw, text: str, font, max_width: int) -> list[str]:
    words = str(text).split()
    lines, line = [], ""
    for word in words:
        candidate = word if not line else f"{line} {word}"
        if draw.textbbox((0, 0), candidate, font=font)[2] <= max_width:
            line = candidate
        else:
            if line:
                lines.append(line)
            line = word
    if line:
        lines.append(line)
    return lines


def _draw_wrapped(draw, text: str, xy: tuple[int, int], font, fill, max_width: int, line_gap: int = 6, max_lines: int = 3):
    x, y = xy
    lines = _wrap_text(draw, text, font, max_width)[:max_lines]
    line_height = draw.textbbox((0, 0), "Аg", font=font)[3] + line_gap
    for line in lines:
        draw.text((x, y), line, font=font, fill=fill)
        y += line_height


def _fit_single_line(draw, text: str, max_width: int, start_size: int, min_size: int = 12, bold: bool = True):
    for size in range(start_size, min_size - 1, -1):
        font = _font(size, bold=bold)
        if draw.textbbox((0, 0), text, font=font)[2] <= max_width:
            return font
    return _font(min_size, bold=bold)


def _prepare_art(asset_path: Optional[str], box_w: int, box_h: int) -> tuple[Image.Image, Image.Image]:
    if asset_path and Path(asset_path).is_file():
        art = Image.open(asset_path).convert("RGBA")
        art.thumbnail((box_w, box_h), Image.Resampling.LANCZOS)
    else:
        art = Image.new("RGBA", (150, 150), (0, 0, 0, 0))
        d = ImageDraw.Draw(art)
        d.ellipse((10, 10, 140, 140), fill=(75, 43, 119, 210), outline=PURPLE, width=4)
        d.text((75, 75), "PNG", font=_font(28, True), fill=PURPLE_LIGHT, anchor="mm")

    glow = Image.new("RGBA", (art.width + 60, art.height + 60), (0, 0, 0, 0))
    alpha_canvas = Image.new("L", glow.size, 0)
    alpha_canvas.paste(art.getchannel("A"), (30, 30))
    blurred = alpha_canvas.filter(ImageFilter.GaussianBlur(18)).point(lambda p: int(p * 0.65))
    glow.paste((158, 82, 255, 255), (0, 0), mask=blurred)
    return art, glow


def _build_static_base(
    *,
    name: str,
    description: str,
    level: int,
    current_effect: str,
    next_level: Optional[int],
    next_effect: Optional[str],
    upgrade_cost: Optional[int],
    balance: int,
    coin_path: Optional[str] = DEFAULT_COIN_PATH,
) -> tuple[Image.Image, dict]:
    canvas = Image.new("RGBA", (WIDTH, HEIGHT), BG)
    draw = ImageDraw.Draw(canvas)

    glow = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse((650, -250, 1220, 320), fill=(91, 43, 158, 55))
    gd.ellipse((-220, 320, 360, 780), fill=(91, 43, 158, 35))
    canvas.alpha_composite(glow.filter(ImageFilter.GaussianBlur(80)))

    pad = 24
    card_x1, card_y1 = pad, pad
    card_x2, card_y2 = WIDTH - pad, HEIGHT - pad
    _rounded(draw, (card_x1, card_y1, card_x2, card_y2), 20, PANEL, BORDER, 2)

    art_x1, art_y1 = card_x1 + 22, card_y1 + 22
    art_x2, art_y2 = art_x1 + 330, card_y2 - 76
    _rounded(draw, (art_x1, art_y1, art_x2, art_y2), 16, PANEL_INNER, (63, 48, 94, 255), 2)

    rx = art_x2 + 30
    right_max_w = card_x2 - rx - 26
    name_font = _fit_single_line(draw, name, right_max_w, 36, 22, True)
    draw.text((rx, card_y1 + 24), name, font=name_font, fill=TEXT)

    badge_rect = (rx, card_y1 + 74, rx + 196, card_y1 + 106)
    _rounded(draw, badge_rect, 16, (72, 43, 117, 255))
    draw.text((rx + 98, card_y1 + 90), "ОСОБЫЙ ПРЕДМЕТ", font=_font(13, True), fill=PURPLE_LIGHT, anchor="mm")

    _draw_wrapped(draw, description, (rx, card_y1 + 124), _font(18), MUTED, right_max_w, 8, 3)

    sep_y = card_y1 + 232
    draw.line((rx, sep_y, card_x2 - 26, sep_y), fill=BORDER, width=2)

    cur_y = sep_y + 24
    _draw_sparkle(draw, rx + 10, cur_y + 12, 10, PURPLE_LIGHT)
    draw.text((rx + 30, cur_y), f"Текущий уровень: {level}", font=_font(21, True), fill=TEXT)

    eff_label = "Эффект:"
    eff_label_w = draw.textbbox((0, 0), eff_label, font=_font(18))[2]
    draw.text((rx + 30, cur_y + 34), eff_label, font=_font(18), fill=MUTED)
    cur_eff_x = rx + 30 + eff_label_w + 10
    cur_eff_font = _fit_single_line(draw, current_effect, card_x2 - cur_eff_x - 26, 19, 14, True)
    draw.text((cur_eff_x, cur_y + 33), current_effect, font=cur_eff_font, fill=GREEN)

    next_y = cur_y + 84
    if next_level is not None and next_effect is not None:
        draw.text((rx + 30, next_y), f"Следующий уровень: {next_level}", font=_font(21, True), fill=TEXT)
        draw.text((rx + 30, next_y + 34), eff_label, font=_font(18), fill=MUTED)
        next_eff_font = _fit_single_line(draw, next_effect, card_x2 - cur_eff_x - 26, 19, 14, True)
        draw.text((cur_eff_x, next_y + 33), next_effect, font=next_eff_font, fill=GREEN)
    else:
        _draw_sparkle(draw, rx + 10, next_y + 13, 10, PURPLE_LIGHT)
        draw.text((rx + 30, next_y), "Достигнут максимальный уровень", font=_font(21, True), fill=PURPLE_LIGHT)

    # Нижняя плашка со стоимостью, балансом и иконкой монеты
    bar_y1, bar_y2 = card_y2 - 58, card_y2 - 20
    bar_cy = (bar_y1 + bar_y2) // 2
    _rounded(draw, (card_x1 + 22, bar_y1, card_x2 - 22, bar_y2), 12, (38, 34, 54, 255))

    coin_r = 11
    if upgrade_cost is None:
        cost_text = "МАКСИМАЛЬНЫЙ УРОВЕНЬ"
        draw.text((card_x1 + 38, bar_cy), cost_text, font=_font(16, True), fill=PURPLE_LIGHT, anchor="lm")
    else:
        cost_text = f"Стоимость улучшения: {upgrade_cost:,}".replace(",", " ")
        cost_color = PURPLE_LIGHT if balance >= upgrade_cost else RED
        cost_font = _font(16, True)
        cost_x = card_x1 + 38
        draw.text((cost_x, bar_cy), cost_text, font=cost_font, fill=cost_color, anchor="lm")
        cost_w = draw.textbbox((0, 0), cost_text, font=cost_font)[2]
        _paste_coin_icon(canvas, int(cost_x + cost_w + 18), bar_cy, radius=coin_r, coin_path=coin_path)

    balance_text = f"Баланс: {balance:,}".replace(",", " ")
    bal_font = _font(16)
    bal_right_x = card_x2 - 38 - (coin_r * 2 + 8)
    draw.text((bal_right_x, bar_cy), balance_text, font=bal_font, fill=MUTED, anchor="rm")
    _paste_coin_icon(canvas, card_x2 - 38 - coin_r, bar_cy, radius=coin_r, coin_path=coin_path)

    coords = {
        "art_box": (art_x1, art_y1, art_x2, art_y2),
        "arrow_pos": (rx + 10, next_y + 12) if next_level is not None else None,
        "badge_rect": badge_rect,
    }
    return canvas, coords


def render_special_item_gif(
    *,
    name: str,
    description: str,
    level: int,
    current_effect: str,
    next_level: Optional[int],
    next_effect: Optional[str],
    upgrade_cost: Optional[int],
    balance: int,
    asset_path: Optional[str] = None,
    coin_path: Optional[str] = DEFAULT_COIN_PATH,
) -> BytesIO:
    base_canvas, coords = _build_static_base(
        name=name,
        description=description,
        level=level,
        current_effect=current_effect,
        next_level=next_level,
        next_effect=next_effect,
        upgrade_cost=upgrade_cost,
        balance=balance,
        coin_path=coin_path,
    )

    art_x1, art_y1, art_x2, art_y2 = coords["art_box"]
    art_area_w = (art_x2 - art_x1) - 48
    art_area_h = (art_y2 - art_y1) - 76
    art, art_glow = _prepare_art(asset_path, art_area_w, art_area_h)

    center_x = (art_x1 + art_x2) // 2
    center_y = art_y1 + 18 + art_area_h // 2

    particles = [
        (-100, 0.0, 1, 3),
        (-58, 1.4, 2, 2),
        (-22, 2.8, 1, 4),
        (32, 0.7, 1, 3),
        (78, 2.1, 2, 2),
        (110, 3.5, 1, 3),
        (-80, 4.2, 1, 2),
        (58, 5.0, 1, 4),
    ]

    lvl_text = f"Уровень {level}"
    badge_w, badge_h = 220, 36
    badge_y2 = art_y2 - 16
    badge_y1 = badge_y2 - badge_h
    lvl_font = _fit_single_line(ImageDraw.Draw(base_canvas), lvl_text, badge_w - 56, 17, 12, True)

    frames: list[Image.Image] = []

    for i in range(TOTAL_FRAMES):
        t = (i / TOTAL_FRAMES) * 2 * math.pi
        frame = base_canvas.copy()

        pulse = 0.5 + 0.5 * math.sin(t)
        orb_layer = Image.new("RGBA", frame.size, (0, 0, 0, 0))
        od = ImageDraw.Draw(orb_layer)
        orb_r = int(102 + 18 * pulse)
        orb_alpha = int(50 + 35 * pulse)
        od.ellipse(
            (center_x - orb_r, center_y - orb_r, center_x + orb_r, center_y + orb_r),
            fill=(132, 54, 230, orb_alpha),
        )
        frame.alpha_composite(orb_layer.filter(ImageFilter.GaussianBlur(28)))

        p_layer = Image.new("RGBA", frame.size, (0, 0, 0, 0))
        pd = ImageDraw.Draw(p_layer)
        travel_h = art_area_h - 15
        for x_off, phase, mult, pr in particles:
            progress = ((i * mult) / TOTAL_FRAMES + phase / (2 * math.pi)) % 1.0
            py = int((art_y2 - 62) - progress * travel_h)
            px = int(center_x + x_off + math.sin(t + phase) * 8)
            fade = math.sin(progress * math.pi)
            alpha = int(210 * fade)
            pd.ellipse((px - pr, py - pr, px + pr, py + pr), fill=(215, 180, 255, alpha))
            if pr >= 3:
                _draw_sparkle(pd, px, py, pr + 2, (240, 220, 255, int(140 * fade)))
        frame.alpha_composite(p_layer)

        float_y = int(math.sin(t) * 8)
        art_x = center_x - art.width // 2
        art_y = center_y - art.height // 2 + float_y

        glow_x = center_x - art_glow.width // 2
        glow_y = center_y - art_glow.height // 2 + float_y
        glow_mod = art_glow.copy()
        g_alpha = glow_mod.getchannel("A").point(lambda p: int(p * (0.65 + 0.35 * pulse)))
        glow_mod.putalpha(g_alpha)

        frame.alpha_composite(glow_mod, (glow_x, glow_y))
        frame.alpha_composite(art, (art_x, art_y))

        draw = ImageDraw.Draw(frame)

        _rounded(
            draw,
            (center_x - badge_w // 2, badge_y1, center_x + badge_w // 2, badge_y2),
            18,
            (43, 36, 62, 245),
            PURPLE,
            2,
        )
        star_r = 6 + int(2 * pulse)
        _draw_sparkle(draw, center_x - badge_w // 2 + 22, (badge_y1 + badge_y2) // 2, star_r, PURPLE_LIGHT)
        _draw_sparkle(draw, center_x + badge_w // 2 - 22, (badge_y1 + badge_y2) // 2, star_r, PURPLE_LIGHT)
        draw.text((center_x, (badge_y1 + badge_y2) // 2), lvl_text, font=lvl_font, fill=TEXT, anchor="mm")

        if coords["arrow_pos"] is not None:
            ax, ay = coords["arrow_pos"]
            arrow_shift = int(math.sin(t * 2) * 2.5)
            _draw_up_arrow(draw, ax, ay - arrow_shift, 17, PURPLE_LIGHT)

        rgb_frame = frame.convert("RGB")
        quantized = rgb_frame.quantize(colors=256, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
        frames.append(quantized)

    buf = BytesIO()
    frames[0].save(
        buf,
        format="GIF",
        save_all=True,
        append_images=frames[1:],
        duration=FRAME_DURATION_MS,
        loop=0,
        optimize=True,
    )
    buf.seek(0)
    return buf
