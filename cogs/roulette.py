from core.quest_service import advance
import discord
from discord.ext import commands
from discord import app_commands
import aiosqlite
import random
import asyncio
from datetime import datetime
from core.config import DB_PATH, DB_TIMEOUT

import io
from ui.season_cards import RED_NUMBERS, spin, result_card

LUDIK_ROLE_ID = 1575241609019265186


def _has_beggar_role(member: discord.abc.User | None) -> bool:
    if isinstance(member, discord.Member):
        return any("Нищий" in r.name for r in member.roles)
    return False


class Roulette(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="roulette", description="Сыграть в рулетку")
    @app_commands.describe(
        bet="Сколько монет поставить?", choice="Красное, чёрное, зелёное или число от 0 до 36"
    )
    async def roulette(self, interaction: discord.Interaction, bet: int, choice: str):
        if _has_beggar_role(interaction.user):
            await interaction.response.send_message(
                "❌ Роли **Нищий** запрещено играть в казино - сначала расплатитесь с долгами через `/work`!",
                ephemeral=True,
            )
            return

        choice = choice.lower().strip()
        choice = {
            "красное": "red",
            "чёрное": "black",
            "черное": "black",
            "зелёное": "green",
            "зеленое": "green",
        }.get(choice, choice)

        if bet <= 0:
            await interaction.response.send_message("❌ Ставка должна быть больше нуля!", ephemeral=True)
            return

        if choice not in ["red", "black", "green"]:
            try:
                number_choice = int(choice)
                if number_choice < 0 or number_choice > 36:
                    raise ValueError
            except ValueError:
                await interaction.response.send_message(
                    "❌ Выберите красное, чёрное, зелёное или число от 0 до 36.", ephemeral=True
                )
                return
        else:
            number_choice = None

        await interaction.response.defer()

        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            today_str = datetime.now().strftime("%Y-%m-%d")

            async with db.execute(
                "SELECT currency_symbol, roulette_min_bet, roulette_max_bet, roulette_daily_limit FROM settings WHERE id = 1"
            ) as cursor:
                row = await cursor.fetchone()
                symbol, min_bet, max_bet, daily_limit = row

            has_ludik_role = any(r.id == LUDIK_ROLE_ID for r in interaction.user.roles)
            actual_limit = daily_limit * 2 if has_ludik_role else daily_limit
            if number_choice is not None:
                max_bet = min(max_bet, 2000)
            actual_max_bet = max_bet * 3 // 2 if has_ludik_role else max_bet

            if bet < min_bet:
                await interaction.followup.send(
                    f"❌ Минимальная ставка - **{min_bet:,}** {symbol}.", ephemeral=True
                )
                return

            if bet > actual_max_bet:
                await interaction.followup.send(
                    f"❌ Максимальная ставка - **{actual_max_bet:,}** {symbol}.", ephemeral=True
                )
                return

            # Reserve the stake and consume a daily play as one transaction.
            await db.execute("BEGIN IMMEDIATE")
            balance, plays = (
                await db.execute_fetchall(
                    """SELECT balance,CASE WHEN last_roulette_date=?
              THEN coalesce(roulette_plays_today,0) ELSE 0 END FROM users WHERE user_id=?""",
                    (today_str, interaction.user.id),
                )
                or [(0, 0)]
            )[0]
            if plays >= actual_limit or balance < bet:
                await db.rollback()
                error = (
                    f"Сегодня вы уже сыграли максимальное число партий в рулетку ({actual_limit})."
                    if plays >= actual_limit
                    else f"Недостаточно средств. Баланс **{balance:,}** {symbol}."
                )
                await interaction.followup.send(error, ephemeral=True)
                return
            await db.execute(
                """UPDATE users SET eco_source='games',balance=balance-?,
                last_roulette_date=?,roulette_plays_today=? WHERE user_id=?""",
                (bet, today_str, plays + 1, interaction.user.id),
            )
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

            await advance(
                db,
                interaction.user.id,
                "casino",
                member=interaction.user,
                unique={"game_modes": "roulette"},
                extra={"roulette_win": int(is_win)},
            )
            if is_win:
                await db.execute(
                    "UPDATE users SET eco_source='games',balance = balance + ? WHERE user_id = ?",
                    (payout, interaction.user.id),
                )
                result_text = f"🎉 Вы выиграли **{payout - bet:,}** {symbol} (выплата {multiplier_text})!"
                status_emoji = "✅"
            else:
                result_text = f"❌ Вы проиграли **{bet:,}** {symbol}."
                status_emoji = "💀"

            async with db.execute(
                "SELECT balance FROM users WHERE user_id = ?", (interaction.user.id,)
            ) as cursor:
                new_balance = (await cursor.fetchone())[0]
            await db.commit()
        choice_text = {"red": "красное", "black": "чёрное", "green": "зелёное"}.get(
            choice, str(number_choice)
        )
        stake = f"{bet:,} · {choice_text}".replace(",", " ")
        embed = discord.Embed(
            title=f"{status_emoji} Рулетка · {winning_number} {color_emoji}",
            color=embed_color,
            description=f"{result_text}\nСтавка **{bet:,}** {symbol} на {choice_text} · Баланс **{new_balance:,}** {symbol}",
        )
        try:
            gif = await asyncio.to_thread(spin)
            await interaction.edit_original_response(
                attachments=[discord.File(io.BytesIO(gif), filename="spin.gif")]
            )
            await asyncio.sleep(2.4)
        except (discord.HTTPException, asyncio.TimeoutError, OSError):
            pass
        try:
            raw = await asyncio.to_thread(result_card, winning_number, stake, payout - bet, new_balance)
            embed.set_image(url="attachment://roulette.png")
            await interaction.edit_original_response(
                content=None,
                embed=embed,
                attachments=[discord.File(io.BytesIO(raw), filename="roulette.png")],
            )
        except (discord.HTTPException, OSError):
            embed.set_image(url=None)
            await interaction.edit_original_response(content=None, embed=embed, attachments=[])


async def setup(bot):
    await bot.add_cog(Roulette(bot))
