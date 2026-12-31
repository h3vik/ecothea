"""Original EcoThea prize reels and two-sided exchange cards."""

import re
from dataclasses import dataclass
from functools import lru_cache
from io import BytesIO
from random import SystemRandom
from PIL import Image, ImageDraw
from ui.season_cards import ASSETS, font, png, sparkle, WHITE, MUTED

INK = "#0C1526"
MINT = "#55E4BE"
BLUE = "#6FB4FF"
LILAC = "#C496FE"
GOLD = "#FFD062"
GRAY = "#7790AD"
RED = "#FF8190"
rng = SystemRandom()
FRAMES = 90
DELAY = 60
DURATION = FRAMES * DELAY / 1000
PITCH = 154


def clean(t):
    t = re.sub(r"<a?:\w+:\d+>|:\w+:|[\U00010000-\U0010ffff\u200d\ufe0f\u2600-\u27bf]", "", str(t))
    t = re.sub(r"[^a-zA-Zа-яА-ЯёЁіІїЇєЄґҐ0-9\s.,!?’'«»()№%:/+×#&–—_=…-]", "", t)
    return " ".join(t.split()).strip(" -:") or "Приз"


def number(n):
    return f"{n:,}".replace(",", " ")


def mix(col, f):
    return tuple(int(a + (b - a) * f) for a, b in zip(bytes.fromhex(INK[1:]), bytes.fromhex(col[1:])))


def put(d, xy, text, width, size, color=WHITE, anchor="mm", minimum=12):
    t = clean(text)
    while size > minimum and font(size).getlength(t) > width:
        size -= 1
    face = font(size)
    if face.getlength(t) > width:
        while t and face.getlength(t + "…") > width:
            t = t[:-1]
        t += "…"
    d.text(xy, t, fill=color, font=face, anchor=anchor)


@dataclass(frozen=True)
class Lot:
    title: str
    kind: str
    icon: str
    color: str


def item_lot(name, role=False, maid=False):
    name = clean(name)
    name = re.sub(r"^(Роль|Предмет|Набор цветов)\s*:\s*", "", name, flags=re.I)
    low = name.lower()
    if maid or "егич на час" in low:
        return Lot(name, "ЛЕГЕНДА", "maid", GOLD)
    if role:
        icon = "vip" if "вип" in low or "vip" in low else "slime" if "паразит" in low else "shield"
        return Lot(name, "РОЛЬ", icon, LILAC)
    if "эликсир" in low:
        return Lot(name, "ПРЕДМЕТ", "vial", MINT)
    if "энергетик" in low:
        return Lot(name, "ПРЕДМЕТ", "bolt", MINT)
    return Lot(name, "ПРЕДМЕТ", "box", MINT)


def inventory_lot(item):
    if item.category == "token":
        return TOKEN
    if item.category == "case":
        return Lot(item.label, "КЕЙС", "box", BLUE)
    if item.category == "key":
        return Lot(re.sub("Предмет: *", "", item.label), "КЛЮЧ", "key", MINT)
    return item_lot(item.label, item.category == "role", item.case == 8)


EMPTY = Lot("Пусто", "БЕЗ ПРИЗА", "empty", GRAY)
RESET = Lot("Сброс КД", "WORK + DAILY", "reset", BLUE)
TOKEN = Lot("", "", "token", GOLD)
JACK = Lot("Джекпот", "ДЖЕКПОТ", "crown", GOLD)


def money(n):
    return Lot(number(n), "МОНЕТЫ", "coin", BLUE)


def boost(n):
    return Lot(f"×{n / 100:g}", "НА 1 ЧАС", "bolt", MINT)


