import time, io, asyncio
import discord, aiosqlite
from PIL import Image, ImageDraw
from core import specs as sp
from core.config import DB_TIMEOUT
from ui.market_art import put, mix, INK, WHITE, number, png


_SPEC_ICONS = {"luck": "🍀", "risk": "🎲", "curse": "💀", "clock": "⏳"}
_SPEC_ICONS.update(getattr(sp, "ICONS", {}))


def banner(k, price, status):
    name, _, accent, _ = sp.CAT[k]
    im = Image.new("RGB", (820, 192), INK)
    d = ImageDraw.Draw(im)
    d.rounded_rectangle(
        (5, 5, 814, 186), 22, fill=mix(accent, 0.07), outline=mix(accent, 0.45), width=2
    )
    for radius in (74, 65, 57):
        d.ellipse(
            (709 - radius, 96 - radius, 709 + radius, 96 + radius),
            outline=mix(accent, 0.34),
            width=2,
        )
    if k == "luck":
        for x, y in [(690, 77), (728, 77), (690, 115), (728, 115)]:
            d.ellipse((x - 17, y - 17, x + 17, y + 17), fill=accent)
        d.line((709, 96, 731, 139), accent, 5)
    elif k == "clock":
        d.polygon([(681, 61), (737, 61), (684, 133), (734, 133)], fill=accent)
        for y in (56, 138):
            d.line((674, y, 744, y), WHITE, 4)
    elif k == "risk":
        d.rounded_rectangle((674, 61, 744, 131), 12, fill=accent)
        for x, y in [(690, 77), (728, 77), (709, 96), (690, 115), (728, 115)]:
            d.ellipse((x - 5, y - 5, x + 5, y + 5), fill=INK)
    else:
        d.polygon([(661, 96), (709, 62), (757, 96), (709, 130)], fill=accent)
        d.ellipse((688, 75, 730, 117), fill=INK)
        d.ellipse((702, 82, 716, 110), fill=accent)
    put(d, (36, 40), "ECOTHEA   /   СПЕЦИАЛИЗАЦИИ", 520, 16, accent, "lm")
    put(d, (34, 93), name, 574, 38, WHITE, "lm")
    put(
        d,
        (36, 148),
        status if not price else f"{number(price)} монет",
        550,
        23,
        accent,
        "lm",
    )
    return png(im)


class Entry(discord.ui.Button):
    def __init__(self, uid, path, row=None):
        super().__init__(
            label="Специализации",
            emoji="✨",
            style=discord.ButtonStyle.primary,
            row=row,
        )
        self.uid, self.path = uid, path

    async def callback(self, i):
        if i.user.id != self.uid:
            return await i.response.send_message(
                "Откройте своё меню через /items.", ephemeral=True
            )
        await i.response.defer(ephemeral=True, thinking=True)
        await panel(i, self.path)


class Menu(discord.ui.View):
    def __init__(self, uid, path, k, price, locked, confirm, owned_keys):
        super().__init__(timeout=150)
        self.uid = uid
        select = discord.ui.Select(
            options=[
                discord.SelectOption(label=v[0], emoji=_SPEC_ICONS.get(key, '✨'), value=key, default=k == key)
                for key, v in sp.CAT.items() if key in owned_keys
            ]
        )

        async def change(i):
            await i.response.defer()
            await panel(i, path, select.values[0])

        select.callback = change
        self.add_item(select)
        b = discord.ui.Button(
            label=("Подтвердить списание и начать" if price else "Подтвердить смену")
            if confirm
            else ("Купить и включить" if price else "Включить"),
            style=discord.ButtonStyle.danger
            if confirm
            else discord.ButtonStyle.success,
            disabled=locked,
        )

        async def click(i):
            await i.response.defer()
            if not confirm:
                return await panel(i, path, k, True)
            async with aiosqlite.connect(path, timeout=DB_TIMEOUT) as db:
                await db.execute("BEGIN IMMEDIATE")
                try:
                    await sp.choose(db, i.user, k, time.time(), price)
                    await db.commit()
                    msg = "✅ Специализация активирована."
                except ValueError as e:
                    await db.rollback()
                    msg = str(e)
            await panel(i, path, k, msg=msg)

        b.callback = click
        self.add_item(b)
        if confirm:
            back = discord.ui.Button(label="Отмена")

            async def cancel(i):
                await i.response.defer()
                await panel(i, path, k)

            back.callback = cancel
            self.add_item(back)

    async def interaction_check(self, i):
        return self.uid == i.user.id


async def panel(i, path, k=None, confirm=False, msg=""):
    uid = i.user.id
    now = time.time()
    async with aiosqlite.connect(path, timeout=DB_TIMEOUT) as db:
        await db.execute("BEGIN IMMEDIATE")
        await sp.progress(db, uid, now, {})
        old = await sp.row(db, "SELECT kind,changed FROM specs WHERE uid=?", uid)
        active, changed = old or (None, 0)
        owned_keys = {key for key, in await db.execute_fetchall("SELECT kind FROM careers WHERE uid=?", (uid,))}
        if not owned_keys:
            await db.commit()
            await db.close()
            return await i.edit_original_response(content="Приобретите специализацию в общем списке товаров /shop.", attachments=[], view=None)
        if k not in owned_keys:
            k = active if active in owned_keys else next(key for key in sp.CAT if key in owned_keys)
        owned = await sp.row(
            db, "SELECT total FROM careers WHERE uid=? AND kind=?", uid, k
        )
        info, badge = await sp.summary(db, uid, now)
        await db.commit()
    name, base, accent, desc = sp.CAT[k]
    price = 0 if owned else base
    reason = ""
    if any("Нищий" in r.name for r in i.user.roles):
        reason = "Нищему специализации недоступны."
    elif k == active:
        reason = "Сейчас активна"
    elif active == "curse":
        reason = "Сначала завершите испытание."
    elif k == "curse" and owned:
        reason = "Испытание уже пройдено в этом сезоне."
    elif k == "curse" and now + 30 * sp.DAY > sp.cutoff(now):
        reason = "До вайпа меньше 30 дней."
    elif now < changed + 3 * sp.DAY:
        reason = f"Смена доступна <t:{int(changed + 3 * sp.DAY)}:R>."
    text = [
        msg,
        desc,
        "Можно выбрать одну специализацию. Смена раз в 72 часа. Покупки действуют до вайпа.",
        info,
        reason,
    ]
    if owned:
        text.append(
            f"{'Итог испытаний' if k == 'curse' else 'Выплаты'} за сезон **{owned[0]:,}** · Цена покупки **{base:,}**"
        )
        if k=="curse":text.append(f"С учётом покупки **{owned[0]-base:+,}**")
    if confirm and not reason:
        text.append(
            f"**Включить «{name}» за {price:,} монет?**"
            + (" Штрафы действуют и в дни отсутствия." if k == "curse" else "")
        )
    raw = await asyncio.to_thread(
        banner, k, price, "Активна" if active == k else "Приобретено"
    )
    await i.edit_original_response(
        content="\n\n".join(filter(bool, text)),
        attachments=[discord.File(io.BytesIO(raw), filename="spec.png")],
        view=Menu(uid, path, k, price, bool(reason), confirm, owned_keys),
    )
