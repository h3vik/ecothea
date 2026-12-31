from contextlib import closing
import logging
from pathlib import Path
import time
import aiosqlite
import discord
from core import pirate
from core.config import DB_TIMEOUT

ASSETS = Path(__file__).resolve().parents[1] / "assets" / "pirate"


async def announce(i, private=False):
    text = (f"🏴‍☠️ **{i.user.mention} находит пиратский жетон!**\n"
            "Жетон сохранён в `/items`. Там можно открыть бесплатный магазин на 7 дней "
            "или оставить жетон до следующего сезона.")
    for name in ("drop.gif", "mini.gif"):
        path = ASSETS / name
        try:
            if path.stat().st_size <= getattr(i.guild, "filesize_limit", 8_000_000):
                with closing(discord.File(path, filename="alatea.gif")) as file:
                    await i.followup.send(text, file=file, ephemeral=private)
                return
        except (OSError, discord.HTTPException):
            logging.getLogger(__name__).warning("Ошибка отправки %s", name, exc_info=True)
    await i.followup.send(text, ephemeral=private)


class Activate(discord.ui.View):
    def __init__(self, path, guild, uid, token):
        super().__init__(timeout=180)
        self.path, self.guild, self.uid, self.token = path, guild, uid, token

    async def interaction_check(self, i):
        return i.user.id == self.uid and i.guild_id == self.guild

    @discord.ui.button(label="Активировать на 7 дней", emoji="🪙", style=discord.ButtonStyle.success)
    async def use(self, i, button):
        await i.response.defer()
        async with aiosqlite.connect(self.path, timeout=DB_TIMEOUT) as db:
            await db.execute("BEGIN IMMEDIATE")
            now = time.time()
            ok = await pirate.activate(db,self.guild,self.uid,self.token,now)
            await db.commit()
        self.stop()
        text = (f"🪙 Доступ открыт до <t:{int(now + pirate.DURATION)}:f>. Загляните в `/shop`!"
                if ok else "Этот жетон уже использован или магазин открыт. Проверьте `/items`.")
        await i.edit_original_response(content=text, embed=None, view=None)

    @discord.ui.button(label="Оставить на потом")
    async def later(self, i, button):
        self.stop()
        await i.response.edit_message(content="Жетон останется в `/items` даже после вайпа.", embed=None, view=None)


async def inventory(i, path):
    guild,uid = i.guild_id,i.user.id
    if not guild:
        return
    async with aiosqlite.connect(path, timeout=DB_TIMEOUT) as db:
        active = await pirate.active(db,guild,uid)
        tokens = await pirate.pending(db,guild,uid)
    view = None
    if active:
        note = f"Бонус в `/shop` действует до <t:{int(active.until)}:f>. День **{active.day+1}/7** · получено за всё время: **{len(active.claimed)}**."
        if tokens:
            note += f"\nВ запасе **{len(tokens)}**. Можно передать через `/trade` или активировать после окончания доступа."
    elif tokens:
        note = (f"В запасе **{len(tokens)}**. До активации жетон можно передать в `/trade`.\nПосле активации в течение **7 дней** в `/shop` "
                "каждые 24 часа можно бесплатно забрать по одному экземпляру каждого предмета. Роли, услуги и специализации доступны один раз за жетон. "
                "Товары с начислением монет оплачиваются как обычно.\n\n"
                "Бесплатные вещи нельзя обменять или продать. Условия ролей и специализаций сохраняются. "
                "Сам жетон переживёт вайп, сезонные покупки сбросятся по обычным правилам.")
        view = Activate(path,guild,uid,tokens[0][0])
    else:
        return
    return dict(embed=discord.Embed(title="🏴‍☠️ Пиратский жетон",description=note,color=0xFFBF32),view=view)
