from __future__ import annotations

import math
from io import BytesIO
from pathlib import Path
from typing import Optional

from PIL import Image, ImageDraw, ImageFilter, ImageFont

BASE_DIR = Path(__file__).resolve().parent
ASSETS_DIR = BASE_DIR / "assets"
FONT_REGULAR_PATH = ASSETS_DIR / "arial.ttf"
FONT_BOLD_PATH = ASSETS_DIR / "arialbd.ttf"

WIDTH, HEIGHT = 1040, 560

TEXT = (239, 234, 250, 255)
MUTED = (157, 147, 184, 255)
GREEN_EFFECT = (119, 224, 132, 255)
RED = (242, 95, 112, 255)

TOTAL_FRAMES = 28
FRAME_DURATION_MS = 55
DEFAULT_COIN_PATH = str(ASSETS_DIR / "coin.png")

PALETTES: dict[str, dict] = {
    "purple": {
        "bg": (25, 24, 35, 255),
        "panel": (31, 29, 45, 255),
        "panel_inner": (36, 33, 53, 255),
        "border": (74, 57, 111, 255),
        "art_border": (63, 48, 94, 255),
        "accent": (151, 91, 255, 255),
        "accent_light": (190, 151, 255, 255),
        "text": (239, 234, 250, 255),
        "muted": (157, 147, 184, 255),
        "effect": (119, 224, 132, 255),
        "red": (242, 95, 112, 255),
        "badge_bg": (72, 43, 117, 255),
        "lvl_badge_bg": (43, 36, 62, 245),
        "bottom_bar_bg": (38, 34, 54, 255),
        "bg_glow_1": (91, 43, 158, 55),
        "bg_glow_2": (91, 43, 158, 35),
        "orb_rgb": (132, 54, 230),
        "art_glow_rgb": (158, 82, 255, 255),
        "particle_rgb": (215, 180, 255),
        "sparkle_rgb": (240, 220, 255),
    },
    "green": {
        "bg": (18, 28, 22, 255),
        "panel": (22, 36, 28, 255),
        "panel_inner": (26, 44, 34, 255),
        "border": (46, 96, 66, 255),
        "art_border": (42, 88, 60, 255),
        "accent": (52, 211, 118, 255),
        "accent_light": (134, 239, 172, 255),
        "text": (232, 248, 237, 255),
        "muted": (143, 179, 156, 255),
        "effect": (119, 224, 132, 255),
        "red": (242, 95, 112, 255),
        "badge_bg": (28, 66, 44, 255),
        "lvl_badge_bg": (24, 48, 35, 245),
        "bottom_bar_bg": (25, 42, 32, 255),
        "bg_glow_1": (34, 139, 78, 55),
        "bg_glow_2": (26, 112, 62, 35),
        "orb_rgb": (46, 196, 108),
        "art_glow_rgb": (64, 214, 124, 255),
        "particle_rgb": (167, 243, 194),
        "sparkle_rgb": (210, 252, 224),
    },
    "crimson": {
        "bg": (31, 18, 22, 255),
        "panel": (40, 23, 28, 255),
        "panel_inner": (48, 27, 34, 255),
        "border": (112, 48, 64, 255),
        "art_border": (96, 42, 56, 255),
        "accent": (239, 68, 98, 255),
        "accent_light": (253, 164, 175, 255),
        "text": (252, 236, 239, 255),
        "muted": (188, 146, 155, 255),
        "effect": (134, 239, 172, 255),
        "red": (248, 113, 113, 255),
        "badge_bg": (92, 30, 45, 255),
        "lvl_badge_bg": (56, 26, 35, 245),
        "bottom_bar_bg": (46, 25, 32, 255),
        "bg_glow_1": (168, 36, 68, 55),
        "bg_glow_2": (132, 28, 54, 35),
        "orb_rgb": (225, 52, 86),
        "art_glow_rgb": (244, 63, 94, 255),
        "particle_rgb": (254, 205, 211),
        "sparkle_rgb": (255, 228, 230),
    },
    "cyan": {
        "bg": (16, 26, 33, 255),
        "panel": (21, 34, 43, 255),
        "panel_inner": (25, 41, 52, 255),
        "border": (44, 88, 114, 255),
        "art_border": (38, 78, 102, 255),
        "accent": (34, 211, 238, 255),
        "accent_light": (165, 243, 252, 255),
        "text": (232, 248, 252, 255),
        "muted": (142, 178, 192, 255),
        "effect": (119, 224, 132, 255),
        "red": (242, 95, 112, 255),
        "badge_bg": (24, 64, 84, 255),
        "lvl_badge_bg": (22, 45, 58, 245),
        "bottom_bar_bg": (23, 39, 50, 255),
        "bg_glow_1": (24, 134, 168, 55),
        "bg_glow_2": (20, 108, 138, 35),
        "orb_rgb": (28, 192, 222),
        "art_glow_rgb": (34, 211, 238, 255),
        "particle_rgb": (186, 230, 253),
        "sparkle_rgb": (224, 242, 254),
    },
    "gold": {
        "bg": (31, 26, 16, 255),
        "panel": (40, 33, 20, 255),
        "panel_inner": (48, 39, 24, 255),
        "border": (115, 88, 38, 255),
        "art_border": (98, 75, 32, 255),
        "accent": (245, 185, 48, 255),
        "accent_light": (253, 224, 130, 255),
        "text": (252, 246, 228, 255),
        "muted": (188, 172, 134, 255),
        "effect": (134, 239, 172, 255),
        "red": (242, 95, 112, 255),
        "badge_bg": (92, 68, 24, 255),
        "lvl_badge_bg": (56, 45, 22, 245),
        "bottom_bar_bg": (46, 37, 22, 255),
        "bg_glow_1": (175, 126, 28, 55),
        "bg_glow_2": (140, 100, 22, 35),
        "orb_rgb": (235, 172, 36),
        "art_glow_rgb": (245, 185, 48, 255),
        "particle_rgb": (254, 240, 138),
        "sparkle_rgb": (254, 249, 195),
    },
}

