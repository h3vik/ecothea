import time
import discord
from discord.ext import commands
from discord import app_commands
import aiosqlite
from core.config import DB_PATH, DB_TIMEOUT


def _format_remaining(seconds: float) -> str:
    rem = max(0, int(seconds))
    hours = rem // 3600
    minutes = (rem % 3600) // 60
    secs = rem % 60
    if hours > 0:
        return f"{hours}ч {minutes}м"
    if minutes > 0:
        return f"{minutes}м {secs}с"
    return f"{secs}с"


class BoostSettingsModal(discord.ui.Modal, title="Настройки благословения"):
    def __init__(self, c_min_mult, c_max_mult, c_dur, c_min_sum, c_max_sum):
        super().__init__()
        self.min_mult_input = discord.ui.TextInput(label="Мин. множитель (150 = x1.5)", default=str(c_min_mult), max_length=5)
        self.max_mult_input = discord.ui.TextInput(label="Макс. множитель (200 = x2.0)", default=str(c_max_mult), max_length=5)
        self.dur_input = discord.ui.TextInput(label="Длительность (в часах)", default=str(c_dur), max_length=3)
        self.min_sum_input = discord.ui.TextInput(label="Мин. сумма для баффа", default=str(c_min_sum), max_length=10)
        self.max_sum_input = discord.ui.TextInput(label="Макс. сумма для баффа", default=str(c_max_sum), max_length=10)

        self.add_item(self.min_mult_input)
        self.add_item(self.max_mult_input)
        self.add_item(self.dur_input)
        self.add_item(self.min_sum_input)
        self.add_item(self.max_sum_input)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            min_m = int(self.min_mult_input.value)
            max_m = int(self.max_mult_input.value)
            dur = int(self.dur_input.value)
            min_s = int(self.min_sum_input.value)
            max_s = int(self.max_sum_input.value)
        except ValueError:
            await interaction.response.send_message("❌ Значения должны быть числами!", ephemeral=True)
            return

        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            await db.execute(
                """UPDATE settings SET boost_mult_min = ?, boost_multiplier = ?, boost_duration = ?, 
                   donate_min_amount = ?, donate_max_amount = ? WHERE id = 1""",
                (min_m, max_m, dur, min_s, max_s)
            )
            await db.commit()

        await interaction.response.send_message(
            f"✅ Настройки сохранены!\n"
            f"Множитель: от **x{min_m/100}** (при {min_s:,}) до **x{max_m/100}** (при {max_s:,}).\n"
            f"Длительность: **{dur}ч.**",
            ephemeral=True
        )


class ChatSettingsModal(discord.ui.Modal, title="Настройки награды за чат"):
    def __init__(self, current_min, current_max, current_cd):
        super().__init__()
        self.min_input = discord.ui.TextInput(label="Мин. награда", default=str(current_min), max_length=10)
        self.max_input = discord.ui.TextInput(label="Макс. награда", default=str(current_max), max_length=10)
        self.cd_input = discord.ui.TextInput(label="Кулдаун (в секундах)", default=str(current_cd), max_length=5)
        self.add_item(self.min_input)
        self.add_item(self.max_input)
        self.add_item(self.cd_input)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            min_r = int(self.min_input.value)
            max_r = int(self.max_input.value)
            cd = int(self.cd_input.value)
        except ValueError:
            await interaction.response.send_message("❌ Все значения должны быть числами!", ephemeral=True)
            return

        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            await db.execute("UPDATE settings SET chat_min_reward = ?, chat_max_reward = ?, chat_cooldown = ? WHERE id = 1", (min_r, max_r, cd))
            await db.commit()

        await interaction.response.send_message("✅ Настройки активности сохранены!", ephemeral=True)


class WorkSettingsModal(discord.ui.Modal, title="Настройки команды /work"):
    def __init__(self, current_work, current_min, current_max, current_lucky, current_mult):
        super().__init__()
        self.work_input = discord.ui.TextInput(label="Базовая награда", default=str(current_work), max_length=10)
        self.min_input = discord.ui.TextInput(label="Мин. процент", default=str(current_min), max_length=3)
        self.max_input = discord.ui.TextInput(label="Макс. процент", default=str(current_max), max_length=3)
        self.lucky_input = discord.ui.TextInput(label="Шанс Золотой смены (%)", default=str(current_lucky), max_length=3)
        self.mult_input = discord.ui.TextInput(label="Множитель Золотой смены", default=str(current_mult), max_length=3)
        self.add_item(self.work_input)
        self.add_item(self.min_input)
        self.add_item(self.max_input)
        self.add_item(self.lucky_input)
        self.add_item(self.mult_input)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            work = int(self.work_input.value)
            min_p = int(self.min_input.value)
            max_p = int(self.max_input.value)
            lucky = int(self.lucky_input.value)
            mult = int(self.mult_input.value)
        except ValueError:
            await interaction.response.send_message("❌ Все значения должны быть целыми числами!", ephemeral=True)
            return

        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            await db.execute("""UPDATE settings SET work_reward = ?, work_min_percent = ?, work_max_percent = ?, work_lucky_chance = ?, work_lucky_multiplier = ? WHERE id = 1""", (work, min_p, max_p, lucky, mult))
            await db.commit()

        await interaction.response.send_message("✅ Настройки `/work` сохранены!", ephemeral=True)


