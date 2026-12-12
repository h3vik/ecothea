import discord
from discord.ext import commands
from discord import app_commands
import aiosqlite
import random
import time
from core.config import DB_PATH, DB_TIMEOUT

# Время на взлом (18 секунд)
TIME_LIMIT = 18.0

# --- ИНТЕРФЕЙС ВЗЛОМА ---
class HackView(discord.ui.View):
    def __init__(self, sequence, robber, target, bot):
        super().__init__(timeout=TIME_LIMIT)
        self.sequence = sequence
        self.robber = robber
        self.target = target
        self.bot = bot
        self.current_index = 0
        self.message = None
        self.start_time = time.time()

        emojis = ["🔴", "🟠", "🔵", "🔷", "🟢", "🟩", "🟡", "🟪", "⬛", "⬜"]
        styles = [
            discord.ButtonStyle.danger, discord.ButtonStyle.danger,
            discord.ButtonStyle.primary, discord.ButtonStyle.primary,
            discord.ButtonStyle.success, discord.ButtonStyle.success,
            discord.ButtonStyle.secondary, discord.ButtonStyle.secondary,
            discord.ButtonStyle.secondary, discord.ButtonStyle.secondary
        ]

        for emoji, style in zip(emojis, styles):
            self.add_item(HackButton(emoji, style))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.robber.id:
            await interaction.response.send_message("❌ Это не ваш взлом!", ephemeral=True)
            return False
        return True

    async def on_timeout(self):
        for child in self.children:
            child.disabled = True
        
        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            async with db.execute("SELECT balance FROM users WHERE user_id = ?", (self.robber.id,)) as cursor:
                row = await cursor.fetchone()
                bal = row[0] if row else 0
            
            penalty = int(bal * 0.20)
            new_bal = max(0, bal - penalty)
            
            await db.execute("UPDATE users SET balance = ?, last_rob = ? WHERE user_id = ?", (new_bal, time.time(), self.robber.id))
            await db.commit()

        embed = discord.Embed(
            title="🚨 ПОЛИЦИЯ АЛАТЕИ!",
            description=f"Вы слишком долго возились с сейфом. Полиция приехала и арестовала вас.\nВы оштрафованы на **{penalty:,}** монет (20% от баланса).",
            color=discord.Color.dark_red()
        )

        if self.message:
            await self.message.edit(embed=embed, view=self)


class HackButton(discord.ui.Button):
    def __init__(self, emoji, style):
        super().__init__(style=style, emoji=emoji, label=" ")
        self.emoji_str = emoji

    async def callback(self, interaction: discord.Interaction):
        view: HackView = self.view
        
        if self.emoji_str == view.sequence[view.current_index]:
            view.current_index += 1
            
            if view.current_index >= len(view.sequence):
                view.stop()
                
                if random.randint(1, 100) <= 25:
                    embed = discord.Embed(
                        title="⚠️ СИСТЕМНЫЙ СБОЙ",
                        description="Вы ввели код верно, но система безопасности перезагрузилась. Сейф заблокирован.\nВы ушли ни с чем.",
                        color=discord.Color.orange()
                    )
                else:
                    async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
                        async with db.execute("SELECT balance FROM users WHERE user_id = ?", (view.target.id,)) as cursor:
                            row = await cursor.fetchone()
                            target_bal = row[0] if row else 0
                        
                        stolen = int(target_bal * 0.30)
                        
                        if stolen <= 0:
                            embed = discord.Embed(
                                title="💸 Пусто!",
                                description="Вы взломали сейф, но он оказался пуст. У жертвы нет денег.",
                                color=discord.Color.light_grey()
                            )
                        else:
                            await db.execute("UPDATE users SET balance = balance - ? WHERE user_id = ?", (stolen, view.target.id))
                            await db.execute("UPDATE users SET balance = balance + ?, last_rob = ? WHERE user_id = ?", (stolen, time.time(), view.robber.id))
                            await db.commit()

                            embed = discord.Embed(
                                title="💰 ОГРАБЛЕНИЕ УСПЕШНО!",
                                description=f"Вы взломали сейф и забрали **{stolen:,}** монет у {view.target.mention}!",
                                color=discord.Color.green()
                            )
                
                for child in view.children:
                    child.disabled = True
                await interaction.response.edit_message(embed=embed, view=view)
                return
                
            elapsed = int(time.time() - view.start_time)
            remaining = max(0, int(TIME_LIMIT) - elapsed)
            
            embed = discord.Embed(
                title="🔒 Взлом сейфа",
                description=f"Вы пытаетесь взломать сейф {view.target.mention}.\n\n"
                            f"Введите правильную последовательность:\n"
                            f"**{' - '.join(view.sequence)}**\n\n"
                            f"*У вас осталось {remaining} секунд!*\n"
                            f"*Осталось нажать: {len(view.sequence) - view.current_index}*",
                color=discord.Color.dark_grey()
            )
            await interaction.response.edit_message(embed=embed)
            
        else:
            view.stop()
            
            async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
                async with db.execute("SELECT balance FROM users WHERE user_id = ?", (view.robber.id,)) as cursor:
                    row = await cursor.fetchone()
                    bal = row[0] if row else 0
                
                penalty = int(bal * 0.20)
                new_bal = max(0, bal - penalty)
                
                await db.execute("UPDATE users SET balance = ?, last_rob = ? WHERE user_id = ?", (new_bal, time.time(), view.robber.id))
                await db.commit()
            
            embed = discord.Embed(
                title="🚨 СИГНАЛИЗАЦИЯ!",
                description=f"Вы нажали не ту кнопку. Сработала сигнализация, и вы сбежали, потеряв **{penalty:,}** монет (20% от баланса).",
                color=discord.Color.dark_red()
            )
            
            for child in view.children:
                child.disabled = True
            await interaction.response.edit_message(embed=embed, view=view)