ITEM_THEMES: dict[str, str] = {
    "8": "green",
    "parasite": "green",
    "паразит": "green",
}


def _resolve_theme_name(
    *,
    theme: Optional[str] = None,
    item_id: Optional[str] = None,
    name: Optional[str] = None,
    is_parasite: bool = False,
) -> str:
    if isinstance(theme, str) and theme.strip():
        t = theme.strip().lower()
        if t == "default":
            return "purple"
        if t in PALETTES:
            return t

    if is_parasite:
        return "green"

    clean_id = (item_id or "").strip().lower()
    if clean_id and clean_id in ITEM_THEMES:
        mapped = ITEM_THEMES[clean_id]
        if mapped in PALETTES:
            return mapped

    clean_name = (name or "").strip().lower()
    if clean_name:
        if clean_name in ITEM_THEMES and ITEM_THEMES[clean_name] in PALETTES:
            return ITEM_THEMES[clean_name]
        for key, mapped in ITEM_THEMES.items():
            if key and key in clean_name and mapped in PALETTES:
                return mapped

    return "purple"


def _get_palette(
    *,
    theme: Optional[str] = None,
    item_id: Optional[str] = None,
    name: Optional[str] = None,
    is_parasite: bool = False,
) -> tuple[str, dict]:
    theme_key = _resolve_theme_name(theme=theme, item_id=item_id, name=name, is_parasite=is_parasite)
    base = PALETTES["purple"]
    chosen = PALETTES.get(theme_key, base)
    merged = {**base, **chosen}
    return theme_key, merged


def _font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = (
        [
            FONT_BOLD_PATH,
            FONT_REGULAR_PATH,
            Path("C:/Windows/Fonts/segoeuib.ttf"),
            Path("C:/Windows/Fonts/arialbd.ttf"),
            Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
        ]
        if bold
        else [
            FONT_REGULAR_PATH,
            FONT_BOLD_PATH,
            Path("C:/Windows/Fonts/segoeui.ttf"),
            Path("C:/Windows/Fonts/arial.ttf"),
            Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
        ]
    )
    for path in candidates:
        try:
            if path.is_file():
                return ImageFont.truetype(str(path), size)
        except OSError:
            pass
    return ImageFont.load_default()