class SettingsModal(discord.ui.Modal, title="Настройки валюты"):
    def __init__(self, current_name, current_symbol):
        super().__init__()
        self.name_input = discord.ui.TextInput(label="Название валюты", default=current_name, max_length=32)
        self.symbol_input = discord.ui.TextInput(label="Символ (эмодзи)", default=current_symbol, max_length=50)
        self.add_item(self.name_input)
        self.add_item(self.symbol_input)

    async def on_submit(self, interaction: discord.Interaction):
        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            await db.execute("UPDATE settings SET currency_name = ?, currency_symbol = ? WHERE id = 1", (self.name_input.value, self.symbol_input.value))
            await db.commit()
        await interaction.response.send_message("✅ Валюта изменена!", ephemeral=True)


class VoiceSettingsModal(discord.ui.Modal, title="Настройки наград за войс"):
    amount_input = discord.ui.TextInput(label="Монет за 1 раз", placeholder="300", max_length=10)
    interval_input = discord.ui.TextInput(label="Интервал (в минутах)", placeholder="10", max_length=3)

    def __init__(self, current_amount, current_interval):
        super().__init__()
        self.amount_input.default = str(current_amount)
        self.interval_input.default = str(current_interval // 60)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            amount = int(self.amount_input.value)
            interval_mins = int(self.interval_input.value)
            interval_secs = interval_mins * 60
        except ValueError:
            await interaction.response.send_message("❌ Все значения должны быть числами!", ephemeral=True)
            return

        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            async with db.execute("PRAGMA table_info(settings)") as cursor:
                columns = [col[1] for col in await cursor.fetchall()]
                if "voice_reward_amount" not in columns:
                    await db.execute("ALTER TABLE settings ADD COLUMN voice_reward_amount INTEGER DEFAULT 300")
                if "voice_reward_interval" not in columns:
                    await db.execute("ALTER TABLE settings ADD COLUMN voice_reward_interval INTEGER DEFAULT 600")
                await db.commit()

            await db.execute("UPDATE settings SET voice_reward_amount = ?, voice_reward_interval = ? WHERE id = 1", (amount, interval_secs))
            await db.commit()

        await interaction.response.send_message(f"✅ Настройки войса сохранены!\nВыдача: **{amount}** монет каждые **{interval_mins}** мин.", ephemeral=True)


class SettingsView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=180)

    @discord.ui.button(label="Валюта", style=discord.ButtonStyle.primary, emoji="🪙", row=0)
    async def edit_currency(self, interaction: discord.Interaction, button: discord.ui.Button):
        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            async with db.execute("SELECT currency_name, currency_symbol FROM settings WHERE id = 1") as cursor:
                row = await cursor.fetchone()
                await interaction.response.send_modal(SettingsModal(row[0], row[1]))

    @discord.ui.button(label="Команда /work", style=discord.ButtonStyle.success, emoji="💼", row=0)
    async def edit_work(self, interaction: discord.Interaction, button: discord.ui.Button):
        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            async with db.execute("SELECT work_reward, work_min_percent, work_max_percent, work_lucky_chance, work_lucky_multiplier FROM settings WHERE id = 1") as cursor:
                row = await cursor.fetchone()
                await interaction.response.send_modal(WorkSettingsModal(row[0], row[1], row[2], row[3], row[4]))

    @discord.ui.button(label="Активность в чате", style=discord.ButtonStyle.secondary, emoji="💬", row=1)
    async def edit_chat(self, interaction: discord.Interaction, button: discord.ui.Button):
        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            async with db.execute("SELECT chat_min_reward, chat_max_reward, chat_cooldown FROM settings WHERE id = 1") as cursor:
                row = await cursor.fetchone()
                await interaction.response.send_modal(ChatSettingsModal(row[0], row[1], row[2]))

    @discord.ui.button(label="Благословение", style=discord.ButtonStyle.danger, emoji="✨", row=1)
    async def edit_boost(self, interaction: discord.Interaction, button: discord.ui.Button):
        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            async with db.execute("SELECT boost_mult_min, boost_multiplier, boost_duration, donate_min_amount, donate_max_amount FROM settings WHERE id = 1") as cursor:
                row = await cursor.fetchone()
                await interaction.response.send_modal(BoostSettingsModal(row[0], row[1], row[2], row[3], row[4]))

    @discord.ui.button(label="Войс", style=discord.ButtonStyle.secondary, emoji="🎙️", row=2)
    async def edit_voice(self, interaction: discord.Interaction, button: discord.ui.Button):
        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            async with db.execute("PRAGMA table_info(settings)") as cursor:
                columns = [col[1] for col in await cursor.fetchall()]
                if "voice_reward_amount" not in columns:
                    await db.execute("ALTER TABLE settings ADD COLUMN voice_reward_amount INTEGER DEFAULT 300")
                if "voice_reward_interval" not in columns:
                    await db.execute("ALTER TABLE settings ADD COLUMN voice_reward_interval INTEGER DEFAULT 600")
                await db.commit()

            async with db.execute("SELECT voice_reward_amount, voice_reward_interval FROM settings WHERE id = 1") as cursor:
                row = await cursor.fetchone()
                amount = row[0] if row else 300
                interval = row[1] if row else 600

        await interaction.response.send_modal(VoiceSettingsModal(amount, interval))


