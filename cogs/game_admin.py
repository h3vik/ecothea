import discord
from discord.ext import commands
from discord import app_commands
import aiosqlite
from core.config import DB_PATH, DB_TIMEOUT


class BlackjackSettingsModal(discord.ui.Modal, title="Настройки Соло Блэкджека"):
    def __init__(self, min_bet, max_bet, daily_limit):
        super().__init__()
        self.min_bet_input = discord.ui.TextInput(label="Мин. ставка", default=str(min_bet), max_length=10)
        self.max_bet_input = discord.ui.TextInput(label="Макс. ставка", default=str(max_bet), max_length=10)
        self.limit_input = discord.ui.TextInput(label="Лимит игр в день", default=str(daily_limit), max_length=3)
        self.add_item(self.min_bet_input)
        self.add_item(self.max_bet_input)
        self.add_item(self.limit_input)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            min_b = int(self.min_bet_input.value)
            max_b = int(self.max_bet_input.value)
            limit = int(self.limit_input.value)
        except ValueError:
            await interaction.response.send_message("❌ Все значения должны быть числами!", ephemeral=True)
            return

        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            await db.execute(
                "UPDATE settings SET bj_min_bet = ?, bj_max_bet = ?, bj_daily_limit = ? WHERE id = 1",
                (min_b, max_b, limit)
            )
            await db.commit()
        await interaction.response.send_message(f"✅ Настройки Соло Блэкджека сохранены!\nМин: {min_b:,}, Макс: {max_b:,}, Лимит: {limit} игр.", ephemeral=True)


class TicTacToeSettingsModal(discord.ui.Modal, title="Настройки Соло Крестиков"):
    def __init__(self, min_bet, max_bet, daily_limit):
        super().__init__()
        self.min_bet_input = discord.ui.TextInput(label="Мин. ставка", default=str(min_bet), max_length=10)
        self.max_bet_input = discord.ui.TextInput(label="Макс. ставка", default=str(max_bet), max_length=10)
        self.limit_input = discord.ui.TextInput(label="Лимит попыток в день", default=str(daily_limit), max_length=3)
        self.add_item(self.min_bet_input)
        self.add_item(self.max_bet_input)
        self.add_item(self.limit_input)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            min_b = int(self.min_bet_input.value)
            max_b = int(self.max_bet_input.value)
            limit = int(self.limit_input.value)
        except ValueError:
            await interaction.response.send_message("❌ Все значения должны быть числами!", ephemeral=True)
            return

        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            await db.execute(
                "UPDATE settings SET ttt_min_bet = ?, ttt_max_bet = ?, ttt_daily_limit = ? WHERE id = 1",
                (min_b, max_b, limit)
            )
            await db.commit()
        await interaction.response.send_message(f"✅ Настройки Соло Крестиков сохранены!\nМин: {min_b:,}, Макс: {max_b:,}, Лимит попыток: {limit}.", ephemeral=True)


class BjPvPSettingsModal(discord.ui.Modal, title="Настройки PvP Блэкджека"):
    def __init__(self, min_bet, max_bet, daily_limit):
        super().__init__()
        self.min_bet_input = discord.ui.TextInput(label="Мин. ставка PvP", default=str(min_bet), max_length=10)
        self.max_bet_input = discord.ui.TextInput(label="Макс. ставка PvP", default=str(max_bet), max_length=10)
        self.limit_input = discord.ui.TextInput(label="Лимит игр в день", default=str(daily_limit), max_length=3)
        self.add_item(self.min_bet_input)
        self.add_item(self.max_bet_input)
        self.add_item(self.limit_input)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            min_b = int(self.min_bet_input.value)
            max_b = int(self.max_bet_input.value)
            limit = int(self.limit_input.value)
        except ValueError:
            await interaction.response.send_message("❌ Значения должны быть числами!", ephemeral=True)
            return

        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            await db.execute(
                "UPDATE settings SET bj_pvp_min_bet = ?, bj_pvp_max_bet = ?, bj_pvp_daily_limit = ? WHERE id = 1",
                (min_b, max_b, limit)
            )
            await db.commit()
        await interaction.response.send_message(f"✅ Настройки PvP Блэкджека сохранены!\nМин: {min_b:,}, Макс: {max_b:,}, Лимит: {limit} игр.", ephemeral=True)


