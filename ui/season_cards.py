"""Small, self-contained Pillow cards. Only non-personal artwork is cached."""

from functools import lru_cache
from io import BytesIO
from math import sin, cos, tau
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont
from core.season import EVENTS

ASSETS = Path(__file__).resolve().parents[1] / "assets"
WHITE = "#F7FAFF"
GOLD = "#F9D388"
MUTED = "#ADC2D8"
WHEEL = (
    0,
    32,
    15,
    19,
    4,
    21,
    2,
    25,
    17,
    34,
    6,
    27,
    13,
    36,
    11,
    30,
    8,
    23,
    10,
    5,
    24,
    16,
    33,
    1,
    20,
    14,
    31,
    9,
    22,
    18,
    29,
    7,
    28,
    12,
    35,
    3,
    26,
)
RED_NUMBERS = WHEEL[1::2]


def font(size, bold=True):
    return ImageFont.truetype(str(ASSETS / ("arialbd.ttf" if bold else "arial.ttf")), size)


def rgb(c):
    return tuple(bytes.fromhex(c.removeprefix("#")))


def panel(accent, reverse=False):
    im = Image.new("RGB", (900, 360))
    d = ImageDraw.Draw(im)
    for x in range(900):
        f = (1 - x / 900 if reverse else x / 900) ** 2
        d.line(
            (x, 0, x, 360), fill=tuple(int(a + (b - a) * 0.22 * f) for a, b in zip((15, 23, 39), rgb(accent)))
        )
    d.rounded_rectangle((12, 12, 887, 347), 26, outline="#43556D", width=2)
    return im


def sparkle(d, x, y, r, color):
    d.polygon(
        [
            (
                x + (r if i % 2 == 0 else 0.25 * r) * cos(i * tau / 8),
                y + (r if i % 2 == 0 else 0.25 * r) * sin(i * tau / 8),
            )
            for i in range(8)
        ],
        color,
    )


def png(im):
    stream = BytesIO()
    im.save(stream, "PNG")
    return stream.getvalue()


