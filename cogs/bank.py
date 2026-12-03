import discord
from discord.ext import commands
from discord import app_commands
import aiosqlite
from datetime import datetime
from core.config import DB_PATH


async def _ensure_bank_owner(interaction: discord.Interaction, owner_id: int | None) -> bool:
    if owner_id is not None and interaction.user.id != owner_id:
        try:
            await interaction.response.send_message(
                "❌ Это меню банка открыл другой игрок! Вызовите `/bank`, чтобы открыть своё.",
                ephemeral=True
            )
        except discord.NotFound:
            pass
        return False
    return True


class BankModal(discord.ui.Modal):
    def __init__(self, action, current_balance, bank_balance, symbol, user_id):
        super().__init__(title="Операция с банком")
        self.action = action
        self.user_id = user_id
        self.symbol = symbol

        display_symbol = "🪙" if ":" in symbol else symbol
        available_withdraw = max(0, bank_balance or 0)

        if action == "deposit":
            self.amount_input = discord.ui.TextInput(
                label="Сколько положить в банк?",
                placeholder=f"Доступно: {current_balance:,} {display_symbol}",
                max_length=10
            )
            self.max_amount = max(0, current_balance or 0)
        else:
            self.amount_input = discord.ui.TextInput(
                label="Сколько снять из банка?",
                placeholder=f"Доступно к снятию: {available_withdraw:,} {display_symbol}",
                max_length=10
            )
            self.max_amount = available_withdraw

        self.add_item(self.amount_input)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            await interaction.response.defer(ephemeral=True)
        except discord.NotFound:
            return

        if self.amount_input.value.lower() in ("all", "все", "всё"):
            amount = self.max_amount
        else:
            try:
                amount = int(self.amount_input.value)
                if amount <= 0:
                    raise ValueError
            except ValueError:
                try:
                    await interaction.followup.send(
                        "❌ Сумма должна быть положительным числом или словом 'all'!",
                        ephemeral=True
                    )
                except discord.NotFound:
                    pass
                return

        if amount <= 0 or amount > self.max_amount:
            try:
                await interaction.followup.send(
                    "❌ У вас недостаточно средств для этой операции!",
                    ephemeral=True
                )
            except discord.NotFound:
                pass
            return

        is_quest_done = False

        async with aiosqlite.connect(DB_PATH, timeout=15.0) as db:
            await db.execute("BEGIN IMMEDIATE")
            try:
                if self.action == "deposit":
                    cursor = await db.execute(
                        "UPDATE users SET balance = balance - ?, bank_balance = COALESCE(bank_balance, 0) + ? WHERE user_id = ? AND balance >= ?",
                        (amount, amount, self.user_id, amount)
                    )
                    if cursor.rowcount == 0:
                        await db.rollback()
                        try:
                            await interaction.followup.send(
                                "❌ Недостаточно наличных средств для пополнения банка!",
                                ephemeral=True
                            )
                        except discord.NotFound:
                            pass
                        return

                    async with db.execute(
                        "SELECT COALESCE(bank_balance, 0) FROM users WHERE user_id = ?",
                        (self.user_id,)
                    ) as b_cur:
                        b_row = await b_cur.fetchone()
                        new_bank = b_row[0] if b_row else 0

                    if new_bank < 0:
                        msg = f"✅ Вы внесли **{amount:,}** {self.symbol} в счёт погашения долга в банке. Текущий баланс банка: **{new_bank:,}** {self.symbol}."
                    else:
                        msg = f"✅ Вы положили **{amount:,}** {self.symbol} в банк."

                    today = datetime.now().strftime("%Y-%m-%d")
                    async with db.execute(
                        "SELECT id, progress, target, is_completed FROM user_quests WHERE user_id = ? AND quest_type = 'bank' AND last_reset = ?",
                        (self.user_id, today)
                    ) as q_cursor:
                        quest = await q_cursor.fetchone()

                    if quest and not quest[3]:
                        new_progress = quest[1] + amount
                        if new_progress >= quest[2]:
                            new_progress = quest[2]
                            await db.execute(
                                "UPDATE user_quests SET progress = ?, is_completed = 1 WHERE id = ?",
                                (new_progress, quest[0])
                            )

                            async with db.execute("SELECT notify_quests FROM users WHERE user_id = ?", (self.user_id,)) as u_cursor:
                                u_row = await u_cursor.fetchone()
                                if u_row and u_row[0] == 1:
                                    is_quest_done = True
                        else:
                            await db.execute("UPDATE user_quests SET progress = ? WHERE id = ?", (new_progress, quest[0]))
                else:
                    cursor = await db.execute(
                        "UPDATE users SET balance = balance + ?, bank_balance = COALESCE(bank_balance, 0) - ? WHERE user_id = ? AND COALESCE(bank_balance, 0) >= ?",
                        (amount, amount, self.user_id, amount)
                    )
                    if cursor.rowcount == 0:
                        await db.rollback()
                        try:
                            await interaction.followup.send(
                                "❌ Недостаточно средств на банковском счёте для снятия!",
                                ephemeral=True
                            )
                        except discord.NotFound:
                            pass
                        return

                    msg = f"✅ Вы сняли **{amount:,}** {self.symbol} из банка."

                await db.commit()
            except Exception:
                await db.rollback()
                raise

        try:
            await interaction.followup.send(msg, ephemeral=True)
        except discord.NotFound:
            pass

        if is_quest_done:
            quest_embed = discord.Embed(
                title="🎉 Квест выполнен!",
                description="Вы выполнили квест **«Богач»**!\nЗайдите в `/quests`, чтобы забрать награду.",
                color=discord.Color.gold()
            )
            try:
                await interaction.followup.send(embed=quest_embed, ephemeral=True)
            except discord.NotFound:
                pass