class TttPvPSettingsModal(discord.ui.Modal, title="Настройки PvP Крестиков"):
    def __init__(self, min_bet, max_bet, daily_limit):
        super().__init__()
        self.min_bet_input = discord.ui.TextInput(label="Мин. ставка PvP", default=str(min_bet), max_length=10)
        self.max_bet_input = discord.ui.TextInput(label="Макс. ставка PvP", default=str(max_bet), max_length=10)
        self.limit_input = discord.ui.TextInput(label="Лимит игр в день", default=str(daily_limit), max_length=3)
        self.add_item(self.min_bet_input)
        self.add_item(self.max_bet_input)
        self.add_item(self.limit_input)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            min_b = int(self.min_bet_input.value)
            max_b = int(self.max_bet_input.value)
            limit = int(self.limit_input.value)
        except ValueError:
            await interaction.response.send_message("❌ Значения должны быть числами!", ephemeral=True)
            return

        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            await db.execute(
                "UPDATE settings SET ttt_pvp_min_bet = ?, ttt_pvp_max_bet = ?, ttt_pvp_daily_limit = ? WHERE id = 1",
                (min_b, max_b, limit)
            )
            await db.commit()
        await interaction.response.send_message(f"✅ Настройки PvP Крестиков сохранены!\nМин: {min_b:,}, Макс: {max_b:,}, Лимит: {limit}.", ephemeral=True)


class RouletteSettingsModal(discord.ui.Modal, title="Настройки Рулетки"):
    def __init__(self, min_bet, max_bet, daily_limit):
        super().__init__()
        self.min_bet_input = discord.ui.TextInput(label="Мин. ставка", default=str(min_bet), max_length=10)
        self.max_bet_input = discord.ui.TextInput(label="Макс. ставка", default=str(max_bet), max_length=10)
        self.limit_input = discord.ui.TextInput(label="Лимит игр в день", default=str(daily_limit), max_length=3)
        self.add_item(self.min_bet_input)
        self.add_item(self.max_bet_input)
        self.add_item(self.limit_input)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            min_b = int(self.min_bet_input.value)
            max_b = int(self.max_bet_input.value)
            limit = int(self.limit_input.value)
        except ValueError:
            await interaction.response.send_message("❌ Значения должны быть числами!", ephemeral=True)
            return

        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            await db.execute(
                "UPDATE settings SET roulette_min_bet = ?, roulette_max_bet = ?, roulette_daily_limit = ? WHERE id = 1",
                (min_b, max_b, limit)
            )
            await db.commit()
        await interaction.response.send_message(f"✅ Настройки Рулетки сохранены!\nМин: {min_b:,}, Макс: {max_b:,}, Лимит: {limit} игр.", ephemeral=True)


class CoinflipSettingsModal(discord.ui.Modal, title="Настройки Монетки"):
    def __init__(self, min_bet, max_bet, daily_limit):
        super().__init__()
        self.min_bet_input = discord.ui.TextInput(label="Мин. ставка", default=str(min_bet), max_length=10)
        self.max_bet_input = discord.ui.TextInput(label="Макс. ставка", default=str(max_bet), max_length=10)
        self.limit_input = discord.ui.TextInput(label="Лимит игр в день", default=str(daily_limit), max_length=3)
        self.add_item(self.min_bet_input)
        self.add_item(self.max_bet_input)
        self.add_item(self.limit_input)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            min_b = int(self.min_bet_input.value)
            max_b = int(self.max_bet_input.value)
            limit = int(self.limit_input.value)
        except ValueError:
            await interaction.response.send_message("❌ Значения должны быть числами!", ephemeral=True)
            return

        if min_b <= 0 or max_b <= 0 or limit <= 0:
            await interaction.response.send_message("❌ Значения должны быть больше нуля!", ephemeral=True)
            return

        if min_b > max_b:
            await interaction.response.send_message("❌ Минимальная ставка не может быть больше максимальной!", ephemeral=True)
            return

        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            await db.execute(
                "UPDATE settings SET coinflip_min_bet = ?, coinflip_max_bet = ?, coinflip_daily_limit = ? WHERE id = 1",
                (min_b, max_b, limit)
            )
            await db.commit()
        await interaction.response.send_message(
            f"✅ Настройки Монетки сохранены!\nМин: {min_b:,}, Макс: {max_b:,}, Лимит: {limit} игр.",
            ephemeral=True
        )


