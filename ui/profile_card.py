"""Static profile cards. No Discord or SQLite access on rendering threads."""

import io
import math
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

ROOT = Path(__file__).resolve().parents[1] / "assets"
ART = ROOT / "profile"
ICONS = [
    "trend-up",
    "heart",
    "briefcase",
    "scroll",
    "checks",
    "cube",
    "calendar-check",
    "bug",
    "medal",
    "crown",
    "clover",
    "trophy",
    "compass",
    "diamond",
    "star-four",
    "moon",
    "lock-simple",
    "palette",
    "image",
    "eye",
    "circle",
    "shield",
    "coins",
    "chart-bar",
    "stack",
    "paint-brush",
    "gift",
    "lightning",
    "user",
    "check-circle",
    "clock",
    "dice-five",
    "fire",
]
# Label, colour pair, metric, threshold and unlock hint.
ROYAL = "Платина · Бледный король"
PRIME = "Рубин · P-RANK"
PRIME_GOAL = 250000
PALETTE = {
    ROYAL: ("#dce6ff", "#0b1321", "income", 3000000, "Заработайте 3 000 000 за сезон"),
    PRIME: ("#ffdb25", "#120a04", "fund", PRIME_GOAL, "Внесите 250 000 в фонд"),
    "Лаванда": ("#c5b2ff", "#151129", "", 0, "Доступно всем"),
    "Коралл": ("#ff9b94", "#251215", "", 0, "Доступно всем"),
    "Лёд": ("#a2e3ff", "#081e2b", "", 0, "Доступно всем"),
    "Графит": ("#d5d9e3", "#15171c", "", 0, "Доступно всем"),
    "Персик": ("#ffbd91", "#251811", "income", 25000, "Заработайте 25 000 за сезон"),
    "Янтарь": ("#ffb749", "#251704", "income", 100000, "Заработайте 100 000 за сезон"),
    "Изумруд": ("#51eca0", "#011610", "income", 500000, "Заработайте 500 000 за сезон"),
    "Платина": (
        "#e0eeff",
        "#0b111c",
        "income",
        1000000,
        "Заработайте 1 000 000 за сезон",
    ),
    "Сирень": ("#edbaff", "#25152c", "quests", 5, "Выполните 5 квестов"),
    "Фуксия": ("#ff85ca", "#260b21", "quests", 25, "Выполните 25 квестов"),
    "Неон": ("#b6ff62", "#14210b", "quests", 100, "Выполните 100 квестов"),
    "Рубин": ("#ff777e", "#10090b", "fund", 25000, "Внесите 25 000 в фонд"),
    "Бирюза": ("#49ebed", "#042124", "cases", 50, "Откройте 50 кейсов"),
    "Закат": ("#ff9179", "#27132b", "work", 100, "Отработайте 100 смен"),
}
THEMES = {
    **{k: v[:2] for k, v in PALETTE.items()},
    "Классика": ("#8aeed6", "#05191f"),
    "Пират": ("#ffdb72", "#17100e"),
    "Бездна": ("#e8a4ff", "#0e0312"),
    "Сапфир": ("#92bcff", "#081429"),
}
TABS = ("Профиль", "Статистика", "Коллекция", "Оформление")
FIELDS = ("Фон", "Рамка", "Титул", "Акцент", "Витрина", "Паттерн")


def days_text(n):
    suffix = (
        "дней"
        if 11 <= n % 100 <= 14
        else "день"
        if n % 10 == 1
        else "дня"
        if 2 <= n % 10 <= 4
        else "дней"
    )
    return f"{n} {suffix}"


def fmt(n):
    return f"{n:,}".replace(",", " ")


@lru_cache(96)
def font(size, bold):
    try:
        return ImageFont.truetype(
            str(ART / ("Inter_700Bold.ttf" if bold else "Inter_400Regular.ttf")), size
        )
    except OSError:
        return ImageFont.truetype(
            str(ROOT / ("arialbd.ttf" if bold else "arial.ttf")), size
        )


@lru_cache(12)
def asset(path):
    with Image.open(path) as src:
        return src.convert("RGBA")