@lru_cache(maxsize=64)
def icon(kind, col, size):
    assets = {
        "slime": "special_items/8/level_1.png",
        "vip": "special_items/vip_client/level_1.png",
        "crown": "special_items/vip_client/level_1.png",
        "coin": "coin.png",
    }
    if kind in assets and (ASSETS / assets[kind]).exists():
        with Image.open(ASSETS / assets[kind]) as f:
            im = f.convert("RGBA")
            im = im.crop(im.getbbox())
            im.thumbnail((size, size), Image.Resampling.LANCZOS)
            return im
    im = Image.new("RGBA", (192, 192))
    d = ImageDraw.Draw(im)
    dark = mix(col, 0.36)

    def poly(pts, c):
        d.polygon(pts, fill=c)

    def rect(b, r, c):
        d.rounded_rectangle(b, r, fill=c)

    if kind == "box":
        rect((15, 47, 177, 163), 18, dark)
        rect((15, 37, 177, 89), 15, col)
        rect((22, 97, 170, 155), 8, col)
        for x in (41, 131):
            rect((x, 37, x + 18, 155), 3, dark)
        rect((76, 76, 116, 119), 6, GOLD)
        d.ellipse((89, 86, 103, 100), INK)
        rect((93, 97, 99, 110), 1, INK)
        d.line((27, 46, 162, 46), WHITE, 4)
    elif kind == "vial":
        rect((74, 28, 118, 100), 7, WHITE)
        d.ellipse((34, 60, 158, 181), WHITE)
        d.ellipse((44, 70, 148, 171), dark)
        d.chord((44, 70, 148, 171), 335, 205, col)
        rect((65, 15, 127, 37), 6, GOLD)
        d.ellipse((60, 86, 79, 105), WHITE)
        sparkle(d, 113, 126, 22, WHITE)
    elif kind == "bolt":
        poly([(106, 9), (31, 106), (86, 106), (67, 185), (163, 72), (105, 72), (125, 9)], col)
        poly([(106, 9), (31, 106), (59, 106)], WHITE)
    elif kind == "key":
        d.line((92, 92, 158, 158), col, 25)
        d.line((147, 149, 169, 126), col, 16)
        d.line((123, 125, 144, 103), col, 14)
        d.ellipse((14, 13, 112, 111), outline=col, width=23)
        sparkle(d, 62, 62, 16, WHITE)
    elif kind == "shield":
        poly([(96, 9), (171, 38), (161, 119), (126, 162), (96, 182), (66, 162), (31, 119), (21, 38)], col)
        poly([(96, 26), (154, 48), (145, 110), (116, 151), (96, 162), (76, 151), (47, 110), (38, 48)], dark)
        sparkle(d, 96, 88, 51, WHITE)
    elif kind == "maid":
        poly(
            [
                (69, 27),
                (44, 36),
                (17, 70),
                (48, 88),
                (61, 75),
                (61, 91),
                (22, 157),
                (55, 171),
                (96, 177),
                (137, 171),
                (170, 157),
                (131, 91),
                (131, 75),
                (144, 88),
                (175, 70),
                (148, 36),
                (123, 27),
            ],
            col,
        )
        poly(
            [
                (69, 31),
                (49, 43),
                (26, 67),
                (48, 80),
                (69, 63),
                (68, 95),
                (33, 153),
                (96, 167),
                (159, 153),
                (124, 95),
                (123, 63),
                (144, 80),
                (166, 67),
                (143, 43),
                (123, 31),
            ],
            INK,
        )
        for x in (57, 75, 93, 111, 129):
            d.ellipse((x - 5, 138, x + 11, 155), WHITE)
        poly([(69, 35), (96, 53), (123, 35), (115, 89), (138, 144), (54, 144), (77, 89)], WHITE)
        rect((63, 82, 129, 94), 4, col)
        poly([(72, 39), (96, 49), (120, 39), (120, 64), (96, 53), (72, 64)], "#EA6487")
    elif kind == "reset":
        d.arc((25, 25, 167, 167), -50, 238, fill=col, width=17)
        poly([(104, 11), (99, 64), (53, 30)], col)
        d.line((96, 58, 96, 102, 126, 116), WHITE, 12)
    else:
        d.ellipse((29, 29, 163, 163), outline=dark, width=9)
        d.line((60, 96, 132, 96), col, 12)
    return im.resize((size, size), Image.Resampling.LANCZOS)