@lru_cache(maxsize=3)
def event_card(key, date):
    title, effect, subtitle, _, color = EVENTS[key]
    accent = f"#{color:06x}"
    im = panel(accent)
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((52, 48, 143, 84), 18, fill=accent)
    d.text((98, 66), date, font=font(19), anchor="mm", fill="#111D30")
    d.text((160, 66), "СОБЫТИЕ ДНЯ", font=font(19), anchor="lm", fill=accent)
    size = 48
    while font(size).getlength(title) > 500:
        size -= 1
    d.text((50, 143), title, font=font(size), anchor="lm", fill=WHITE)
    lines = [""]
    for word in subtitle.split():
        trial = (lines[-1] + " " + word).strip()
        if font(26, False).getlength(trial) > 485:
            lines.append(word)
        else:
            lines[-1] = trial
    d.multiline_text((52, 186), "\n".join(lines), font=font(26, False), fill=MUTED, spacing=5)
    d.line((52, 273, 510, 273), fill="#41526A", width=2)
    d.text((52, 292), "E C O T H E A    /    А Л А Т Е Я", font=font(15), fill=MUTED)
    for i in range(3):
        d.ellipse((569 + i * 12, 32 + i * 12, 865 - i * 12, 328 - i * 12), outline="#445870", width=2)
    for x, y, r in [(595, 72, 16), (840, 255, 19), (810, 49, 9), (581, 273, 9), (854, 102, 7)]:
        sparkle(d, x, y, r, accent)
    ticket = Image.new("RGBA", (278, 206))
    t = ImageDraw.Draw(ticket)
    t.rounded_rectangle((8, 12, 269, 199), 24, fill="#0A1121")
    t.rounded_rectangle((8, 5, 269, 190), 24, fill=accent)
    t.rounded_rectangle((16, 13, 261, 182), 17, outline=WHITE, width=2)
    t.text((139, 46), "Б О Н У С", anchor="mm", font=font(18), fill="#182840")
    for x in range(20, 257, 14):
        t.line((x, 75, x + 7, 75), fill="#233954", width=2)
    for x in (8, 269):
        t.ellipse((x - 13, 62, x + 13, 88), fill="#17263A")
    t.text((139, 127), effect, anchor="mm", font=font(64), fill="#101D30")
    rot = ticket.rotate(10, Image.Resampling.BICUBIC, expand=True)
    im.paste(rot, (715 - rot.width // 2, 180 - rot.height // 2), rot)
    return png(im)


@lru_cache(maxsize=1)
def wheel():
    # Build once at double resolution for crisp lettering on the rotating rim.
    im = Image.new("RGBA", (640, 640))
    d = ImageDraw.Draw(im)
    for r, fill in [(318, "#795335"), (314, GOLD), (304, "#2A2030"), (293, "#C79357")]:
        d.ellipse((320 - r, 320 - r, 320 + r, 320 + r), fill=fill)
    step = 360 / 37
    for i, n in enumerate(WHEEL):
        angle = i * step - 90
        color = "#17B788" if not n else "#CD455A" if n in RED_NUMBERS else "#172039"
        d.pieslice((32, 32, 608, 608), angle - step / 2, angle + step / 2, fill=color, outline=GOLD, width=2)
        label = Image.new("RGBA", (60, 44))
        ImageDraw.Draw(label).text((30, 22), str(n), anchor="mm", font=font(29), fill=WHITE)
        label = label.rotate(-step * i, Image.Resampling.BICUBIC, expand=True)
        im.alpha_composite(
            label,
            (
                round(320 + 253 * sin(tau * i / 37) - label.width / 2),
                round(320 - 253 * cos(tau * i / 37) - label.height / 2),
            ),
        )
    for r, fill in [
        (218, GOLD),
        (211, "#10263A"),
        (188, "#39697C"),
        (184, "#113E4B"),
        (111, "#195261"),
        (86, "#B9824B"),
        (79, GOLD),
        (63, "#282335"),
    ]:
        d.ellipse((320 - r, 320 - r, 320 + r, 320 + r), fill=fill)
    for i in range(12):
        x, y = 320 + 144 * cos(i * tau / 12), 320 + 144 * sin(i * tau / 12)
        sparkle(d, x, y, 10 if i % 3 else 21, GOLD)
    sparkle(d, 320, 320, 48, GOLD)
    return im


def roulette_frame(index, number=None, bet="", profit=0, balance=0):
    im = panel("#478EC8", True)
    rotated = (
        wheel()
        .rotate(index * 360 / 37, Image.Resampling.BICUBIC)
        .resize((316, 316), Image.Resampling.LANCZOS)
    )
    im.paste(rotated, (36, 22), rotated)
    d = ImageDraw.Draw(im)
    d.polygon([(181, 16), (207, 16), (194, 44)], fill=GOLD, outline="#5F422B")
    d.text((393, 60), "E C O T H E A     /     Р У Л Е Т К А", font=font(17), fill=GOLD, anchor="lm")
    if number is None:
        a = index * tau / 37
        x, y = 194 - 99 * sin(a), 180 - 99 * cos(a)
        d.ellipse((x - 9, y - 9, x + 9, y + 9), fill=WHITE, outline=GOLD, width=2)
        d.text((391, 158), "Ставка принята", font=font(46), fill=WHITE, anchor="lm")
        d.text((394, 220), "Колесо вращается…", font=font(29, False), fill=MUTED, anchor="lm")
        for i in range(10):
            x = 395 + 42 * i
            d.rounded_rectangle(
                (x, 275, x + 34, 281), 3, fill=GOLD if i == round(index * 10 / 37) % 10 else "#31455F"
            )
    else:
        color = "#11A77A" if not number else "#CC455A" if number in RED_NUMBERS else "#273858"
        d.ellipse((394, 92, 492, 190), fill=color, outline=GOLD, width=2)
        d.text((443, 141), str(number), font=font(50), fill=WHITE, anchor="mm")
        d.text(
            (515, 115),
            "Вы выиграли" if profit > 0 else "Вы проиграли",
            font=font(31),
            fill=WHITE,
            anchor="lm",
        )
        d.text(
            (515, 165),
            f"{profit:+,}".replace(",", " "),
            font=font(42),
            fill="#67DFB9" if profit > 0 else "#FF8490",
            anchor="lm",
        )
        d.line((393, 212, 838, 212), fill="#41526A", width=2)
        for y, key, value in [(246, "Ставка", bet), (293, "Баланс", f"{balance:,}".replace(",", " "))]:
            d.text((393, y), key, font=font(22, False), fill=MUTED, anchor="lm")
            size = 24
            while font(size).getlength(value) > 320:
                size -= 1
            d.text((838, y), value, font=font(size), fill=WHITE, anchor="rm")
    return im


@lru_cache(maxsize=1)
def spin():
    frames = [roulette_frame(i * 37 / 20).resize((675, 270), Image.Resampling.LANCZOS) for i in range(20)]
    out = BytesIO()
    frames[0].save(out, "GIF", save_all=True, append_images=frames[1:], loop=0, duration=60, optimize=False)
    return out.getvalue()


def result_card(n, bet, profit, balance):
    return png(roulette_frame(WHEEL.index(n), n, bet, profit, balance))
