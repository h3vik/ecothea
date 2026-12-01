import discord
from discord.ext import commands
from discord import app_commands
import aiosqlite
from datetime import datetime
from core.config import DB_PATH

class BankModal(discord.ui.Modal):
    def __init__(self, action, current_balance, bank_balance, symbol, user_id):
        super().__init__(title="Операция с банком")
        self.action = action
        self.user_id = user_id
        self.symbol = symbol
        
        # В плейсхолдерах Discord не работает кастомный эмодзи, поэтому используем стандартный
        display_symbol = "🪙" if ":" in symbol else symbol
        
        if action == "deposit":
            self.amount_input = discord.ui.TextInput(label="Сколько положить в банк?", placeholder=f"Доступно: {current_balance:,} {display_symbol}", max_length=10)
            self.max_amount = current_balance
        else:
            self.amount_input = discord.ui.TextInput(label="Сколько снять из банка?", placeholder=f"В банке: {bank_balance:,} {display_symbol}", max_length=10)
            self.max_amount = bank_balance
            
        self.add_item(self.amount_input)

    async def on_submit(self, interaction: discord.Interaction):
        if self.amount_input.value.lower() in ("all", "все", "всё"):
            amount = self.max_amount
        else:
            try:
                amount = int(self.amount_input.value)
                if amount <= 0:
                    raise ValueError
            except ValueError:
                await interaction.response.send_message("❌ Сумма должна быть положительным числом или словом 'all'!", ephemeral=True)
                return

        if amount > self.max_amount:
            await interaction.response.send_message("❌ У вас недостаточно средств для этой операции!", ephemeral=True)
            return

        is_quest_done = False

        async with aiosqlite.connect(DB_PATH) as db:
            if self.action == "deposit":
                await db.execute("UPDATE users SET balance = balance - ?, bank_balance = bank_balance + ? WHERE user_id = ?", (amount, amount, self.user_id))
                msg = f"✅ Вы положили **{amount:,}** {self.symbol} в банк."
                
                # ОБНОВЛЯЕМ КВЕСТ "БОГАЧ"
                today = datetime.now().strftime("%Y-%m-%d")
                async with db.execute("SELECT id, progress, target, is_completed FROM user_quests WHERE user_id = ? AND quest_type = 'bank' AND last_reset = ?", (self.user_id, today)) as cursor:
                    quest = await cursor.fetchone()
                
                if quest and not quest[3]:
                    new_progress = quest[1] + amount
                    if new_progress >= quest[2]:
                        new_progress = quest[2]
                        await db.execute("UPDATE user_quests SET progress = ?, is_completed = 1 WHERE id = ?", (new_progress, quest[0]))
                        
                        # Проверяем, хочет ли игрок уведомление
                        async with db.execute("SELECT notify_quests FROM users WHERE user_id = ?", (self.user_id,)) as u_cursor:
                            u_row = await u_cursor.fetchone()
                            if u_row and u_row[0] == 1:
                                is_quest_done = True
                    else:
                        await db.execute("UPDATE user_quests SET progress = ? WHERE id = ?", (new_progress, quest[0]))
                
            else:
                await db.execute("UPDATE users SET balance = balance + ?, bank_balance = bank_balance - ? WHERE user_id = ?", (amount, amount, self.user_id))
                msg = f"✅ Вы сняли **{amount:,}** {self.symbol} из банка."
            await db.commit()

        await interaction.response.send_message(msg, ephemeral=True)
        
        if is_quest_done:
            quest_embed = discord.Embed(
                title="🎉 Квест выполнен!",
                description="Вы выполнили квест **«Богач»**!\nЗайдите в `/quests`, чтобы забрать награду.",
                color=discord.Color.gold()
            )
            await interaction.followup.send(embed=quest_embed, ephemeral=True)

class BankView(discord.ui.View):
    def __init__(self, user_id, balance, bank_balance, symbol):
        super().__init__(timeout=120)
        self.user_id = user_id
        self.balance = balance
        self.bank_balance = bank_balance
        self.symbol = symbol

    @discord.ui.button(label="Положить в банк", style=discord.ButtonStyle.success, emoji="📥", row=0)
    async def deposit(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(BankModal("deposit", self.balance, self.bank_balance, self.symbol, self.user_id))

    @discord.ui.button(label="Снять из банка", style=discord.ButtonStyle.danger, emoji="📤", row=0)
    async def withdraw(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(BankModal("withdraw", self.balance, self.bank_balance, self.symbol, self.user_id))

class Bank(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="bank", description="Управление банковским счетом (защита от ограблений)")
    async def bank(self, interaction: discord.Interaction):
        async with aiosqlite.connect(DB_PATH) as db:
            async with db.execute("SELECT currency_symbol FROM settings WHERE id = 1") as cursor:
                row = await cursor.fetchone()
                symbol = row[0] if row else "🪙"
            
            async with db.execute("SELECT balance, bank_balance FROM users WHERE user_id = ?", (interaction.user.id,)) as cursor:
                row = await cursor.fetchone()
                if not row:
                    await db.execute("INSERT INTO users (user_id, balance) VALUES (?, 0)", (interaction.user.id,))
                    await db.commit()
                    balance, bank_balance = 0, 0
                else:
                    balance, bank_balance = row

        embed = discord.Embed(
            title="🏦 Банк Алатеи",
            description="Здесь ваши деньги в безопасности. Деньги в банке **нельзя ограбить**.",
            color=discord.Color.blue()
        )
        embed.add_field(name="💵 Наличные (Карман)", value=f"**{balance:,}** {symbol}", inline=True)
        embed.add_field(name="🏦 В банке", value=f"**{bank_balance:,}** {symbol}", inline=True)
        embed.set_footer(text="Нажмите на кнопку ниже, чтобы перевести деньги. Можно ввести 'all'.")

        view = BankView(interaction.user.id, balance, bank_balance, symbol)
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)

async def setup(bot):
    await bot.add_cog(Bank(bot))