def _resolve_coin_path(coin_path: Optional[str]) -> Optional[Path]:
    if not coin_path:
        default = Path(DEFAULT_COIN_PATH)
        return default if default.is_file() else None
    p = Path(coin_path)
    if p.is_file():
        return p
    rel = BASE_DIR / coin_path
    if rel.is_file():
        return rel
    default = Path(DEFAULT_COIN_PATH)
    return default if default.is_file() else None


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


def _paste_coin_icon(
    canvas: Image.Image,
    cx: int,
    cy: int,
    radius: int = 10,
    coin_path: Optional[str] = DEFAULT_COIN_PATH,
):
    resolved = _resolve_coin_path(coin_path)
    if resolved is not None:
        coin = Image.open(resolved).convert("RGBA")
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


def _draw_wrapped(
    draw,
    text: str,
    xy: tuple[int, int],
    font,
    fill,
    max_width: int,
    line_gap: int = 6,
    max_lines: int = 3,
):
    x, y = xy
    lines = _wrap_text(draw, text, font, max_width)[:max_lines]
    line_height = draw.textbbox((0, 0), "Аg", font=font)[3] + line_gap
    for line in lines:
        draw.text((x, y), line, font=font, fill=fill)
        y += line_height


def _fit_single_line(
    draw,
    text: str,
    max_width: int,
    start_size: int,
    min_size: int = 12,
    bold: bool = True,
):
    safe_w = max(40, int(max_width))
    for size in range(start_size, min_size - 1, -1):
        font = _font(size, bold=bold)
        if draw.textbbox((0, 0), text, font=font)[2] <= safe_w:
            return font
    return _font(min_size, bold=bold)