class BankView(discord.ui.View):
    def __init__(self, user_id, balance, bank_balance, symbol, owner_id=None):
        super().__init__(timeout=120)
        self.user_id = user_id
        self.balance = balance
        self.bank_balance = bank_balance
        self.symbol = symbol
        self.owner_id = owner_id if owner_id is not None else user_id

    @discord.ui.button(label="Положить в банк", style=discord.ButtonStyle.success, emoji="📥", row=0)
    async def deposit(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not await _ensure_bank_owner(interaction, self.owner_id):
            return
        try:
            await interaction.response.send_modal(
                BankModal("deposit", self.balance, self.bank_balance, self.symbol, self.user_id)
            )
        except discord.NotFound:
            pass

    @discord.ui.button(label="Снять из банка", style=discord.ButtonStyle.danger, emoji="📤", row=0, disabled=(False))
    async def withdraw(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not await _ensure_bank_owner(interaction, self.owner_id):
            return
        try:
            await interaction.response.send_modal(
                BankModal("withdraw", self.balance, self.bank_balance, self.symbol, self.user_id)
            )
        except discord.NotFound:
            pass


class Bank(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="bank", description="Управление банковским счетом (защита от ограблений)")
    async def bank(self, interaction: discord.Interaction):
        try:
            await interaction.response.defer(ephemeral=True)
        except discord.NotFound:
            return

        async with aiosqlite.connect(DB_PATH, timeout=15.0) as db:
            async with db.execute("SELECT currency_symbol FROM settings WHERE id = 1") as cursor:
                row = await cursor.fetchone()
                symbol = row[0] if row else "🪙"

            async with db.execute("SELECT balance, bank_balance FROM users WHERE user_id = ?", (interaction.user.id,)) as cursor:
                row = await cursor.fetchone()
                if not row:
                    await db.execute(
                        "INSERT INTO users (user_id, balance, bank_balance) VALUES (?, 0, 0)",
                        (interaction.user.id,)
                    )
                    await db.commit()
                    balance, bank_balance = 0, 0
                else:
                    balance = row[0] or 0
                    bank_balance = row[1] or 0

        embed = discord.Embed(
            title="🏦 Банк Алатеи",
            description="Здесь ваши деньги в безопасности. Деньги в банке **нельзя ограбить**.",
            color=discord.Color.blue()
        )
        embed.add_field(name="💵 Наличные (Карман)", value=f"**{balance:,}** {symbol}", inline=True)
        embed.add_field(name="🏦 В банке", value=f"**{bank_balance:,}** {symbol}", inline=True)
        if bank_balance < 0:
            embed.add_field(name="📉 Долг в банке", value=f"**{abs(bank_balance):,}** {symbol} *(погашается при пополнении банка и с `/work`)*", inline=False)
        embed.set_footer(text="Нажмите на кнопку ниже, чтобы перевести деньги. Можно ввести 'all'.")

        view = BankView(interaction.user.id, balance, bank_balance, symbol, owner_id=interaction.user.id)
        if bank_balance <= 0:
            for item in view.children:
                if isinstance(item, discord.ui.Button) and item.custom_id != "deposit" and item.label == "Снять из банка":
                    item.disabled = True
        try:
            await interaction.followup.send(embed=embed, view=view, ephemeral=True)
        except discord.NotFound:
            pass


async def setup(bot):
    await bot.add_cog(Bank(bot))
