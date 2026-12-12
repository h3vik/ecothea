import discord
from discord.ext import commands
from discord import app_commands
import aiosqlite
from datetime import datetime
from core.config import DB_PATH, DB_TIMEOUT


async def _is_user_invisible(interaction: discord.Interaction, user_id: int) -> bool:
    has_role = False
    if isinstance(interaction.user, discord.Member) and interaction.user.id == user_id:
        has_role = any("Невидимый" in r.name for r in interaction.user.roles)
    elif interaction.guild:
        member = interaction.guild.get_member(user_id)
        if member:
            has_role = any("Невидимый" in r.name for r in member.roles)

    async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
        async with db.execute("SELECT COALESCE(is_invisible, 0) FROM users WHERE user_id = ?", (user_id,)) as cursor:
            row = await cursor.fetchone()
            db_inv = (row[0] == 1) if row else False

    return bool(has_role or db_inv)


def _build_bank_embed(balance: int, bank_balance: int, symbol: str) -> discord.Embed:
    embed = discord.Embed(
        title="🏦 Банк Алатеи",
        description="Здесь ваши деньги в безопасности. Деньги в банке **нельзя ограбить**.",
        color=discord.Color.blue()
    )
    embed.add_field(name="💵 Наличные (Карман)", value=f"**{balance:,}** {symbol}", inline=True)
    embed.add_field(name="🏦 В банке", value=f"**{bank_balance:,}** {symbol}", inline=True)
    if bank_balance < 0:
        embed.add_field(
            name="📉 Долг в банке",
            value=f"**{abs(bank_balance):,}** {symbol} *(погашается при пополнении банка и с `/work`)*",
            inline=False
        )
    embed.set_footer(text="Нажмите на кнопку ниже, чтобы перевести деньги. Можно ввести 'all'.")
    return embed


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
    def __init__(self, action, current_balance, bank_balance, symbol, user_id, parent_view=None):
        super().__init__(title="Операция с банком")
        self.action = action
        self.user_id = user_id
        self.symbol = symbol
        self.parent_view = parent_view

        display_symbol = "🪙" if ":" in symbol else symbol
        available_withdraw = max(0, bank_balance or 0)

        if action == "deposit":
            self.amount_input = discord.ui.TextInput(
                label="Сколько положить в банк?",
                placeholder=f"Доступно: {max(0, current_balance or 0):,} {display_symbol}",
                max_length=10
            )
        else:
            self.amount_input = discord.ui.TextInput(
                label="Сколько снять из банка?",
                placeholder=f"Доступно к снятию: {available_withdraw:,} {display_symbol}",
                max_length=10
            )

        self.add_item(self.amount_input)

    async def on_error(self, interaction: discord.Interaction, error: Exception):
        try:
            if not interaction.response.is_done():
                await interaction.response.send_message("❌ Произошла ошибка при выполнении операции.", ephemeral=True)
            else:
                await interaction.followup.send("❌ Произошла ошибка при выполнении операции.", ephemeral=True)
        except Exception:
            pass

    async def on_submit(self, interaction: discord.Interaction):
        try:
            await interaction.response.defer(ephemeral=True)
        except discord.NotFound:
            return

        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            async with db.execute("SELECT currency_symbol FROM settings WHERE id = 1") as s_cur:
                s_row = await s_cur.fetchone()
                symbol = s_row[0] if s_row else self.symbol

            async with db.execute(
                "SELECT COALESCE(balance, 0), COALESCE(bank_balance, 0) FROM users WHERE user_id = ?",
                (self.user_id,)
            ) as u_cur:
                u_row = await u_cur.fetchone()
                fresh_balance = (u_row[0] or 0) if u_row else 0
                fresh_bank = (u_row[1] or 0) if u_row else 0

        max_available = max(0, fresh_balance) if self.action == "deposit" else max(0, fresh_bank)
        raw_val = self.amount_input.value.strip().lower()

        if raw_val in ("all", "все", "всё"):
            amount = max_available
        else:
            try:
                amount = int(raw_val)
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

        if amount <= 0 or amount > max_available:
            try:
                await interaction.followup.send(
                    "❌ У вас недостаточно средств для этой операции!",
                    ephemeral=True
                )
            except discord.NotFound:
                pass
            return

        is_quest_done = False

        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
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
                        "SELECT COALESCE(balance, 0), COALESCE(bank_balance, 0) FROM users WHERE user_id = ?",
                        (self.user_id,)
                    ) as b_cur:
                        b_row = await b_cur.fetchone()
                        new_balance = (b_row[0] or 0) if b_row else 0
                        new_bank = (b_row[1] or 0) if b_row else 0

                    if new_bank < 0:
                        msg = f"✅ Вы внесли **{amount:,}** {symbol} в счёт погашения долга в банке. Текущий баланс банка: **{new_bank:,}** {symbol}."
                    else:
                        msg = f"✅ Вы положили **{amount:,}** {symbol} в банк."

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

                    async with db.execute(
                        "SELECT COALESCE(balance, 0), COALESCE(bank_balance, 0) FROM users WHERE user_id = ?",
                        (self.user_id,)
                    ) as b_cur:
                        b_row = await b_cur.fetchone()
                        new_balance = (b_row[0] or 0) if b_row else 0
                        new_bank = (b_row[1] or 0) if b_row else 0

                    msg = f"✅ Вы сняли **{amount:,}** {symbol} из банка."

                await db.commit()
            except Exception:
                await db.rollback()
                raise

        if self.parent_view is not None:
            self.parent_view.symbol = symbol
            self.parent_view.sync_withdraw_button(new_bank)
            if self.parent_view.message is not None:
                try:
                    await self.parent_view.message.edit(
                        embed=_build_bank_embed(new_balance, new_bank, symbol)
                    )
                except Exception:
                    pass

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
        super().__init__(timeout=300)
        self.user_id = user_id
        self.symbol = symbol
        self.owner_id = owner_id if owner_id is not None else user_id
        self.message = None
        self.sync_withdraw_button(bank_balance)

    def sync_withdraw_button(self, bank_balance: int):
        for item in self.children:
            if isinstance(item, discord.ui.Button) and item.label == "Снять из банка":
                item.disabled = (bank_balance or 0) <= 0

    async def on_error(self, interaction: discord.Interaction, error: Exception, item: discord.ui.Item):
        try:
            if not interaction.response.is_done():
                await interaction.response.send_message("❌ Ошибка при обработке кнопки.", ephemeral=True)
            else:
                await interaction.followup.send("❌ Ошибка при обработке кнопки.", ephemeral=True)
        except Exception:
            pass

    async def _fetch_fresh_state(self):
        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            async with db.execute("SELECT currency_symbol FROM settings WHERE id = 1") as s_cur:
                s_row = await s_cur.fetchone()
                symbol = s_row[0] if s_row else self.symbol

            async with db.execute(
                "SELECT COALESCE(balance, 0), COALESCE(bank_balance, 0) FROM users WHERE user_id = ?",
                (self.user_id,)
            ) as u_cur:
                u_row = await u_cur.fetchone()
                bal = (u_row[0] or 0) if u_row else 0
                bank_bal = (u_row[1] or 0) if u_row else 0

        self.symbol = symbol
        self.sync_withdraw_button(bank_bal)
        return bal, bank_bal, symbol

    @discord.ui.button(label="Положить в банк", style=discord.ButtonStyle.success, emoji="📥", row=0)
    async def deposit(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not await _ensure_bank_owner(interaction, self.owner_id):
            return
        bal, bank_bal, symbol = await self._fetch_fresh_state()
        try:
            await interaction.response.send_modal(
                BankModal("deposit", bal, bank_bal, symbol, self.user_id, parent_view=self)
            )
        except discord.NotFound:
            pass

    @discord.ui.button(label="Снять из банка", style=discord.ButtonStyle.danger, emoji="📤", row=0)
    async def withdraw(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not await _ensure_bank_owner(interaction, self.owner_id):
            return
        bal, bank_bal, symbol = await self._fetch_fresh_state()
        try:
            await interaction.response.send_modal(
                BankModal("withdraw", bal, bank_bal, symbol, self.user_id, parent_view=self)
            )
        except discord.NotFound:
            pass


class Bank(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="bank", description="Управление банковским счетом (защита от ограблений)")
    async def bank(self, interaction: discord.Interaction):
        ephemeral = await _is_user_invisible(interaction, interaction.user.id)
        try:
            await interaction.response.defer(ephemeral=ephemeral)
        except discord.NotFound:
            return

        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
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

        embed = _build_bank_embed(balance, bank_balance, symbol)
        view = BankView(interaction.user.id, balance, bank_balance, symbol, owner_id=interaction.user.id)

        try:
            sent_msg = await interaction.followup.send(embed=embed, view=view, ephemeral=ephemeral)
            if not ephemeral:
                view.message = sent_msg
        except discord.NotFound:
            pass


async def setup(bot):
    await bot.add_cog(Bank(bot))