@lru_cache(8)
def laurels(color):
    # Draw smooth, curved leaves at 4x resolution.
    leaf = Image.new("RGBA", (1040, 736))
    pen = ImageDraw.Draw(leaf)
    for sign in (-1, 1):

        def point(a, r=0, sign=sign):
            return (
                520 + sign * 4 * (102 + r) * math.cos(a),
                368 + 4 * (80 + r) * math.sin(a),
            )

        pen.line([point(-1.04 + j * 0.02) for j in range(111)], fill=color, width=5)
        for j in range(9):
            a = 1 - j * 0.238
            x, y = point(a)
            for lean in (-0.6, 0.6):
                theta = a + lean
                pts = []
                for side in (-1, 1):
                    for step in range(17):
                        t = step / 16 if side == 1 else 1 - step / 16
                        u = 90 * t
                        v = side * 17 * math.sin(math.pi * t) + 9 * t * t
                        pts.append(
                            (
                                x + sign * (math.sin(theta) * u + math.cos(theta) * v),
                                y - math.cos(theta) * u + math.sin(theta) * v,
                            )
                        )
                pen.polygon(pts, color)
    return leaf.resize((260, 184), Image.Resampling.LANCZOS)


# Theme, highlight at the top right, selectable header pattern.
SPECIAL = {
    ROYAL: ("Бледный король", "Сердце пустоты"),
    PRIME: ("ULTRAKILL", "P-2"),
    "Платина": ("Миллионер", "Королевская душа"),
    "Изумруд": ("Капиталист", "Кристалл"),
    "Рубин": ("Машина", "Крылатый рубин"),
    "Пират": ("Пират", "Жетон"),
}

FINISHES = {
    ROYAL: ("#516587", "Короны"),
    PRIME: ("#714304", "P-RANK"),
    "Платина": ("#435675", "Лилии"),
    "Изумруд": ("#006445", "Сферы опыта"),
    "Рубин": ("#760713", "Диагонали"),
    "Пират": ("#69421a", "Золотая россыпь"),
    "Классика": ("#12504f", "Пузыри"),
    "Сапфир": ("#183e81", "Огранка"),
    "Лаванда": ("#503d75", "Веточки"),
    "Коралл": ("#873736", "Чешуя"),
    "Лёд": ("#245773", "Снежинки"),
    "Графит": ("#393f4a", "Штрихи"),
    "Персик": ("#81452e", "Дольки"),
    "Янтарь": ("#885007", "Соты"),
    "Сирень": ("#63346e", "Лепестки"),
    "Фуксия": ("#841d57", "Искры"),
    "Неон": ("#3a6517", "Импульс"),
    "Бирюза": ("#07646d", "Волны"),
    "Закат": ("#963c45", "Горизонт"),
    "Бездна": ("#4d1463", "Орбиты"),
}


def pattern_for(theme):
    return FINISHES[theme][1] if theme in FINISHES else "Круги"


@lru_cache(maxsize=20)
def backdrop(theme):
    base = THEMES[theme][1]
    if theme not in FINISHES:
        return Image.new("RGB", (4, 4), base)
    mask = Image.new("L", (96, 112))
    mask.putdata(
        [
            round(255 * (x / 95) ** 1.65 * max(0, 1 - y / 87) ** 2)
            for y in range(112)
            for x in range(96)
        ]
    )
    return ImageOps.colorize(mask, base, FINISHES[theme][0])