class Crimes(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="rob", description="Попытаться ограбить пользователя")
    @app_commands.describe(member="Кого грабим?")
    async def rob(self, interaction: discord.Interaction, member: discord.Member):
        if member.id == interaction.user.id:
            await interaction.response.send_message("❌ Вы не можете ограбить самого себя!", ephemeral=True)
            return
        if member.bot:
            await interaction.response.send_message("❌ У ботов нет денег!", ephemeral=True)
            return
            
        # Ищем роль, в названии которой есть слово "Нищий" (игнорируя символы вроде "・")
        if any("Нищий" in role.name for role in member.roles):
            await interaction.response.send_message("❌ У нищего нечего взять! Он сам еле сводит концы с концами.", ephemeral=True)
            return

        # ПРОВЕРКА НА ЗАЩИЩЕННУЮ РОЛЬ (Личный сейф и т.д.)
        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            async with db.execute("SELECT name FROM shop_items WHERE is_protected = 1") as cursor:
                protected_roles = await cursor.fetchall()
        
        for p_role in protected_roles:
            if discord.utils.get(member.roles, name=p_role[0]):
                await interaction.response.send_message(f"❌ У этой жертвы есть **{p_role[0]}**! Вы не можете её ограбить.", ephemeral=True)
                return

        is_admin = interaction.user.guild_permissions.administrator

        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            async with db.execute("SELECT rob_cooldown, currency_symbol FROM settings WHERE id = 1") as cursor:
                row = await cursor.fetchone()
                cooldown, symbol = row if row else (1814400, "🪙")

            async with db.execute("SELECT last_rob, balance FROM users WHERE user_id = ?", (interaction.user.id,)) as cursor:
                row = await cursor.fetchone()
                if row:
                    last_rob, balance = row
                else:
                    await db.execute("INSERT INTO users (user_id, balance) VALUES (?, 0)", (interaction.user.id,))
                    last_rob, balance = 0, 0

            now = time.time()
            if not is_admin and (now - last_rob < cooldown):
                remaining = int(cooldown - (now - last_rob))
                days = remaining // 86400
                hours = (remaining % 86400) // 3600
                await interaction.response.send_message(
                    f"❌ Вы залегли на дно после прошлого дела! Выходить на дело можно через **{days}д {hours}ч**.",
                    ephemeral=True
                )
                return

            async with db.execute("SELECT balance FROM users WHERE user_id = ?", (member.id,)) as cursor:
                row = await cursor.fetchone()
                if not row or row[0] < 100:
                    await interaction.response.send_message("❌ У этой жертвы слишком мало денег. Сейф пуст.", ephemeral=True)
                    return

        colors = ["🔴", "🟠", "🔵", "🔷", "🟢", "🟩", "🟡", "🟪", "⬛", "⬜"]
        sequence = [random.choice(colors) for _ in range(10)]

        embed = discord.Embed(
            title="🔒 Взлом сейфа",
            description=f"Вы пытаетесь взломать сейф {member.mention}.\n\n"
                        f"Введите правильную последовательность:\n"
                        f"**{' - '.join(sequence)}**\n\n"
                        f"*У вас {int(TIME_LIMIT)} секунд, пока не приехала полиция!*",
            color=discord.Color.dark_grey()
        )
        
        view = HackView(sequence, interaction.user, member, self.bot)
        await interaction.response.send_message(embed=embed, view=view)
        view.message = await interaction.original_response()

async def setup(bot):
    await bot.add_cog(Crimes(bot))