class GameConfigView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=180)

    @discord.ui.button(label="Соло БЖ", style=discord.ButtonStyle.primary, emoji="🃏", row=0)
    async def edit_blackjack(self, interaction: discord.Interaction, button: discord.ui.Button):
        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            async with db.execute("SELECT bj_min_bet, bj_max_bet, bj_daily_limit FROM settings WHERE id = 1") as cursor:
                row = await cursor.fetchone()
                await interaction.response.send_modal(BlackjackSettingsModal(row[0], row[1], row[2]))

    @discord.ui.button(label="Соло ТТТ", style=discord.ButtonStyle.success, emoji="❌", row=0)
    async def edit_tictactoe(self, interaction: discord.Interaction, button: discord.ui.Button):
        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            async with db.execute("SELECT ttt_min_bet, ttt_max_bet, ttt_daily_limit FROM settings WHERE id = 1") as cursor:
                row = await cursor.fetchone()
                await interaction.response.send_modal(TicTacToeSettingsModal(row[0], row[1], row[2]))

    @discord.ui.button(label="PvP БЖ", style=discord.ButtonStyle.primary, emoji="⚔️", row=1)
    async def edit_bj_pvp(self, interaction: discord.Interaction, button: discord.ui.Button):
        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            async with db.execute("SELECT bj_pvp_min_bet, bj_pvp_max_bet, bj_pvp_daily_limit FROM settings WHERE id = 1") as cursor:
                row = await cursor.fetchone()
                await interaction.response.send_modal(BjPvPSettingsModal(row[0], row[1], row[2]))

    @discord.ui.button(label="PvP ТТТ", style=discord.ButtonStyle.success, emoji="⚔️", row=1)
    async def edit_ttt_pvp(self, interaction: discord.Interaction, button: discord.ui.Button):
        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            async with db.execute("SELECT ttt_pvp_min_bet, ttt_pvp_max_bet, ttt_pvp_daily_limit FROM settings WHERE id = 1") as cursor:
                row = await cursor.fetchone()
                await interaction.response.send_modal(TttPvPSettingsModal(row[0], row[1], row[2]))

    @discord.ui.button(label="Рулетка", style=discord.ButtonStyle.danger, emoji="🎡", row=1)
    async def edit_roulette(self, interaction: discord.Interaction, button: discord.ui.Button):
        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            async with db.execute("SELECT roulette_min_bet, roulette_max_bet, roulette_daily_limit FROM settings WHERE id = 1") as cursor:
                row = await cursor.fetchone()
                await interaction.response.send_modal(RouletteSettingsModal(row[0], row[1], row[2]))

    @discord.ui.button(label="Монетка", style=discord.ButtonStyle.secondary, emoji="🪙", row=2)
    async def edit_coinflip(self, interaction: discord.Interaction, button: discord.ui.Button):
        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            async with db.execute("SELECT coinflip_min_bet, coinflip_max_bet, coinflip_daily_limit FROM settings WHERE id = 1") as cursor:
                row = await cursor.fetchone()
                if not row:
                    await interaction.response.send_message("❌ Строка настроек в БД не найдена.", ephemeral=True)
                    return
                await interaction.response.send_modal(CoinflipSettingsModal(row[0], row[1], row[2]))


class GameAdmin(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="gameconf", description="Настройки мини-игр (Админ)")
    @app_commands.default_permissions(administrator=True)
    async def gameconf(self, interaction: discord.Interaction):
        embed = discord.Embed(
            title="🎮 Настройки мини-игр",
            description="Здесь ты можешь настроить лимиты ставок и дневные ограничения для казино и игр.",
            color=discord.Color.dark_purple()
        )
        await interaction.response.send_message(embed=embed, view=GameConfigView(), ephemeral=True)


async def setup(bot):
    await bot.add_cog(GameAdmin(bot))
