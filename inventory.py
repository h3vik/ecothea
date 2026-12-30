"""Activate shop and case rewards through one inventory."""

import time
from datetime import datetime

import aiosqlite
import discord
from discord import app_commands
from discord.ext import commands

from core.config import DB_PATH, DB_TIMEOUT
from core.quest_service import QuestError, action, advance
from core.season import COIN
from parasite_system import parasite_manager, PARASITE_ROLE_ID


async def inventory_autocomplete(interaction: discord.Interaction, current: str):
    async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
        rows = await db.execute_fetchall(
            """SELECT DISTINCT s.name FROM inventory i
            JOIN shop_items s ON i.item_id=s.id WHERE i.user_id=? ORDER BY s.name""",
            (interaction.user.id,),
        )
    return [
        app_commands.Choice(name=name[:100], value=name)
        for (name,) in rows
        if current.casefold() in name.casefold()
    ][:25]


async def activate(db, member, guild, name):
    uid = member.id
    await db.execute("BEGIN IMMEDIATE")
    rows = await db.execute_fetchall(
        """SELECT i.id,i.charges,s.role_id,s.add_balance,s.message,s.is_key,g.code
        FROM inventory i JOIN shop_items s ON i.item_id=s.id LEFT JOIN season_goods g ON g.id=s.id
        WHERE i.user_id=? AND s.name=? ORDER BY i.charges,i.prize_case IS NOT NULL,i.id LIMIT 1""",
        (uid, name),
    )
    if not rows:
        raise QuestError("Этого предмета нет в инвентаре.")
    iid, charges, rid, money, message, key, code = rows[0]
    if key or "Кейс:" in name:
        raise QuestError("Для кейсов и ключей откройте `/cases`.")
    await db.execute("INSERT OR IGNORE INTO users(user_id,balance) VALUES(?,0)", (uid,))
    last, invisible = (
        await db.execute_fetchall("SELECT last_work,is_invisible FROM users WHERE user_id=?", (uid,))
    )[0]
    text = message or "Готово!"
    if code == "energy":
        cooldown = 60 if any("Нищий" in r.name for r in member.roles) else 3600
        if await db.execute_fetchall("SELECT 1 FROM work_choices WHERE uid=?", (uid,)):
            raise QuestError("Сначала завершите интерактивную смену. Заряд сохранён.")
        if time.time() - (last or 0) >= cooldown:
            raise QuestError("Смена уже доступна. Заряд сохранён.")
        await db.execute("UPDATE users SET last_work=CASE WHEN EXISTS(SELECT 1 FROM specs WHERE uid=user_id AND kind='clock') THEN ? ELSE 0 END WHERE user_id=?", (time.time()-3600,uid))
        text = f"Смена доступна прямо сейчас в `/work`. Осталось зарядов **{charges - 1}/5**."
    elif code == "coupon":
        await db.execute("UPDATE users SET swap_tokens=swap_tokens+1 WHERE user_id=?", (uid,))
        text = "Следующая платная замена в `/quests` будет бесплатной. Лимит замен прежний."
    elif code == "freeze":
        await db.execute("UPDATE users SET skips=skips+1 WHERE user_id=?", (uid,))
        text = "Защита серии включена. Если пропустите один день, следующий `/daily` продолжит серию."
    elif code == "order":
        text = await action(db, member, "order", datetime.now())
    elif rid:
        role = guild.get_role(int(rid)) if guild else None
        if not role:
            raise QuestError("Роль не найдена на сервере. Предмет сохранён.")
        if "Нищий" in getattr(role, "name", ""):
            from core import specs
            if await specs.active(db,member.id)=="curse":
                raise QuestError("Сначала завершите испытание Проклятого.")
        if role in member.roles:
            raise QuestError("Эта роль у вас уже есть. Предмет сохранён.")
        try:
            await member.add_roles(role, reason="Активация приза из инвентаря")
        except discord.HTTPException:
            raise QuestError("Не удалось выдать роль. Проверьте права бота. Предмет сохранён.")
        if rid == PARASITE_ROLE_ID:
            await parasite_manager.mark_owner_ready(db, uid)
        text = f"Вам выдана роль {role.mention}."
        if rid == PARASITE_ROLE_ID:
            text += " Настройте цели в `/items`."
    elif "эликсир" in name.lower():
        await db.execute(
            "INSERT INTO case_boosts(user_id,mult,expires) VALUES(?,200,?)", (uid, time.time() + 3600)
        )
        text = "На один час включён личный множитель ×2."
    if money:
        await db.execute(
            "UPDATE users SET eco_source='items',balance=balance+? WHERE user_id=?", (money, uid)
        )
        text += f"\nБаланс изменился на **{money:+,}** {COIN}."
    if code == "energy" and charges > 1:
        await db.execute("UPDATE inventory SET charges=charges-1 WHERE id=?", (iid,))
    else:
        await db.execute("DELETE FROM inventory WHERE id=?", (iid,))
    await advance(db, uid, "item_use", member=member)
    await db.commit()
    return text, bool(invisible or code)