class Admin(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="econf", description="Настройки экономики (только для админов)")
    @app_commands.default_permissions(administrator=True)
    async def econf(self, interaction: discord.Interaction):
        embed = discord.Embed(title="⚙️ Настройки экономики", description="Выберите категорию настроек:", color=discord.Color.blurple())
        await interaction.response.send_message(embed=embed, view=SettingsView(), ephemeral=True)

    @app_commands.command(name="addmoney", description="Выдать или забрать деньги в кошельке или банке (Админ)")
    @app_commands.describe(
        member="Пользователь",
        amount="Сумма (может быть отрицательной)",
        target="Куда начислить или откуда забрать"
    )
    @app_commands.choices(target=[
        app_commands.Choice(name="Кошелёк", value="wallet"),
        app_commands.Choice(name="Банк (/bank)", value="bank"),
    ])
    @app_commands.default_permissions(administrator=True)
    async def addmoney(
        self,
        interaction: discord.Interaction,
        member: discord.Member,
        amount: int,
        target: app_commands.Choice[str] | None = None
    ):
        selected_target = target.value if target else "wallet"
        column = "bank_balance" if selected_target == "bank" else "balance"
        place_name = "Банк" if selected_target == "bank" else "Кошелёк"

        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            async with db.execute(f"SELECT {column} FROM users WHERE user_id = ?", (member.id,)) as cursor:
                row = await cursor.fetchone()
            if row is None:
                await db.execute("INSERT INTO users (user_id, balance, bank_balance) VALUES (?, 0, 0)", (member.id,))
                current_balance = 0
            else:
                current_balance = row[0] or 0

            new_balance = current_balance + amount
            await db.execute(f"UPDATE users SET {column} = ? WHERE user_id = ?", (new_balance, member.id))
            await db.commit()

            async with db.execute("SELECT currency_symbol FROM settings WHERE id = 1") as cursor:
                sym_row = await cursor.fetchone()
                symbol = sym_row[0] if sym_row else "🪙"

        color = discord.Color.green() if amount >= 0 else discord.Color.red()
        embed = discord.Embed(
            title="💰 Изменение баланса",
            description=(
                f"Пользователю {member.mention} выдано/забрано **{abs(amount):,}** {symbol} ({place_name}).\n"
                f"Новый баланс ({place_name}): **{new_balance:,}** {symbol}"
            ),
            color=color
        )
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="removemult", description="Снять активный личный множитель наград с игрока (Админ)")
    @app_commands.describe(member="Игрок, с которого нужно снять множитель")
    @app_commands.default_permissions(administrator=True)
    async def removemult(self, interaction: discord.Interaction, member: discord.Member):
        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            async with db.execute("PRAGMA table_info(users)") as cursor:
                columns = [col[1] for col in await cursor.fetchall()]
            if "donate_boost_mult" not in columns:
                await db.execute("ALTER TABLE users ADD COLUMN donate_boost_mult INTEGER DEFAULT 0")
                await db.commit()

            async with db.execute(
                "SELECT donate_boost_until, donate_boost_mult FROM users WHERE user_id = ?",
                (member.id,)
            ) as cursor:
                row = await cursor.fetchone()

            if row is None:
                await db.execute(
                    "INSERT INTO users (user_id, balance, bank_balance, donate_boost_until, donate_boost_mult) VALUES (?, 0, 0, 0, 0)",
                    (member.id,)
                )
                await db.commit()
                await interaction.response.send_message(
                    f"ℹ️ У {member.mention} не было записи в базе, личный множитель сброшен.",
                    ephemeral=True
                )
                return

            old_until = row[0] or 0
            old_mult = row[1] or 0

            await db.execute(
                "UPDATE users SET donate_boost_until = 0, donate_boost_mult = 0 WHERE user_id = ?",
                (member.id,)
            )
            await db.commit()

        embed = discord.Embed(
            title="🧹 Личный множитель снят",
            description=(
                f"Игроку {member.mention} сброшен личный буст от пожертвований.\n"
                f"Прошлый множитель: **{f'x{old_mult/100}' if old_mult else 'не задан'}** | "
                f"Таймер: **{'активен' if old_until > 0 else 'неактивен'}**"
            ),
            color=discord.Color.orange()
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="checkmult", description="Проверить источники множителя и оставшееся время бустов игрока (Админ)")
    @app_commands.describe(member="Игрок для проверки")
    @app_commands.default_permissions(administrator=True)
    async def checkmult(self, interaction: discord.Interaction, member: discord.Member):
        now = time.time()
        role_ids = [r.id for r in member.roles]
        role_mult = 100
        best_role_name = None

        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            async with db.execute("PRAGMA table_info(users)") as cursor:
                u_cols = [col[1] for col in await cursor.fetchall()]
            if "donate_boost_mult" not in u_cols:
                await db.execute("ALTER TABLE users ADD COLUMN donate_boost_mult INTEGER DEFAULT 0")
                await db.commit()

            if role_ids:
                placeholders = ",".join("?" for _ in role_ids)
                async with db.execute(
                    f"SELECT role_id, multiplier FROM role_multipliers WHERE role_id IN ({placeholders}) ORDER BY multiplier DESC LIMIT 1",
                    role_ids
                ) as cursor:
                    r_row = await cursor.fetchone()
                    if r_row and r_row[1]:
                        role_mult = int(r_row[1])
                        role_obj = interaction.guild.get_role(r_row[0]) if interaction.guild else None
                        best_role_name = role_obj.name if role_obj else f"ID {r_row[0]}"

            async with db.execute(
                "SELECT donate_boost_until, COALESCE(donate_boost_mult, 0) FROM users WHERE user_id = ?",
                (member.id,)
            ) as cursor:
                u_row = await cursor.fetchone()
                personal_until = float(u_row[0] or 0) if u_row else 0.0
                personal_mult_val = int(u_row[1] or 0) if u_row else 0

            async with db.execute("SELECT boost_multiplier FROM settings WHERE id = 1") as cursor:
                s_row = await cursor.fetchone()
                default_boost_mult = int(s_row[0] or 200) if s_row else 200

            fund_mult_val = 150
            fund_label = "1.5x"
            fund_until = 0.0
            async with db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='server_fund'") as cursor:
                if await cursor.fetchone():
                    async with db.execute("SELECT bonus_mult, mult_label, buff_until FROM server_fund WHERE id = 1") as f_cur:
                        f_row = await f_cur.fetchone()
                        if f_row:
                            fund_mult_val = int(f_row[0] or 150)
                            fund_label = f_row[1] or f"{fund_mult_val/100:g}x"
                            fund_until = float(f_row[2] or 0)

        total_mult = role_mult
        lines = []

        if best_role_name:
            lines.append(f"🎭 **Роль ({best_role_name}):** `x{role_mult/100:g}` (навсегда, пока есть роль)")
        else:
            lines.append(f"🎭 **База / Роли:** `x{role_mult/100:g}` (бонусных ролей нет)")

        if now < personal_until:
            active_p_mult = personal_mult_val if personal_mult_val > 0 else default_boost_mult
            bonus_p = active_p_mult - 100
            total_mult += bonus_p
            rem_p = _format_remaining(personal_until - now)
            lines.append(f"✨ **Личный /donate:** `+{bonus_p}%` (`x{active_p_mult/100:g}`), осталось **{rem_p}**")
        else:
            lines.append("✨ **Личный /donate:** не активен")

        if now < fund_until:
            bonus_f = fund_mult_val - 100
            total_mult += bonus_f
            rem_f = _format_remaining(fund_until - now)
            lines.append(f"🏦 **Копилка сервера ({fund_label}):** `+{bonus_f}%`, осталось **{rem_f}**")
        else:
            lines.append("🏦 **Копилка сервера:** не активна")

        embed = discord.Embed(
            title=f"📊 Множители игрока {member.display_name}",
            description="\n".join(lines),
            color=discord.Color.blurple()
        )
        embed.add_field(name="Итоговый множитель", value=f"**x{total_mult/100:g}** (`{total_mult}%`)", inline=False)
        await interaction.response.send_message(embed=embed, ephemeral=True)


async def setup(bot):
    await bot.add_cog(Admin(bot))
