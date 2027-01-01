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
PALETTE = {
    "Лаванда": ("#c5b2ff", "#151129", "", 0, "Доступно всем"),
    "Коралл": ("#ff9b94", "#251215", "", 0, "Доступно всем"),
    "Лёд": ("#a2e3ff", "#081e2b", "", 0, "Доступно всем"),
    "Графит": ("#d5d9e3", "#15171c", "", 0, "Доступно всем"),
    "Персик": ("#ffbd91", "#251811", "income", 25000, "Заработайте 25 000 за сезон"),
    "Янтарь": ("#ffb749", "#251704", "income", 100000, "Заработайте 100 000 за сезон"),
    "Изумруд": ("#51eca0", "#061f17", "income", 500000, "Заработайте 500 000 за сезон"),
    "Платина": (
        "#e0eeff",
        "#172334",
        "income",
        1000000,
        "Заработайте 1 000 000 за сезон",
    ),
    "Сирень": ("#edbaff", "#25152c", "quests", 5, "Выполните 5 квестов"),
    "Фуксия": ("#ff85ca", "#260b21", "quests", 25, "Выполните 25 квестов"),
    "Неон": ("#b6ff62", "#14210b", "quests", 100, "Выполните 100 квестов"),
    "Рубин": ("#ff657b", "#290815", "fund", 25000, "Внесите 25 000 в фонд"),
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
    x, y = 195, 177
    radius = 113 if style["Рамка"] == "Пират" else 128
    if radius == 113:
        x = 209
    frame = style["Рамка"]
    edge = THEMES[frame][0]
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
    if frame == "Пират" and trim:
        ornament((40, 20, 370, 335))
    if frame == "Бездна":
        for cx, cy in [(98, 223), (128, 262), (166, 292)]:
            icon("diamond", cx, cy, 55, edge)
    show = style["Витрина"]
    width = 345 if show != "Нет" else 590
    text(378, 79, "ECOTHEA   /   ПРОФИЛЬ", 29, width=width)
    text(375, 165, data["name"], 125, width=width)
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
            ornament((650, 20, 980, 312))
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
        y = 608
    if tab == 0:
        line(y)
        text(52, y + 52, "За неделю", 35, accent, 213)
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
        text(52, y + 43, "Баланс за неделю", 34)
        vals = [v for v in data["graph"] if v is not None]
        lo, hi = min(vals), max(vals)
        pts = [
            (
                76 + j * 183,
                y + 110 if lo == hi else y + 141 - round(64 * (v - lo) / (hi - lo)),
            )
            for j, v in enumerate(data["graph"])
            if v is not None
        ]
        for offset in (90, 116, 142):
            g.line((52, y + offset, 1200, y + offset), accent + "33", 2)
        if len(pts) > 1:
            g.polygon(
                pts + [(pts[-1][0], y + 153), (pts[0][0], y + 153)], accent + "19"
            )
            g.line(pts, accent, 5)
        for x, cy in pts:
            g.ellipse((x - 5, cy - 5, x + 5, cy + 5), accent)
        for j, day in enumerate(data["days"]):
            text(
                72 + j * 185,
                y + 176,
                day,
                28,
                muted if data["graph"][j] is not None else "#847e80",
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
            text(121, cy, label, 36, muted)
            text(1198, cy, style[label], 36, accent, 740, "rm")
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
    buf = io.BytesIO()
    out.save(buf, "PNG", compress_level=2)
    return buf.getvalue()