def mark(im, kind, col, x, y, size):
    art = icon(kind, col, size)
    im.paste(art, (x - art.width // 2, y - art.height // 2), art)


@lru_cache(maxsize=180)
def tile(lot):
    if lot == TOKEN:
        im = prize_frame().copy()
        stamp_coin(im, 77, 72, 110)
        return im
    col = lot.color
    im = Image.new("RGB", (PITCH, 144), INK)
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((4, 3, 149, 140), 12, fill=mix(col, 0.09), outline=mix(col, 0.53), width=2)
    for r in range(41, 0, -1):
        d.ellipse((77 - r, 48 - r, 77 + r, 48 + r), mix(col, 0.09 + 0.30 * (1 - r / 41)))
    if col == GOLD:
        for x, y, r in [(28, 25, 9), (120, 56, 7), (113, 16, 6), (26, 71, 5)]:
            sparkle(d, x, y, r, GOLD)
    mark(im, lot.icon, col, 77, 47, 72)
    put(d, (77, 97), lot.title, 137, 17)
    put(d, (77, 121), lot.kind, 135, 12, col)
    d.rounded_rectangle((36, 136, 118, 140), 2, col)
    return im


@lru_cache(maxsize=1)
def medallion():
    with Image.open(ASSETS / "pirate" / "coin.png") as face:
        return face.convert("RGBA")


def stamp_coin(canvas, x, y, diameter):
    coin = medallion().resize((diameter, diameter), Image.Resampling.LANCZOS)
    canvas.paste(coin, (x-diameter//2, y-diameter//2), coin)


@lru_cache(maxsize=1)
def prize_frame():
    canvas = Image.new("RGB", (PITCH,144), INK)
    with Image.open(ASSETS / "pirate" / "frame.png") as f:
        art = f.convert("RGBA").resize((146,136), Image.Resampling.LANCZOS)
        canvas.paste(art,(4,4),art)
    return canvas


def encode_opening(frame, result, lane, limit, start_y):
    """Use the same canvas and cadence until the winning slot stops."""
    from PIL import ImageChops
    single = result.height == 450
    for width, stride in ((640,2),(480,3),(360,4)):
        scale = width / 800
        height = round(scale * result.height)
        inset = (height-round(450*scale))//2
        frames, delays = [], []

        def fit(im, y=0):
            scaled = im.resize((width,round(im.height*scale)), Image.Resampling.BILINEAR)
            if scaled.height == height:
                return scaled
            canvas = Image.new("RGB",(width,height))
            canvas.paste(scaled,(0,y))
            return canvas

        def add(im, delay):
            frames.append(im.quantize(palette=palette, dither=Image.Dither.NONE))
            delays.append(delay)

        palette = frame(0)
        step = 1 if single and width == 640 else stride
        for i in range(0,FRAMES-1,step):
            add(fit(frame(i/(FRAMES-1)).convert("RGB")), min(step,FRAMES-1-i)*DELAY)
        add(fit(result),360 if lane is not None else DELAY)
        if lane is not None:
            with Image.open(ASSETS / "pirate" / "drop.gif") as src:
                atlas = Image.new("RGB",(800,result.height+450))
                atlas.paste(result)
                src.seek(62)
                atlas.paste(src.convert("RGB"),(0,result.height))
                palette = atlas.quantize(colors=256)
                y = start_y+154*lane
                cx,cy = width//2,round((y+72)*scale)
                empty = result.copy()
                empty.paste(prize_frame(),(400-PITCH//2,y))
                stage = fit(empty)
                black = Image.new("RGB",stage.size)
                src.seek(34)
                plate = fit(src.convert("RGB"),inset)
                for j in range(1,31):
                    t = j/30
                    ease = t*t*(3-2*t)
                    fade = min(1,t*1.65)
                    pic = Image.blend(stage,black,fade*fade)
                    if t > .58:
                        pic = ImageChops.screen(pic,Image.blend(black,plate,(t-.58)/.42))
                    # Lift past the edges, hover, then settle into the exact title position.
                    if t <= .55:
                        u = 1-(1-t/.55)**3
                        pos = cy+(height*.46-cy)*u
                        size = 110+123*u
                    else:
                        u = (t-.55)/.45
                        u = u*u*(3-2*u)
                        pos = height*.46+(inset+96*scale-height*.46)*u
                        size = 233-164*u
                    pos = round(pos)
                    radius = round(size*scale/2)
                    glow = Image.new("RGB",pic.size)
                    draw = ImageDraw.Draw(glow)
                    for r in range(radius*2,0,-2):
                        strength = int(145*(1-r/(2*radius))**2*min(1,ease*10))
                        draw.ellipse((cx-r,pos-r,cx+r,pos+r),fill=(strength,strength//2,0))
                    pic = ImageChops.screen(pic,glow)
                    stamp_coin(pic,cx,pos,2*radius)
                    add(pic,40)
                # The first 34 source frames only introduce the square. Join at the
                # light sweep, retaining the native burst and all Russian titles.
                for k in range(35,240):
                    src.seek(k)
                    if k < 48 or (k-48)%stride == 0:
                        pic = fit(src.convert("RGB"),inset)
                        if k < 37:
                            stamp_coin(pic,cx,inset+round(96*scale),round(69*scale))
                            pic = ImageChops.screen(pic,fit(src.convert("RGB"),inset))
                        n = 1 if k < 48 else min(stride,240-k)
                        add(pic,10*(round((k+n)*100/24)-round(k*100/24)))
        out = BytesIO()
        frames[0].save(out,"GIF",save_all=True,append_images=frames[1:],
                       optimize=False,duration=delays,disposal=1)
        if out.tell() <= limit:
            return out.getvalue()
        frames.clear()
    return None


def reel(case, items, won, jp, prices, limit=8_000_000):
    """Render cropped moving strips in a shared palette. The central lot is the settled result."""
    lanes = len(won)
    W, H = 800, 450 if lanes == 1 else 600
    start_y = 154 if lanes == 1 else 90
    base = Image.new("RGB", (W, H), INK)
    d = ImageDraw.Draw(base)
    accent = MINT
    # Extend the case surface itself; no letterboxing before the reveal.
    for y in range(H):
        d.line((0,y,W,y),mix(BLUE,0.12*(1-y/H)**2))
    if lanes == 1:
        for x in range(-60,860,48):
            d.line((x,0,x+72,144), mix(BLUE,0.13),1)
            d.line((x,H-110,x+55,H),mix(BLUE,0.05),1)
        d.rounded_rectangle((24,23,106,105),22,fill=INK,outline=mix(MINT,.43),width=2)
        mark(base,"box",accent,65,64,62)
        put(d,(127,42),"E C O T H E A    /    ОТКРЫТИЕ",395,15,MINT,"lm")
        put(d,(125,79),case,410,33,WHITE,"lm")
        put(d,(772,44),prices,230,18,WHITE,"rm")
        put(d,(772,80),f"Джекпот  {jp:g}%",230,17,GOLD,"rm")
        for sign in (-1,1):
            for i in range(3):
                x=400+sign*(35+18*i)
                d.line([(x,330),(x-sign*7,337),(x,344)],mix(GOLD,.95-.25*i),3)
        sparkle(d,400,337,13,GOLD)
        put(d,(400,384),"О Т К Р Ы Т И Е    /    × 1",480,16,MINT)
    else:
        mark(base,"box",accent,43,38,53)
        put(d,(85,21),"E C O T H E A    /    ОТКРЫТИЕ",365,13,MINT,"lm")
        put(d,(84,48),case,456,26,WHITE,"lm")
        put(d,(774,23),prices,234,17,WHITE,"rm")
        put(d,(774,49),f"Джекпот  {jp:g}%",234,16,GOLD,"rm")
    for y in (start_y-14,start_y+154*lanes+4):
        d.line((18,y,782,y),mix(BLUE,.38),2)
    put(d,(400,H-23),"На ленте показаны возможные призы. Шансы указаны в меню кейса.",745,15,MUTED)
    unique = list(dict.fromkeys(items)) or list(won)
    # Rare gold previews are single inserts, not an endless alternating jackpot.
    specials = [x for x in unique if x.color == GOLD]
    ordinary = [x for x in unique if x.color != GOLD] or unique
    strips = []
    centers = []
    rng.shuffle(specials)
    for i, win in enumerate(won):
        center = 20 + i
        centers.append(center)
        stack = []
        while len(stack) < center + 5:
            chunk = ordinary.copy()
            rng.shuffle(chunk)
            stack.extend(chunk)
        # Preview only real gold lots. Leave the last stretch for the actual hit.
        for j, special in enumerate(specials[:3]):
            stack[6 + j * 5 + i] = special
        stack[center] = win
        stack = stack[: center + 5]
        strip = Image.new("RGB", (len(stack) * PITCH, 144), INK)
        for j, lot in enumerate(stack):
            strip.paste(tile(lot), (j * PITCH, 0))
        strips.append(strip)
    # Construct one adaptive palette up front, avoiding per-frame quantization.
    atlas = Image.new("RGB", (W, H + 144 * len(strips)), INK)
    atlas.paste(base)
    for i, strip in enumerate(strips):
        atlas.paste(strip.resize((W, 144)), (0, H + 144 * i))
    palette = atlas.quantize(colors=226)
    pal = palette.getpalette()[: 226 * 3]
    for c in (GOLD, WHITE, MINT, INK, BLUE, LILAC, GRAY):
        pal.extend(bytes.fromhex(c[1:]))
    palette.putpalette(pal + [0] * (768 - len(pal)))

    def indexed(src):
        return src.quantize(palette=palette, dither=Image.Dither.NONE)

    indexed_strips = [indexed(s) for s in strips]
    still = indexed(base)

    def frame(t, final=False):
        im = base.copy() if final else still.copy()
        draw = ImageDraw.Draw(im)
        for i, center in enumerate(centers):
            y = start_y + 154 * i
            x0 = (center + 0.5) * PITCH - W / 2
            # Fast initial velocity, with a continuous coast down to zero.
            x = round(x0 - (center - 3) * PITCH * (1 - t) ** 2.65)
            strip = (strips if final else indexed_strips)[i]
            im.paste(strip.crop((x, 0, x + W, 144)), (0, y))
            c = won[i].color if final else GOLD
            if (final or t > 0.96) and won[i] != TOKEN:
                draw.rounded_rectangle((326, y + 1, 474, y + 142), 11, outline=c, width=3)
            for a, sign in ((y - 3, 1), (y + 146, -1)):
                draw.polygon([(389, a), (411, a), (400, a + 14 * sign)], GOLD)
            if not final and t < 0.96:
                draw.line((400, y + 11, 400, y + 132), GOLD, width=2)
        return im

    result = frame(1, True)
    result_draw = ImageDraw.Draw(result)
    result_draw.rectangle((0, H - (89 if lanes == 1 else 39), W, H), INK)
    put(
        result_draw,
        (400, H - (45 if lanes == 1 else 21)),
        "Р Е З У Л Ь Т А Т    /    " + (" × 3" if lanes == 3 else " × 1"),
        600,
        14,
        accent,
    )
    lane = won.index(TOKEN) if TOKEN in won else None
    gif = encode_opening(frame,result,lane,limit,start_y)
    return gif, png(result.resize((640,round(H*.8)),Image.Resampling.LANCZOS))


def trade_card(names, offers, ready, status):
    """Show the exact offer and net amounts, never the rest of either inventory."""
    W, H = 1010, 570
    im = Image.new("RGB", (W, H), INK)
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((11, 11, W - 12, H - 12), 24, outline=mix(BLUE, 0.28), width=2)
    put(d, (36, 43), "E C O T H E A     /     ОБМЕН", 400, 18, MINT, "lm")
    done = status == "Готово"
    put(d, (973, 43), "ОБМЕН ЗАВЕРШЁН" if done else status.upper(), 534, 18, MINT if done else GOLD, "rm")
    for side, (name, offer, accent) in enumerate(zip(names, offers, [BLUE, LILAC])):
        x = 30 + side * 492
        ok = ready[side]
        if ok:
            accent = "#65FFAA"
        d.rounded_rectangle(
            (x, 73, x + 457, 531), 17, fill="#115536" if ok else mix(accent, 0.04), outline=accent if ok else mix(accent, 0.31), width=4 if ok else 2
        )
        d.rounded_rectangle((x + 14, 86, x + 22, 117), 4, accent)
        put(d, (x + 35, 101), name, 263, 23, WHITE, "lm")
        label = "Передано" if done else "ГОТОВ" if ok else "Выбирает" if status == "Предложение" else status
        if status == "Приглашение":
            label = "Инициатор" if not side else "Ожидание"
        c = MINT if ok else accent
        d.rounded_rectangle((x + 306, 86, x + 443, 118), 14, fill=accent if ok else mix(c, 0.17))
        put(d, (x + 374, 102), label, 131, 18 if ok else 15, INK if ok else c)
        for i in range(6):
            left = x + 9 + i % 3 * 148
            top = 130 + i // 3 * 139
            if i < len(offer.items):
                slot = tile(inventory_lot(offer.items[i])).resize((144, 136), Image.Resampling.LANCZOS)
                if ok:
                    slot = Image.blend(slot, Image.new("RGB", slot.size, "#078540"), 0.21)
                    ImageDraw.Draw(slot).rounded_rectangle((2, 2, 141, 133), 11, outline=accent, width=2)
                im.paste(slot, (left, top))
            else:
                d.rounded_rectangle(
                    (left + 4, top + 3, left + 140, top + 132),
                    11,
                    fill="#0A3928" if ok else INK,
                    outline=mix(accent, 0.4 if ok else 0.2),
                    width=2,
                )
                for a, b in [(0, 9), (9, 0)]:
                    d.line((left + 72 - a, top + 68 - b, left + 72 + a, top + 68 + b), mix(accent, 0.21), 3)
        d.line((x + 17, 422, x + 439, 422), mix(accent, 0.24), 2)
        mark(im, "coin", GOLD, x + 39, 460, 39)
        put(d, (x + 68, 460), number(offer.coins), 150, 28, GOLD, "lm")
        put(d, (x + 434, 460), f"Комиссия  {number(offer.fee)}", 202, 17, MUTED, "rm")
        put(d, (x + 22, 502), "Другому игроку", 210, 17, accent, "lm")
        put(d, (x + 435, 502), number(offer.net) + " мон.", 190, 21, WHITE, "rm")
    d.ellipse((477, 240, 533, 296), fill=INK, outline=mix(MINT, 0.55), width=2)
    for y, sign, color in [(261, 1, BLUE), (275, -1, LILAC)]:
        d.line((491, y, 519, y), color, 3)
        d.line((505 + sign * 7, y - 6, 505 + sign * 14, y, 505 + sign * 7, y + 6), color, 3)
    return png(im)
