import discord
from discord.ext import commands
from discord import app_commands
import aiosqlite
from core.config import DB_PATH, DB_TIMEOUT

PARASITE_ROLE_ID = 1575191283243425962


class Profile(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="balance", description="Посмотреть эко-профиль (свой или чужой)")
    @app_commands.describe(user="Пользователь, чей профиль вы хотите посмотреть (оставьте пустым для своего)")
    async def balance(self, interaction: discord.Interaction, user: discord.Member = None):
        target_user = user or interaction.user
        viewer = interaction.user
        is_admin = viewer.guild_permissions.administrator

        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            async with db.execute("""
                SELECT u.balance, u.bank_balance, u.donated, u.cases_opened, u.is_invisible, u.has_paid_debt, u.parasite_earned, u.has_parasite_role_ever,
                       COALESCE((SELECT total FROM quest_history WHERE user_id=u.user_id),0)
                       + (SELECT COUNT(*) FROM user_quests WHERE user_id=u.user_id AND is_completed=2),
                       (SELECT currency_symbol FROM settings WHERE id = 1),
                       (SELECT COUNT(*) + 1 FROM users
                        WHERE (COALESCE(balance, 0) + COALESCE(bank_balance, 0)) > (COALESCE(u.balance, 0) + COALESCE(u.bank_balance, 0)))
                FROM users u WHERE u.user_id = ?
            """, (target_user.id,)) as cursor:
                row = await cursor.fetchone()

            if not row:
                if target_user.id == viewer.id:
                    await db.execute("INSERT INTO users (user_id, balance, bank_balance) VALUES (?, 0, 0)", (target_user.id,))
                    await db.commit()
                balance, bank_balance, donated, cases_opened, is_invisible, has_paid_debt, parasite_earned, has_parasite_ever, quests_completed, symbol, top_place = 0, 0, 0, 0, 0, 0, 0, 0, 0, "🪙", "???"
            else:
                balance, bank_balance, donated, cases_opened, is_invisible, has_paid_debt, parasite_earned, has_parasite_ever, quests_completed, symbol, top_place = row

            is_beggar_now = any("Нищий" in role.name for role in target_user.roles)
            total,premiums,aid_done = (await db.execute_fetchall("SELECT daily_total,premiums,aid_done FROM users WHERE user_id=?", (target_user.id,)) or [(0,0,0)])[0]
        has_shield = False
        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            async with db.execute("SELECT name FROM shop_items WHERE is_protected = 1") as cursor:
                protected_roles = await cursor.fetchall()
        for p_role in protected_roles:
            if discord.utils.get(target_user.roles, name=p_role[0]):
                has_shield = True
                break

        achievements = []
        for threshold,title in [(500000,"💎 Легенда сервера"),(250000,"🥇 Покровитель"),(100000,"🥈 Меценат"),(25000,"🥉 Благотворитель")]:
            if donated>=threshold:
                achievements.append(title)
                break
        if total>=30: achievements.append(f"📅 Дейлики • {min(3,total//30)*30}")
        if is_beggar_now and not has_paid_debt:
            if bank_balance>=-250000: achievements.append("💼 Почти свободен")
            elif bank_balance>=-500000: achievements.append("🪙 На полпути")
            elif bank_balance>=-750000: achievements.append("🥺 Первые сбережения")
        if cases_opened >= 50:
            achievements.append("📦 Коллекционер")
        if quests_completed >= 100:
            achievements.append("📜 Трудяга")
        if has_shield:
            achievements.append("🛡️ Неприкосновенный")
        if has_paid_debt == 1:
            achievements.append("👑 Из грязи в князи")
        if has_parasite_ever == 1:
            achievements.append("🕵️ Паразит")

        ach_text = " | ".join(achievements) if achievements else "*Пока нет достижений*"

        embed = discord.Embed(
            color=discord.Color.from_rgb(43, 45, 49)
        )

        embed.description = f"\n\n### 👤 {target_user.display_name}\nID: {target_user.id}\n"

        if is_invisible == 1:
            embed.description += "\n👻 **Статус:** Невидимый\n"

        hide_money = (is_invisible == 1) and (viewer.id != target_user.id) and not is_admin

        if hide_money:
            display_balance = "???"
            display_bank = "???"
            display_top = "???"
        else:
            display_balance = f"{balance:,}"
            display_bank = f"{bank_balance:,}"
            display_top = f"#{top_place}"

        embed.description += (
            f"\n💰 **Финансы**\n"
            f"┣ 💵 Карман: **{display_balance}** {symbol}\n"
            f"┣ 🏦 Банк: **{display_bank}** {symbol}\n"
            f"┣ 🏆 Место в топе: **{display_top}**\n"
            f"┗ ❤️ Пожертвовано: **{donated:,}** {symbol}\n"
        )

        embed.description += (
            f"\n📊 **Статистика**\n"
            f"┣ 📦 Открыто кейсов: **{cases_opened}**\n"
            f"┗ 📜 Выполнено квестов: **{quests_completed}**\n"
        )

        has_parasite_role = any(r.id == PARASITE_ROLE_ID for r in target_user.roles)
        if has_parasite_ever == 1 or has_parasite_role or parasite_earned > 0:
            embed.description += f"\n🕵️ **Паразитизм**\n┗ Общий доход: **{parasite_earned:,}** {symbol}\n"

        embed.description += f"\n🏆 **Достижения**\n> {ach_text}"

        if is_beggar_now and not aid_done and balance + bank_balance < 0 and (target_user.id==interaction.user.id or not is_invisible):
            embed.description += f"\n🥺 Премии за сезон **{premiums:,} / 900 000**"
        if has_paid_debt: embed.colour=0xE2B650
        embed.set_thumbnail(url=target_user.display_avatar.url)

        is_ephemeral = (is_invisible == 1) and (viewer.id == target_user.id)

        await interaction.response.send_message(embed=embed, ephemeral=is_ephemeral)


async def setup(bot):
    await bot.add_cog(Profile(bot))
