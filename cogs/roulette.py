import discord
from discord.ext import commands
from discord import app_commands
import aiosqlite
import random
import asyncio
from datetime import datetime
from core.config import DB_PATH

RED_NUMBERS = [1, 3, 5, 7, 9, 12, 14, 16, 18, 19, 21, 23, 25, 27, 30, 32, 34, 36]

LUDIK_ROLE_ID = 1575241609019265186


def _has_beggar_role(member: discord.abc.User | None) -> bool:
    if isinstance(member, discord.Member):
        return any("Нищий" in r.name for r in member.roles)
    return False


class Roulette(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="roulette", description="Сыграть в Рулетку")
    @app_commands.describe(
        bet="Сколько монет поставить?",
        choice="На что ставим: red, black, green или число (0-36)"
    )
    async def roulette(self, interaction: discord.Interaction, bet: int, choice: str):
        if _has_beggar_role(interaction.user):
            await interaction.response.send_message(
                "❌ Роли **Нищий** запрещено играть в казино — сначала расплатитесь с долгами через `/work`!",
                ephemeral=True
            )
            return

        choice = choice.lower().strip()

        if bet <= 0:
            await interaction.response.send_message("❌ Ставка должна быть больше нуля!", ephemeral=True)
            return

        if choice not in ["red", "black", "green"]:
            try:
                number_choice = int(choice)
                if number_choice < 0 or number_choice > 36:
                    raise ValueError
            except ValueError:
                await interaction.response.send_message("❌ Выбери: `red`, `black`, `green` или число от `0` до `36`.", ephemeral=True)
                return
        else:
            number_choice = None

        async with aiosqlite.connect(DB_PATH) as db:
            today_str = datetime.now().strftime("%Y-%m-%d")

            async with db.execute("SELECT currency_symbol, roulette_min_bet, roulette_max_bet, roulette_daily_limit FROM settings WHERE id = 1") as cursor:
                row = await cursor.fetchone()
                symbol, min_bet, max_bet, daily_limit = row

            has_ludik_role = any(r.id == LUDIK_ROLE_ID for r in interaction.user.roles)
            actual_limit = daily_limit * 2 if has_ludik_role else daily_limit
            actual_max_bet = max_bet * 2 if has_ludik_role else max_bet

            if bet < min_bet:
                await interaction.response.send_message(f"❌ Минимальная ставка — **{min_bet:,}** {symbol}.", ephemeral=True)
                return

            if bet > actual_max_bet:
                await interaction.response.send_message(f"❌ Максимальная ставка — **{actual_max_bet:,}** {symbol}.", ephemeral=True)
                return

            async with db.execute("SELECT last_bj_date, bj_plays_today FROM users WHERE user_id = ?", (interaction.user.id,)) as cursor:
                u_row = await cursor.fetchone()
                last_date, plays_today = u_row if u_row else ("", 0)

            if last_date != today_str:
                await db.execute("UPDATE users SET last_bj_date = ?, bj_plays_today = 0 WHERE user_id = ?", (today_str, interaction.user.id))
                plays_today = 0

            if plays_today >= actual_limit:
                await interaction.response.send_message(f"❌ Вы достигли дневного лимита в **{actual_limit}** игр в Рулетку!", ephemeral=True)
                return

            async with db.execute("SELECT balance FROM users WHERE user_id = ?", (interaction.user.id,)) as cursor:
                user_row = await cursor.fetchone()
                if not user_row:
                    await db.execute("INSERT INTO users (user_id, balance) VALUES (?, 0)", (interaction.user.id,))
                    await db.commit()
                    balance = 0
                else:
                    balance = user_row[0]

            if balance < bet:
                await interaction.response.send_message(f"❌ Недостаточно средств! Ваш баланс: {balance:,} {symbol}", ephemeral=True)
                return

            await db.execute("UPDATE users SET balance = balance - ?, bj_plays_today = bj_plays_today + 1 WHERE user_id = ?", (bet, interaction.user.id))

            now = datetime.now()
            today = now.strftime("%Y-%m-%d")
            current_week = now.strftime("%Y-W%W")
            current_month = now.strftime("%Y-%m")

            async with db.execute("SELECT id, progress, target, is_completed, period, last_reset FROM user_quests WHERE user_id = ? AND quest_type = 'casino' AND is_completed = 0", (interaction.user.id,)) as q_cursor:
                quests = await q_cursor.fetchall()

            for q in quests:
                q_id, progress, target, is_completed, period, last_reset = q
                is_valid = False
                if period == "daily" and last_reset == today:
                    is_valid = True
                elif period == "weekly" and last_reset == current_week:
                    is_valid = True
                elif period == "monthly" and last_reset == current_month:
                    is_valid = True

                if is_valid:
                    new_progress = progress + 1
                    if new_progress >= target:
                        await db.execute("UPDATE user_quests SET progress = ?, is_completed = 1 WHERE id = ?", (target, q_id))
                    else:
                        await db.execute("UPDATE user_quests SET progress = ? WHERE id = ?", (new_progress, q_id))

            await db.commit()

        await interaction.response.send_message("🎡 **Колесо рулетки крутится...**\n*Делайте ваши ставки, господа!*")
        msg = await interaction.original_response()

        for _ in range(5):
            fake_num = random.randint(0, 36)
            if fake_num == 0:
                fake_color = "🟢"
            elif fake_num in RED_NUMBERS:
                fake_color = "🔴"
            else:
                fake_color = "⚫"

            await asyncio.sleep(0.7)
            await msg.edit(content=f"🎡 **Колесо рулетки крутится...**\n**[ {fake_color} {fake_num} {fake_color} ]**")

        winning_number = random.randint(0, 36)

        if winning_number == 0:
            winning_color = "green"
            color_emoji = "🟢"
            embed_color = discord.Color.green()
        elif winning_number in RED_NUMBERS:
            winning_color = "red"
            color_emoji = "🔴"
            embed_color = discord.Color.red()
        else:
            winning_color = "black"
            color_emoji = "⚫"
            embed_color = discord.Color.dark_grey()

        await asyncio.sleep(0.7)
        await msg.edit(content=f"🎡 **Колесо остановилось!**\n**[ {color_emoji} {winning_number} {color_emoji} ]**")

        await asyncio.sleep(1.5)

        is_win = False
        payout = 0
        multiplier_text = ""

        if number_choice is not None:
            if number_choice == winning_number:
                is_win = True
                payout = bet * 36
                multiplier_text = "x36"
        else:
            if choice == winning_color:
                is_win = True
                payout = bet * 2
                multiplier_text = "x2"

        async with aiosqlite.connect(DB_PATH) as db:
            if is_win:
                await db.execute("UPDATE users SET balance = balance + ? WHERE user_id = ?", (payout, interaction.user.id))
                await db.commit()
                result_text = f"🎉 Вы выиграли **{payout - bet:,}** {symbol} (выплата {multiplier_text})!"
                status_emoji = "✅"
            else:
                result_text = f"❌ Вы проиграли **{bet:,}** {symbol}."
                status_emoji = "💀"

            async with db.execute("SELECT balance FROM users WHERE user_id = ?", (interaction.user.id,)) as cursor:
                new_balance = (await cursor.fetchone())[0]

        display_symbol = "🪙" if ":" in symbol else symbol

        embed = discord.Embed(
            title=f"{status_emoji} Рулетка",
            description=result_text,
            color=embed_color
        )
        embed.add_field(name="Выпало число", value=f"**{winning_number}** {color_emoji}", inline=False)
        embed.add_field(name="Ваша ставка", value=f"**{bet:,}** {symbol} на **{choice}**", inline=False)
        embed.set_footer(text=f"Ваш баланс: {new_balance:,} {display_symbol}")

        await msg.edit(content=None, embed=embed)


async def setup(bot):
    await bot.add_cog(Roulette(bot))