class Inventory(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="inventory", description="Посмотреть свой инвентарь")
    async def inventory(self, interaction: discord.Interaction):
        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            can_sell = await db.execute_fetchall(
                """SELECT 1 FROM inventory i JOIN shop_items s ON s.id=i.item_id
                WHERE i.user_id=? AND i.prize_case IS NOT NULL AND (s.price>=2 OR i.case_value>=2) LIMIT 1""",
                (interaction.user.id,),
            )
            rows = await db.execute_fetchall(
                """SELECT coalesce(c.name,s.name),COUNT(*),g.code,SUM(i.charges),s.message,s.role_id,(s.is_key OR c.id IS NOT NULL)
                FROM inventory i JOIN shop_items s ON s.id=i.item_id LEFT JOIN season_goods g ON g.id=s.id LEFT JOIN cases c ON s.name='Кейс: ' || c.id
                WHERE i.user_id=? GROUP BY s.id ORDER BY s.role_id IS NULL,s.is_key,s.name""",
                (interaction.user.id,),
            )
        embed = discord.Embed(
            title="🎒 Инвентарь",
            color=0x40BDA4,
            description="Активируйте предмет через `/use`. Кейсы и ключи открываются в `/cases`."
            if rows
            else "Здесь появятся покупки из `/shop` и призы из кейсов.",
        )
        pages = []
        for name, n, code, charges, msg, rid, key in rows:
            if len(embed.fields) >= 12 or len(embed) > 5100:
                pages.append(embed)
                embed = discord.Embed(title="🎒 Инвентарь", color=0x40BDA4)
            note = (
                f"Роль <@&{rid}> · `/use`"
                if rid
                else "`/cases`"
                if key or "Кейс:" in name
                else msg or "`/use`"
            )
            if code == "energy":
                note = f"Всего зарядов **{charges}** · `/use` снимает ожидание смены."
            embed.add_field(name=f"{name}   ×{n}"[:256], value=note[:340], inline=False)
        pages.append(embed)
        from ui.exchange_views import SellButton

        if rows:
            pages[0].description += "\nОбмен с игроком - `/trade`. Продажа призов - `/sell`."
        view = SellButton(interaction.user.id, DB_PATH) if can_sell else None
        await interaction.response.send_message(embed=pages[0], ephemeral=True, view=view)
        for extra in pages[1:]:
            await interaction.followup.send(embed=extra, ephemeral=True)

    @app_commands.command(name="sell", description="Продать приз из кейса за полцены")
    @app_commands.guild_only()
    async def sell(self, interaction: discord.Interaction):
        from ui.exchange_views import start_sale

        await start_sale(interaction, DB_PATH)

    @app_commands.command(name="trade", description="Обменяться предметами и монетами с другим игроком")
    @app_commands.describe(member="С кем хотите обменяться?")
    @app_commands.guild_only()
    async def trade(self, interaction: discord.Interaction, member: discord.Member):
        from ui.exchange_views import invite

        await invite(interaction, member, DB_PATH)

    @app_commands.command(name="use", description="Использовать предмет из инвентаря")
    @app_commands.describe(item_name="Начните вводить название предмета")
    @app_commands.autocomplete(item_name=inventory_autocomplete)
    async def use(self, interaction: discord.Interaction, item_name: str):
        await interaction.response.defer(ephemeral=True)
        try:
            async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
                text, hidden = await activate(db, interaction.user, interaction.guild, item_name)
        except QuestError as exc:
            await interaction.edit_original_response(content=str(exc))
            return
        embed = discord.Embed(title=item_name[:256], description=text, color=0x40BDA4)
        if hidden:
            await interaction.edit_original_response(embed=embed)
        else:
            await interaction.edit_original_response(content="Предмет активирован.")
            await interaction.followup.send(
                embed=embed, ephemeral=False, allowed_mentions=discord.AllowedMentions.none()
            )


async def setup(bot):
    await bot.add_cog(Inventory(bot))