@lru_cache(maxsize=16)
def pattern_mask(name):
    mask = Image.new("L", (600, 348))
    pen = ImageDraw.Draw(mask)
    if name == "Круги":
        for x, y, r in [
            (349, 6, 45),
            (523, 7, 33),
            (453, 75, 34),
            (621, 102, 33),
            (345, 314, 30),
            (452, 296, 34),
            (582, 295, 31),
        ]:
            pen.ellipse((x - r, y - r, x + r, y + r), 54)
        return mask
    for j in range(6):
        for i in range(8):
            x, y = 33 + i * 82 + (j % 2) * 41, 38 + j * 61
            if name in ("Чешуя", "Волны", "Импульс", "Горизонт"):
                x = i * 82
            a = (40, 64, 46, 80, 56)[(i * 3 + j * 2) % 5]
            r = 11 + (i * 7 + j * 11) % 13
            if name == "Пузыри":
                pen.ellipse((x - r, y - r, x + r, y + r), outline=a, width=3)
                pen.ellipse((x + 22, y - 26, x + 30, y - 18), a)
            elif name == "Огранка":
                pen.polygon(
                    [(x, y - r), (x + r, y), (x, y + r), (x - r, y)], outline=a, width=2
                )
                pen.polygon([(x, y - r), (x + r, y), (x, y + r)], a // 2)
            elif name == "Веточки":
                pen.line((x - 10, y + 19, x + 10, y - 19), a, 2)
                for k in (-1, 1):
                    pen.polygon(
                        [(x, y), (x + k * 17, y - k * 5), (x + k * 10, y + k * 3)], a
                    )
            elif name == "Чешуя":
                x += (j % 2) * 41
                pen.arc((x - 41, y - 35, x + 41, y + 35), 0, 180, a, 3)
                pen.arc((x - 33, y - 27, x + 33, y + 27), 0, 180, a // 2, 2)
            elif name in ("Снежинки", "Лепестки", "Искры", "Соты"):
                count = {"Снежинки": 6, "Лепестки": 5, "Искры": 8, "Соты": 6}[name]
                pts = []
                for k in range(count):
                    angle = math.tau * k / count
                    length = (
                        27
                        if name == "Соты"
                        else (5 if name == "Искры" and k % 2 else r)
                    )
                    u, v = (
                        round(length * math.cos(angle)),
                        round(length * math.sin(angle)),
                    )
                    pts.append((x + u, y + v))
                    if name == "Снежинки":
                        pen.line((x, y, x + u, y + v), a, 3)
                        pen.ellipse((x + u - 2, y + v - 2, x + u + 2, y + v + 2), a)
                    if name == "Лепестки":
                        pen.ellipse((x + u - 7, y + v - 7, x + u + 7, y + v + 7), a)
                if name == "Искры":
                    pen.polygon(pts, a)
                if name == "Соты":
                    pen.polygon(pts, outline=a, width=3)
            elif name == "Штрихи":
                for dx in (-10, 0, 10):
                    pen.line((x + dx - 10, y + 16, x + dx + 10, y - 16), a, 4)
            elif name == "Дольки":
                pen.pieslice((x - r, y - r, x + r, y + r), 30, 170, a)
                pen.arc((x - r - 6, y - r - 6, x + r + 6, y + r + 6), 30, 170, a, 3)
            elif name == "Импульс":
                pen.line(
                    [
                        (x, y),
                        (x + 24, y),
                        (x + 37, y - r),
                        (x + 48, y + 12),
                        (x + 58, y),
                        (x + 82, y),
                    ],
                    a,
                    3,
                )
            elif name == "Волны":
                for dy in (0, 10):
                    pen.line(
                        [
                            (x + k, y + dy + round(8 * math.sin(math.tau * k / 82)))
                            for k in range(83)
                        ],
                        a,
                        3,
                    )
            elif name == "Горизонт":
                pen.pieslice((x - r, y - r, x + r, y + r), 180, 360, a)
                for dy in (5, 11, 17):
                    pen.line((x - 27 + dy, y + dy, x + 27 - dy, y + dy), a, 2)
            elif name == "Орбиты":
                pen.ellipse((x - 31, y - 10, x + 31, y + 10), outline=a, width=2)
                pen.ellipse((x - 7, y - 7, x + 7, y + 7), a)
    # Fade near the username, divider and rank text.
    from PIL import ImageChops

    fade = Image.new("L", (60, 35))
    fade.putdata(
        [
            int(
                255
                * min(1, x / 15, (34 - y) / 6)
                * (0.24 if 37 < x < 55 and 8 < y < 26 else 1)
            )
            for y in range(35)
            for x in range(60)
        ]
    )
    return ImageChops.multiply(mask, fade.resize(mask.size, Image.Resampling.BILINEAR))


@lru_cache(maxsize=6)
def ornament_sprite(col, row):
    x, y = 512 * col, 512 * row
    piece = asset(ART / "prestige.png").crop((x, y, x + 512, y + 512))
    size = (350, 348, 335)[col] if row == 0 else (265, 250, 238)[col]
    return piece.resize((size, size), Image.Resampling.LANCZOS)


@lru_cache(maxsize=12)
def slanted(label, size, color, angle=0):
    face = font(size, True)
    stamp = Image.new("RGBA", (int(face.getlength(label)) + size, size * 2))
    ImageDraw.Draw(stamp).text(
        (stamp.width // 2, size), label, anchor="mm", fill=color, font=face
    )
    stamp = stamp.transform(
        stamp.size,
        Image.Transform.AFFINE,
        (1, 0.23, -size * 0.23, 0, 1, 0),
        Image.Resampling.BICUBIC,
    )
    if angle:
        stamp = stamp.rotate(angle, expand=True, resample=Image.Resampling.BICUBIC)
    return stamp.crop(stamp.getbbox())


def prime_pattern(out):
    for x, y, label in [
        (743, 42, "+PARRY"),
        (904, 39, "+ULTRARICOSHOT"),
        (1112, 56, "+FISTFUL OF DOLLAR"),
        (1030, 272, "+PARRY"),
        (1070, 316, "+ULTRARICOSHOT"),
        (839, 319, "+FISTFUL OF DOLLAR"),
        (725, 178, "P"),
        (1001, 67, "P"),
        (1042, 41, "P"),
        (1205, 88, "P"),
        (1161, 283, "P"),
        (1202, 309, "P"),
    ]:
        stamp = slanted(
            label,
            34 if label == "P" else 14,
            (255, 181, 14, 65 if label == "P" else 88),
            14,
        )
        out.paste(stamp, (x - stamp.width // 2, y - stamp.height // 2), stamp)


@lru_cache(maxsize=2)
def prime_art(frame):
    if frame:
        return asset(ART / "prime.png").resize((319, 319), Image.Resampling.LANCZOS)
    card = (
        asset(ART / "p2.webp")
        .crop((7, 7, 547, 532))
        .resize((218, 245), Image.Resampling.LANCZOS)
    )
    mask = Image.new("L", card.size)
    ImageDraw.Draw(mask).polygon(
        [
            (9, 0),
            (208, 0),
            (217, 9),
            (217, 235),
            (208, 244),
            (9, 244),
            (0, 235),
            (0, 9),
        ],
        255,
    )
    card.putalpha(mask)
    return card


@lru_cache(maxsize=3)
def royal_art(part):
    atlas = asset(ART / "royal.png")
    if part == "frame":
        # Separate the trailing tip from the adjacent charm.
        art = atlas.crop((0, 0, 1115, 1024))
        art.paste((0, 0, 0, 0), (1040, 95, 1115, 1024))
        return art.resize((731, 645), Image.Resampling.LANCZOS)
    y = 512 if part == "Сердце пустоты" else 0
    art = atlas.crop((1080, y, 1472, y + 508))
    art.paste((0, 0, 0, 0), (0, 0, 40, 85))
    art = art.resize((208, 268), Image.Resampling.LANCZOS)
    from PIL import ImageFilter

    glow = Image.new("RGBA", (244, 304), (195, 218, 255, 0))
    alpha = Image.new("L", glow.size)
    alpha.paste(art.getchannel("A"), (18, 18))
    glow.putalpha(alpha.filter(ImageFilter.GaussianBlur(10)))
    glow.alpha_composite(art, (18, 18))
    return glow


def header_pattern(g, pattern):
    if pattern == "Короны":
        for i in range(7):
            for j in range(4):
                x, y = 732 + 76 * i, 55 + 76 * j + (i % 2) * 18
                if 980 < x < 1220 and 88 < y < 266:
                    continue
                g.polygon(
                    [
                        (x - 12, y - 17),
                        (x - 6, y + 2),
                        (x, y - 22),
                        (x + 6, y + 2),
                        (x + 12, y - 17),
                        (x + 9, y + 8),
                        (x + 2, y + 8),
                        (x, y + 18),
                        (x - 2, y + 8),
                        (x - 9, y + 8),
                    ],
                    "#ddeaff40",
                )
                g.ellipse((x + 18, y + 14, x + 22, y + 18), "#def0ff88")
        return
    if pattern == "Диагонали":
        for x in range(995, 1250, 50):
            g.polygon([(x, 86), (x + 26, 86), (x + 64, 34), (x + 38, 34)], "#ff282843")
        for x, y in [(742, 93), (743, 316), (918, 312), (730, 227)]:
            g.line((x, y, x + 63, y - 63), "#ff273968", 4)
            g.line((x + 15, y, x + 55, y - 40), "#ff273944", 2)
    elif pattern == "Сферы опыта":
        for x, y in [
            (749, 75),
            (746, 284),
            (964, 99),
            (951, 267),
            (1160, 306),
            (1080, 49),
            (741, 183),
            (1201, 72),
        ]:
            if x % 3:
                for r, a in [(24, 25), (16, 69), (10, 160), (5, 221)]:
                    g.rounded_rectangle(
                        (x - r, y - r, x + r, y + r), r // 2, fill=(147, 255, 54, a)
                    )
            else:
                g.rectangle((x - 9, y - 2, x + 9, y + 2), "#86ffaf99")
                g.rectangle((x - 2, y - 9, x + 2, y + 9), "#86ffaf99")
    elif pattern == "Лилии":
        for j in range(4):
            for i in range(9):
                x, y = 738 + 65 * i + j % 2 * 30, 58 + j * 79
                if 980 < x < 1225 and 90 < y < 258:
                    continue
                pts = [
                    (0, -22),
                    (5, -7),
                    (3, 0),
                    (11, -6),
                    (16, 2),
                    (6, 2),
                    (0, 21),
                    (-6, 2),
                    (-16, 2),
                    (-11, -6),
                    (-3, 0),
                    (-5, -7),
                ]
                g.polygon(
                    [(x + a, y + b) for a, b in pts],
                    (204, 222, 255, 32 + 15 * ((i + j) % 3)),
                )
    elif pattern == "Золотая россыпь":
        for x, y, r in [
            (1020, 28, 44),
            (1190, 53, 30),
            (1230, 285, 38),
            (1050, 320, 45),
            (745, 48, 23),
            (965, 290, 20),
        ]:
            g.ellipse((x - r, y - r, x + r, y + r), "#ffbd3538")
        for x, y in [(719, 282), (964, 65), (1162, 301), (1000, 92)]:
            g.polygon(
                [
                    (x, y - 15),
                    (x + 3, y - 3),
                    (x + 12, y),
                    (x + 3, y + 3),
                    (x, y + 15),
                    (x - 3, y + 3),
                    (x - 12, y),
                    (x - 3, y - 3),
                ],
                "#ffdf83",
            )


def draw(data, avatar, tab, style, period=0, page=0):
    accent = THEMES[style["Акцент"]][0]
    bg = THEMES[style["Фон"]][1]
    out = backdrop(style["Фон"]).resize((1254, 1500), Image.Resampling.BILINEAR)
    g = ImageDraw.Draw(out, "RGBA")
    white, muted = "#fafafa", "#dbd8df"

    def text(x, y, value, size=34, color=white, width=530, anchor="lm", bold=True):
        value = str(value).replace("\n", " ")[:80]
        while size > 23 and font(size, bold).getlength(value) > width:
            size -= 1
        face = font(size, bold)
        if face.getlength(value) > width:
            while value and face.getlength(value + "…") > width:
                value = value[:-1]
            value += "…"
        g.text((x, y), value, font=face, anchor=anchor, fill=color)

    def paste(image, x, y, w, h=None):
        icon = image.resize((w, h or w), Image.Resampling.LANCZOS)
        out.paste(icon, (x - w // 2, y - (h or w) // 2), icon)

    def icon(name, x, y, w=42, color=accent):
        j = ICONS.index(name) * 96
        mask = asset(ART / "phosphor.png").crop((j, 0, j + 96, 96))
        tint = Image.new("RGBA", mask.size, color)
        tint.putalpha(mask.getchannel("A"))
        paste(tint, x, y, w)

    def line(y):
        g.line((52, y, 1202, y), fill=accent + "94", width=2)

    def money(y, labels, values):
        for j, (label, n) in enumerate(zip(labels, values)):
            value = fmt(n)
            size = 46
            while size > 24 and font(size, True).getlength(value) > 303:
                size -= 1
            w = min(303, round(font(size, True).getlength(value)))
            x = (90 if frame == ROYAL else 52, 627 - (w + 56) // 2, 1202 - w - 56)[j]
            text(
                x,
                y + 30,
                label,
                30,
                "#e8dcc5" if style["Фон"] == "Пират" else muted,
                bold=False,
            )
            text(x, y + 82, value, size, width=303)
            paste(asset(ART / "silver.png"), x + w + 34, y + 82, 40)

    try:
        trim = asset(ART / "trim.png")
    except OSError:
        trim = None

    def ornament(box):
        piece = trim.crop(box)
        out.paste(piece, box[:2], piece)

    pattern = style.get("Паттерн", pattern_for(style["Фон"]))
    if pattern in {FINISHES[t][1] for t in SPECIAL}:
        clean = out.crop((0, 0, 970, 348)) if style["Витрина"] == "Нет" else None
        if pattern == "P-RANK":
            prime_pattern(out)
        else:
            header_pattern(g, pattern)
        if clean is not None:
            out.paste(clean, (0, 0))
    elif pattern != "Нет":
        out.paste(THEMES[style["Фон"]][0], (654, 0, 1254, 348), pattern_mask(pattern))
    x, y = 195, 177
    radius = 113 if style["Рамка"] == "Пират" else 128
    if radius == 113:
        x = 209
    frame = style["Рамка"]
    edge = THEMES[frame][0]
    sprite_cols = {"Платина": 0, "Изумруд": 1, "Рубин": 2}
    if frame == ROYAL:
        x, y, radius = 192, 194, 103
    elif frame == PRIME:
        radius = 93
    elif frame in sprite_cols:
        x, y, radius = {
            "Платина": (206, 189, 111),
            "Изумруд": (193, 177, 113),
            "Рубин": (188, 174, 99),
        }[frame]
    else:
        g.ellipse(
            (x - radius - 7, y - radius - 7, x + radius + 7, y + radius + 7), fill=edge
        )
    try:
        with Image.open(io.BytesIO(avatar)) as src:
            face = ImageOps.fit(src.convert("RGB"), (radius * 2, radius * 2))
        mask = Image.new("L", face.size)
        ImageDraw.Draw(mask).ellipse((0, 0, radius * 2 - 1, radius * 2 - 1), 255)
        out.paste(face, (x - radius, y - radius), mask)
    except (OSError, ValueError):
        g.ellipse((x - radius, y - radius, x + radius, y + radius), bg)
        icon("user", x, y, 128, edge)
    if frame == PRIME:
        paste(prime_art(True), 195, 177, 319)
    elif frame in sprite_cols:
        art = ornament_sprite(sprite_cols[frame], 0)
        out.paste(art, (195 - art.width // 2, 177 - art.height // 2), art)
    if frame == "Пират" and trim:
        ornament((40, 20, 370, 335))
    if frame == "Бездна":
        for cx, cy in [(98, 223), (128, 262), (166, 292)]:
            icon("diamond", cx, cy, 55, edge)
    show = style["Витрина"]
    width = 326 if show != "Нет" else 590
    text(378, 79, "ECOTHEA   /   ПРОФИЛЬ", 29, width=width)
    text(375, 165, data["name"], 125, width=width)
    title = style["Титул"]
    if title == "Бледный король":
        g.rounded_rectangle((377, 231, 707, 284), 26, "#d4dced", "#ffffff", 3)
        text(542, 257, "БЛЕДНЫЙ КОРОЛЬ", 31, "#101724", 308, "mm")
    elif title == "ULTRAKILL":
        gold = "#ffda16"
        g.polygon([(379, 278), (401, 230), (705, 230), (683, 278)], gold)
        stamp = slanted(title, 36, "#100900")
        out.paste(stamp, (542 - stamp.width // 2, 254 - stamp.height // 2), stamp)
        for j in range(8):
            left = 379 + 29 * j
            g.polygon(
                [(left, 307), (left + 7, 292), (left + 33, 292), (left + 26, 307)], gold
            )
        rank = slanted("P-RANK", 22, gold)
        out.paste(rank, (619, 291), rank)
    elif title == "Машина":
        g.polygon([(380, 277), (402, 231), (701, 231), (679, 277)], "#ff2335")
        text(540, 253, "МАШИНА", 36, "#100509", 265, "mm")
        for j in range(8):
            left = 384 + 38 * j
            g.polygon(
                [(left, 301), (left + 5, 289), (left + 39, 289), (left + 34, 301)],
                fill="#ffe520" if data["fund"] * 8 >= (j + 1) * PRIME_GOAL else None,
                outline="#ffe520",
            )
    elif title != "Нет":
        title = title.upper()
        w = min(width, round(font(33, True).getlength(title)) + 60)
        pill = Image.new(
            "RGB",
            (w, 50),
            {"Миллионер": "#dce4f2", "Капиталист": "#afffd7"}.get(
                title.capitalize(), edge
            ),
        )
        if frame == "Пират":
            for j in range(50):
                ImageDraw.Draw(pill).line((0, j, w, j), (255, 241 - j, 153 - 2 * j))
        m = Image.new("L", pill.size)
        ImageDraw.Draw(m).rounded_rectangle((0, 0, w - 1, 49), 20, 255)
        out.paste(pill, (379, 235), m)
        text(379 + w // 2, 260, title, 33, "#19131b", w - 22, "mm")
    else:
        glyph = {
            "luck": "clover",
            "risk": "dice-five",
            "curse": "moon",
            "clock": "clock",
            "beggar": "briefcase",
        }.get(data.get("kind"))
        if glyph:
            icon(glyph, 399, 256, 47)
        text(
            432 if glyph else 378,
            256,
            data["spec"],
            38,
            accent,
            width - (54 if glyph else 0),
        )
    if show == "Жетон" and (data["token"] or data.get("admin_style")):
        if trim:
            # The two glints in trim.png have opaque dark backplates.
            token = trim.crop((650, 20, 980, 312))
            for box in ((282, 7, 316, 52), (8, 230, 64, 290)):
                star = token.crop(box)
                star.putalpha(star.getchannel("R").point(
                    lambda r: max(0, min(255, (r - 50) * 2))
                ))
                token.paste(star, box[:2])
            out.paste(token, (650, 20), token)
        else:
            icon("compass", 842, 156, 151, edge)
        text(
            842,
            289,
            f"Жетон №{data['token']:03}" if data["token"] else "Пиратский жетон",
            28,
            "#ffdf86",
            238,
            "mm",
        )
    elif show in ("Королевская душа", "Сердце пустоты"):
        paste(royal_art(show), 850, 177, 244, 304)
    elif show == "P-2":
        paste(prime_art(False), 850, 177, 218, 245)
    elif show in {SPECIAL[t][1] for t in sprite_cols}:
        col = next(c for t, c in sprite_cols.items() if SPECIAL[t][1] == show)
        art = ornament_sprite(col, 1)
        out.paste(art, (848 - art.width // 2, 177 - art.height // 2), art)
    elif show != "Нет":
        icon(
            data.get("display_icons", data["badges"]).get(show, "medal"), 842, 156, 151
        )
        text(842, 289, show, 27, accent, 238, "mm")
    if trim and style["Акцент"] == "Пират":
        ornament((985, 95, 1231, 262))
    else:
        paste(laurels(accent), 1106, 177, 244, 173)
    text(1106, 160, "#" + str(data["rank"]), 72, width=149, anchor="mm")
    text(1106, 212, "в рейтинге", 24, width=136, anchor="mm")
    g.line((48, 350, 1206, 350), accent, 2)
    if tab == 0:
        money(
            358,
            ("На руках", "В банке", "Всего"),
            (data["cash"], data["bank"], data["total"]),
        )
        y = 505
    else:
        icon(
            ["user", "chart-bar", "stack", "paint-brush"][tab],
            110 if frame == ROYAL else 75,
            403,
        )
        text(148 if frame == ROYAL else 118, 402, TABS[tab], 42)
        text(1202, 403, "Сезон " + str(data["season"]), 31, accent, anchor="rm")
        line(454)
        y = 458
    if tab == 1:
        income, shares = data["sources"][period]
        money(
            470, ("Доходы", "В банке", "Итого"), (income, data["bank"], data["total"])
        )
        y = 608
    if tab == 0:
        line(y)
        text(75 if frame == ROYAL else 52, y + 52, "За неделю", 35, accent, 213)
        points = [
            (300 + j * 146, v) for j, v in enumerate(data["graph"]) if v is not None
        ]
        if points:
            low, high = min(v for _, v in points), max(v for _, v in points)
            pts = [
                (
                    x,
                    y + 40
                    if low == high
                    else y + 60 - round(40 * (v - low) / (high - low)),
                )
                for x, v in points
            ]
            if len(pts) > 1:
                g.polygon(
                    pts + [(pts[-1][0], y + 65), (pts[0][0], y + 65)], accent + "20"
                )
                g.line(pts, accent, 5)
            for x, cy in pts:
                g.ellipse((x - 5, cy - 5, x + 5, cy + 5), accent)
        for j, day in enumerate(data["days"]):
            text(
                300 + j * 146,
                y + 87,
                day,
                29,
                muted if data["graph"][j] is not None else "#928e95",
                anchor="mm",
                bold=False,
            )
        y += 114
    if tab == 1:
        line(y)
        span = data.get("span", "Неделя")
        values, labels = data.get("charts", {}).get(span, (data["graph"], data["days"]))
        caption = {"Сутки": "24 часа", "Неделя": "7 дней", "Месяц": "30 дней"}[span]
        text(52, y + 40, "Баланс за " + caption, 34)
        known = [v for v in values if v is not None]
        lo, hi = min(known), max(known)
        hint = (
            "История накапливается"
            if len(known) == 1
            else f"Мин. {fmt(lo)}   ·   Макс. {fmt(hi)}"
        )
        text(1198, y + 40, hint, 27, muted, 715, "rm", False)

        def xpos(j):
            return 95 + round(j * 1064 / (len(values) - 1))

        pts = [
            (
                xpos(j),
                y + 110 if lo == hi else y + 143 - round(68 * (v - lo) / (hi - lo)),
            )
            for j, v in enumerate(values)
            if v is not None
        ]
        for offset in (80, 112, 144):
            g.line((52, y + offset, 1200, y + offset), accent + "33", 2)
        if len(pts) > 1:
            g.polygon(
                pts + [(pts[-1][0], y + 153), (pts[0][0], y + 153)], accent + "19"
            )
            g.line(pts, accent, 5)
        for x, cy in pts:
            g.ellipse((x - 5, cy - 5, x + 5, cy + 5), accent)
        for i in range(7):
            j = round(i * (len(labels) - 1) / 6)
            text(
                xpos(j),
                y + 181,
                labels[j],
                27,
                muted if values[j] is not None else "#847e80",
                anchor="mm",
                bold=False,
            )
        y += 220
    if tab == 1:
        line(y)
        for j, (ic, label) in enumerate(
            zip(("briefcase", "checks", "coins"), ("Работа", "Квесты", "Другое"))
        ):
            icon(ic, (75, 373, 675)[j], 876)
            text((135, 433, 735)[j], 876, f"{label} {shares[j]}%", 30, accent, 310)
        y = 928
    if tab in (0, 1):
        line(y)
        cells = [
            ("trend-up", "За сезон", fmt(data["sources"][0][0])),
            ("heart", "В фонд", fmt(data["fund"])),
            ("briefcase", "Смены", fmt(data["work"])),
            ("scroll", "Контракты", fmt(data["contracts"])),
            ("checks", "Квесты", fmt(data["quests"])),
            ("cube", "Кейсы", fmt(data["cases"])),
            ("calendar-check", "Серия /daily", days_text(data["series"])),
            ("bug", "Паразит", fmt(data["parasite"])),
        ]
        for j, (ic, label, value) in enumerate(cells):
            x = 75 + 613 * (j % 2)
            cy = y + 37 + 62 * (j // 2)
            icon(ic, x, cy)
            text(x + 41, cy, label, 36, muted, 260, bold=False)
            text(x + 514, cy, value, 38, width=238, anchor="rm")
        g.line((627, y + 25, 627, y + 236), accent + "80", 2)
        y += 261
        if tab == 0:
            line(y)
            text(
                50,
                y + 37,
                "   ·   ".join(data["roles"] or ["Сезон " + str(data["season"])]),
                31,
                accent,
                1140,
            )
            y += 73
    elif tab == 2:
        badges = list(data["badges"].items())
        text(
            85 if frame == ROYAL else 45,
            505,
            f"Открыто {len(badges)}  ·  Страница {page + 1}/{max(1, (len(badges) + 5) // 6)}",
            30,
            accent,
        )
        for j, (name, ic) in enumerate(badges[page * 6 : page * 6 + 6]):
            x = 229 + 397 * (j % 3)
            cy = 623 + 183 * (j // 3)
            icon(
                ic,
                x,
                cy,
                91,
                ("#ffdb72" if ic in ("crown", "compass", "trophy") else accent),
            )
            text(x, cy + 74, name, 30, width=360, anchor="mm")
        if not badges:
            text(627, 670, "Пока нет достижений", 37, muted, anchor="mm")
        y = 935
    else:
        for j, label in enumerate(FIELDS):
            cy = 509 + 63 * j
            icon(
                ("image", "circle", "medal", "palette", "eye", "stack")[j],
                104 if frame == ROYAL else 74,
                cy,
            )
            text(146 if frame == ROYAL else 121, cy, label, 36, muted)
            text(1198, cy, style.get(label, pattern), 36, accent, 740, "rm")
        y = 865
    out = out.crop((0, 0, 1254, y + 29)).convert("RGBA")

    # Inset and antialias both edges, including at Discord thumbnail size.
    def rounded(inset):
        w, h = out.size
        m = Image.new("L", (w * 2, h * 2))
        i = inset * 2
        ImageDraw.Draw(m).rounded_rectangle(
            (i, i, w * 2 - i - 1, h * 2 - i - 1), (64 - inset) * 2, 255
        )
        return m.resize(out.size, Image.Resampling.LANCZOS)

    out = Image.composite(out, Image.new("RGBA", out.size, accent), rounded(18))
    out.putalpha(rounded(12))
    if frame == ROYAL:
        out.alpha_composite(royal_art("frame"))
    buf = io.BytesIO()
    out.save(buf, "PNG", compress_level=2)
    return buf.getvalue()
