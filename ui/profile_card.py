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
THEMES = {
    "Классика": ("#8aeed6", "#05191f"),
    "Пират": ("#ffdb72", "#17100e"),
    "Бездна": ("#e8a4ff", "#0e0312"),
    "Сапфир": ("#92bcff", "#081429"),
}
TABS = ("Профиль", "Статистика", "Коллекция", "Оформление")
FIELDS = ("Фон", "Рамка", "Титул", "Акцент", "Витрина")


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


def draw(data, avatar, tab, style, period=0, page=0):
    accent = THEMES[style["Акцент"]][0]
    bg = THEMES[style["Фон"]][1]
    out = Image.new("RGB", (1254, 1500), bg)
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
            x = (52, 627 - (w + 56) // 2, 1202 - w - 56)[j]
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

    for x, y, r in [
        (1003, 6, 45),
        (1177, 7, 33),
        (1107, 75, 34),
        (1275, 102, 33),
        (999, 314, 30),
        (1106, 296, 34),
        (1236, 295, 31),
    ]:
        g.ellipse((x - r, y - r, x + r, y + r), fill=THEMES[style["Фон"]][0] + "36")
    x, y = 209, 177
    frame = style["Рамка"]
    edge = THEMES[frame][0]
    g.ellipse((89, 57, 329, 297), fill=edge)
    try:
        with Image.open(io.BytesIO(avatar)) as src:
            face = ImageOps.fit(src.convert("RGB"), (226, 226))
        mask = Image.new("L", face.size)
        ImageDraw.Draw(mask).ellipse((0, 0, 225, 225), 255)
        out.paste(face, (x - 113, y - 113), mask)
    except (OSError, ValueError):
        g.ellipse((96, 64, 322, 290), bg)
        icon("user", x, y, 128, edge)
    if frame == "Пират" and trim:
        ornament((40, 20, 370, 335))
    if frame == "Бездна":
        for cx, cy in [(98, 223), (128, 262), (166, 292)]:
            icon("diamond", cx, cy, 55, edge)
    show = style["Витрина"]
    width = 345 if show != "Нет" else 590
    text(378, 79, "ECOTHEA   /   ПРОФИЛЬ", 29, width=width)
    text(375, 165, data["name"], 113, width=width)
    title = style["Титул"]
    if title != "Нет":
        title = title.upper()
        w = min(width, round(font(33, True).getlength(title)) + 60)
        pill = Image.new("RGB", (w, 50), edge)
        if frame == "Пират":
            for j in range(50):
                ImageDraw.Draw(pill).line((0, j, w, j), (255, 241 - j, 153 - 2 * j))
        m = Image.new("L", pill.size)
        ImageDraw.Draw(m).rounded_rectangle((0, 0, w - 1, 49), 20, 255)
        out.paste(pill, (379, 235), m)
        text(379 + w // 2, 260, title, 33, "#19131b", w - 22, "mm")
    else:
        text(378, 256, data["spec"], 36, accent, width)
    if show == "Жетон" and data["token"]:
        if trim:
            ornament((650, 20, 980, 312))
        else:
            icon("compass", 842, 156, 151, edge)
        text(842, 289, f"Жетон №{data['token']:03}", 28, "#ffdf86", 238, "mm")
    elif show != "Нет":
        icon(data["badges"].get(show, "medal"), 842, 156, 151)
        text(842, 289, show, 27, accent, 238, "mm")
    if style["Акцент"] == "Пират" and trim:
        ornament((985, 95, 1231, 262))
    else:
        for sign in (-1, 1):
            for j in range(10):
                a = (j - 4.5) * 0.215
                cx, cy = 1111 + sign * 116 * math.cos(a), 177 + 106 * math.sin(a)
                for lean in (-0.58, 0.58):
                    theta = a + lean

                    def leaf(u, v, cx=cx, cy=cy, sign=sign, theta=theta):
                        return (
                            cx + sign * (math.sin(theta) * u + math.cos(theta) * v),
                            cy - math.cos(theta) * u + math.sin(theta) * v,
                        )

                    g.polygon(
                        [leaf(0, 0), leaf(12, 5), leaf(23, 0), leaf(11, -5)], accent
                    )
    text(1111, 160, "#" + str(data["rank"]), 72, width=149, anchor="mm")
    text(1111, 212, "в рейтинге", 24, width=136, anchor="mm")
    g.line((48, 350, 1206, 350), accent, 2)
    if tab == 0:
        money(
            358,
            ("На руках", "В банке", "Всего"),
            (data["cash"], data["bank"], data["total"]),
        )
        y = 505
    else:
        icon(["user", "chart-bar", "stack", "paint-brush"][tab], 75, 403)
        text(118, 402, TABS[tab], 42)
        text(1202, 403, "Сезон " + str(data["season"]), 31, accent, anchor="rm")
        line(454)
        y = 458
    if tab == 1:
        income, shares = data["sources"][period]
        money(
            470, ("Доходы", "В банке", "Итого"), (income, data["bank"], data["total"])
        )
        line(608)
        text(52, 654, "Баланс за неделю", 34)
        vals = data["graph"]
        low, high = min(vals), max(vals)
        pts = [
            (
                76 + j * 183,
                718 if high == low else 749 - round(64 * (v - low) / (high - low)),
            )
            for j, v in enumerate(vals)
        ]
        for py in (698, 724, 750):
            g.line((52, py, 1200, py), accent + "33", 2)
        g.polygon(pts + [(1174, 761), (76, 761)], accent + "19")
        g.line(pts, accent, 5)
        for j, day in enumerate(data["days"]):
            text(72 + j * 185, 784, day, 28, muted, anchor="mm", bold=False)
        line(828)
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
            cy = y + 50 + 72 * (j // 2)
            icon(ic, x, cy)
            text(x + 41, cy, label, 34, muted, 260, bold=False)
            text(x + 514, cy, value, 38, width=238, anchor="rm")
        g.line((627, y + 25, 627, y + 290), accent + "80", 2)
        y += 318
        if tab == 0:
            line(y)
            text(
                50,
                y + 48,
                "   ·   ".join(data["roles"] or ["Сезон " + str(data["season"])]),
                31,
                accent,
                1140,
            )
            y += 77
    elif tab == 2:
        badges = list(data["badges"].items())
        text(
            45,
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
            cy = 514 + 76 * j
            icon(("image", "circle", "medal", "palette", "eye")[j], 74, cy)
            text(121, cy, label, 34, muted)
            text(1198, cy, style[label], 36, accent, 740, "rm")
        y = 865
    out = out.crop((0, 0, 1254, y + 29)).convert("RGBA")
    mask = Image.new("L", out.size)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, 1253, out.height - 1), 46, 255)
    out.putalpha(mask)
    ImageDraw.Draw(out).rounded_rectangle(
        (1, 1, 1252, out.height - 2), 46, outline=accent, width=4
    )
    buf = io.BytesIO()
    out.save(buf, "PNG", compress_level=2)
    return buf.getvalue()