def _prepare_art(
    asset_path: Optional[str],
    box_w: int,
    box_h: int,
    palette: dict,
) -> tuple[Image.Image, Image.Image]:
    resolved_art: Optional[Path] = None
    if asset_path:
        p = Path(asset_path)
        if p.is_file():
            resolved_art = p
        else:
            rel = BASE_DIR / asset_path
            if rel.is_file():
                resolved_art = rel

    if resolved_art is not None:
        art = Image.open(resolved_art).convert("RGBA")
        art.thumbnail((box_w, box_h), Image.Resampling.LANCZOS)
    else:
        art = Image.new("RGBA", (150, 150), (0, 0, 0, 0))
        d = ImageDraw.Draw(art)
        d.ellipse((10, 10, 140, 140), fill=palette["badge_bg"], outline=palette["accent"], width=4)
        d.text((75, 75), "PNG", font=_font(28, True), fill=palette["accent_light"], anchor="mm")

    glow = Image.new("RGBA", (art.width + 60, art.height + 60), (0, 0, 0, 0))
    alpha_canvas = Image.new("L", glow.size, 0)
    alpha_canvas.paste(art.getchannel("A"), (30, 30))
    blurred = alpha_canvas.filter(ImageFilter.GaussianBlur(18)).point(lambda p: int(p * 0.65))
    glow.paste(palette["art_glow_rgb"], (0, 0), mask=blurred)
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
    cost_label: Optional[str],
    balance: int,
    palette: dict,
    is_parasite: bool = False,
    is_vip: bool = False,
    coin_path: Optional[str] = DEFAULT_COIN_PATH,
) -> tuple[Image.Image, dict]:
    canvas = Image.new("RGBA", (WIDTH, HEIGHT), palette["bg"])
    draw = ImageDraw.Draw(canvas)

    glow = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse((650, -250, 1220, 320), fill=palette["bg_glow_1"])
    gd.ellipse((-220, 320, 360, 780), fill=palette["bg_glow_2"])
    canvas.alpha_composite(glow.filter(ImageFilter.GaussianBlur(80)))

    pad = 24
    card_x1, card_y1 = pad, pad
    card_x2, card_y2 = WIDTH - pad, HEIGHT - pad
    _rounded(draw, (card_x1, card_y1, card_x2, card_y2), 20, palette["panel"], palette["border"], 2)

    art_x1, art_y1 = card_x1 + 22, card_y1 + 22
    art_x2, art_y2 = art_x1 + 330, card_y2 - 76
    _rounded(draw, (art_x1, art_y1, art_x2, art_y2), 16, palette["panel_inner"], palette["art_border"], 2)

    rx = art_x2 + 30
    right_max_w = card_x2 - rx - 26
    name_font = _fit_single_line(draw, name, right_max_w, 36, 22, True)
    draw.text((rx, card_y1 + 24), name, font=name_font, fill=palette["text"])

    badge_rect = (rx, card_y1 + 74, rx + 196, card_y1 + 106)
    _rounded(draw, badge_rect, 16, palette["badge_bg"])
    draw.text(
        (rx + 98, card_y1 + 90),
        "ОСОБЫЙ ПРЕДМЕТ",
        font=_font(13, True),
        fill=palette["accent_light"],
        anchor="mm",
    )

    _draw_wrapped(draw, description, (rx, card_y1 + 124), _font(18), palette["muted"], right_max_w, 8, 3)

    sep_y = card_y1 + 232
    draw.line((rx, sep_y, card_x2 - 26, sep_y), fill=palette["border"], width=2)

    cur_y = sep_y + 24
    _draw_sparkle(draw, rx + 10, cur_y + 12, 10, palette["accent_light"])
    draw.text((rx + 30, cur_y), "Бонус роли" if is_vip else f"Текущий уровень: {level}", font=_font(21, True), fill=palette["text"])

    eff_label = "Эффект:"
    eff_label_font = _font(18)
    eff_label_w = draw.textbbox((0, 0), eff_label, font=eff_label_font)[2]
    draw.text((rx + 30, cur_y + 34), eff_label, font=eff_label_font, fill=palette["muted"])
    cur_eff_x = rx + 30 + eff_label_w + 10
    cur_eff_font = _fit_single_line(draw, current_effect, card_x2 - cur_eff_x - 26, 19, 13, True)
    draw.text((cur_eff_x, cur_y + 33), current_effect, font=cur_eff_font, fill=palette["effect"])

    next_y = cur_y + 84
    if is_vip:
        _draw_sparkle(draw,rx+10,next_y+12,10,palette["accent_light"])
        draw.text((rx+30,next_y),"Награды за квесты",font=_font(21,True),fill=palette["text"])
        draw.text((rx+30,next_y+33),"+25% при получении. С донатом не складывается.",font=_font(17),fill=palette["effect"])
    elif next_level is not None and next_effect is not None:
        draw.text((rx + 30, next_y), f"Следующий уровень: {next_level}", font=_font(21, True), fill=palette["text"])
        draw.text((rx + 30, next_y + 34), eff_label, font=eff_label_font, fill=palette["muted"])
        next_eff_font = _fit_single_line(draw, next_effect, card_x2 - cur_eff_x - 26, 19, 13, True)
        draw.text((cur_eff_x, next_y + 33), next_effect, font=next_eff_font, fill=palette["effect"])
    else:
        _draw_sparkle(draw, rx + 10, next_y + 13, 10, palette["accent_light"])
        draw.text((rx + 30, next_y), "Достигнут максимальный уровень", font=_font(21, True), fill=palette["accent_light"])

    bar_y1, bar_y2 = card_y2 - 58, card_y2 - 20
    bar_cy = (bar_y1 + bar_y2) // 2
    _rounded(draw, (card_x1 + 22, bar_y1, card_x2 - 22, bar_y2), 12, palette["bottom_bar_bg"])

    coin_r = 11
    if upgrade_cost is None:
        cost_text = "ДЕЙСТВУЕТ, ПОКА ЕСТЬ РОЛЬ" if is_vip else "МАКСИМАЛЬНЫЙ УРОВЕНЬ"
        draw.text(
            (card_x1 + 38, bar_cy),
            cost_text,
            font=_font(16, True),
            fill=palette["accent_light"],
            anchor="lm",
        )
    else:
        default_prefix = "До нового уровня:" if is_parasite else "Стоимость улучшения:"
        prefix = (cost_label or default_prefix).rstrip()
        cost_text = f"{prefix} {upgrade_cost:,}".replace(",", " ")
        if is_parasite:
            cost_color = palette["accent_light"]
        else:
            cost_color = palette["accent_light"] if balance >= upgrade_cost else palette["red"]
        cost_font = _font(16, True)
        cost_x = card_x1 + 38
        draw.text((cost_x, bar_cy), cost_text, font=cost_font, fill=cost_color, anchor="lm")
        cost_w = draw.textbbox((0, 0), cost_text, font=cost_font)[2]
        _paste_coin_icon(canvas, int(cost_x + cost_w + 18), bar_cy, radius=coin_r, coin_path=coin_path)

    balance_text = f"Баланс: {balance:,}".replace(",", " ")
    bal_font = _font(16)
    bal_right_x = card_x2 - 38 - (coin_r * 2 + 8)
    draw.text((bal_right_x, bar_cy), balance_text, font=bal_font, fill=palette["muted"], anchor="rm")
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
    cost_label: Optional[str] = None,
    bottom_left_label: Optional[str] = None,
    theme: Optional[str] = None,
    item_id: Optional[str] = None,
    is_vip: bool = False,
    is_parasite: bool = False,
) -> BytesIO:
    is_par = bool(is_parasite or ("паразит" in (name or "").strip().lower()))
    theme_key, palette = _get_palette(theme=theme, item_id=item_id, name=name, is_parasite=is_par)
    is_par_theme = is_par or (theme_key == "green")
    effective_label = cost_label or bottom_left_label

    base_canvas, coords = _build_static_base(
        name=name,
        description=description,
        level=level,
        current_effect=current_effect,
        next_level=next_level,
        next_effect=next_effect,
        upgrade_cost=upgrade_cost,
        cost_label=effective_label,
        balance=balance,
        palette=palette,
        is_parasite=is_par_theme,is_vip=is_vip,
        coin_path=coin_path,
    )

    art_x1, art_y1, art_x2, art_y2 = coords["art_box"]
    art_area_w = (art_x2 - art_x1) - 48
    art_area_h = (art_y2 - art_y1) - 76
    art, art_glow = _prepare_art(asset_path, art_area_w, art_area_h, palette)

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

    lvl_text = "VIP АКТИВЕН" if is_vip else f"Уровень {level}"
    badge_w, badge_h = 220, 36
    badge_y2 = art_y2 - 16
    badge_y1 = badge_y2 - badge_h
    lvl_font = _fit_single_line(ImageDraw.Draw(base_canvas), lvl_text, badge_w - 56, 17, 12, True)

    orb_r_rgb = palette["orb_rgb"][:3]
    p_rgb = palette["particle_rgb"][:3]
    sp_rgb = palette["sparkle_rgb"][:3]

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
            fill=(*orb_r_rgb, orb_alpha),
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
            pd.ellipse((px - pr, py - pr, px + pr, py + pr), fill=(*p_rgb, alpha))
            if pr >= 3:
                _draw_sparkle(pd, px, py, pr + 2, (*sp_rgb, int(140 * fade)))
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
            palette["lvl_badge_bg"],
            palette["accent"],
            2,
        )
        star_r = 6 + int(2 * pulse)
        _draw_sparkle(draw, center_x - badge_w // 2 + 22, (badge_y1 + badge_y2) // 2, star_r, palette["accent_light"])
        _draw_sparkle(draw, center_x + badge_w // 2 - 22, (badge_y1 + badge_y2) // 2, star_r, palette["accent_light"])
        draw.text(
            (center_x, (badge_y1 + badge_y2) // 2),
            lvl_text,
            font=lvl_font,
            fill=palette["text"],
            anchor="mm",
        )

        if coords["arrow_pos"] is not None:
            ax, ay = coords["arrow_pos"]
            arrow_shift = int(math.sin(t * 2) * 2.5)
            _draw_up_arrow(draw, ax, ay - arrow_shift, 17, palette["accent_light"])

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
