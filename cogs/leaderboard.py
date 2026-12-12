import random
import aiosqlite
import discord
from discord import app_commands
from discord.ext import commands
from core.config import DB_PATH, DB_TIMEOUT

# Роль «невидимка»
INVISIBLE_ROLE_ID = 1571093975962751007


class LeaderboardView(discord.ui.View):
    def __init__(self, bot, top_users, symbol, curr_name, guild, is_admin):
        super().__init__(timeout=120)
        self.bot = bot
        self.symbol = symbol
        self.curr_name = curr_name
        self.is_admin = is_admin

        # Перемешиваем невидимок ТОЛЬКО для обычных игроков
        if not self.is_admin:
            self.top_users = self.shuffle_invisible(top_users)
        else:
            self.top_users = list(top_users)

        self.page = 0
        self.per_page = 10
        self.max_pages = max(1, (len(self.top_users) + self.per_page - 1) // self.per_page)
        self.update_buttons()

    def shuffle_invisible(self, users):
        visible_users = []
        invisible_users = []

        for uid, total_bal, inv_flag in users:
            safe_total = total_bal or 0
            safe_inv = inv_flag or 0
            if safe_inv == 1:
                invisible_users.append((uid, safe_total, safe_inv))
            else:
                visible_users.append((uid, safe_total, safe_inv))

        top_3 = visible_users[:3]
        remaining = visible_users[3:]

        for inv_user in invisible_users:
            max_pos = min(20, len(remaining))
            if max_pos == 0:
                remaining.append(inv_user)
            else:
                fake_index = random.randint(0, max_pos)
                remaining.insert(fake_index, inv_user)

        return top_3 + remaining

    def update_buttons(self):
        self.clear_items()

        prev_btn = discord.ui.Button(
            style=discord.ButtonStyle.secondary,
            label="◀ Назад",
            disabled=(self.page == 0)
        )
        prev_btn.callback = self.prev_page

        next_btn = discord.ui.Button(
            style=discord.ButtonStyle.secondary,
            label="Вперед ▶",
            disabled=(self.page >= self.max_pages - 1)
        )
        next_btn.callback = self.next_page

        self.add_item(prev_btn)
        self.add_item(next_btn)

    async def prev_page(self, interaction: discord.Interaction):
        self.page = max(0, self.page - 1)
        self.update_buttons()
        embed = self.build_embed(interaction.guild)
        await interaction.response.edit_message(embed=embed, view=self)

    async def next_page(self, interaction: discord.Interaction):
        self.page = min(self.max_pages - 1, self.page + 1)
        self.update_buttons()
        embed = self.build_embed(interaction.guild)
        await interaction.response.edit_message(embed=embed, view=self)

    def build_embed(self, guild):
        embed = discord.Embed(
            title=f"🏆 Топ богачей ({self.curr_name})",
            description="Самые богатые игроки сервера Алатея (карман + банк):",
            color=discord.Color.gold()
        )

        if self.is_admin:
            embed.title += " [ADMIN VIEW]"
            embed.description += "\n*Вы видите реальные места и балансы (режим администратора).*"

        medals = ["🥇", "🥈", "🥉"]

        start_idx = self.page * self.per_page
        end_idx = start_idx + self.per_page
        page_users = self.top_users[start_idx:end_idx]

        for index, (user_id, total_balance, inv_flag) in enumerate(page_users):
            global_index = start_idx + index
            safe_total = total_balance or 0

            member = guild.get_member(user_id) if guild else None
            name = member.display_name if member else f"Игрок ({user_id})"

            is_invisible = ((inv_flag or 0) == 1) and (not self.is_admin)

            if global_index < 3:
                place = medals[global_index]
            else:
                place = f"**{global_index + 1}.**"

            display_balance = "???" if is_invisible else f"{safe_total:,}"

            embed.add_field(
                name=f"{place} {name}",
                value=f"> {display_balance} {self.symbol}",
                inline=False
            )

        embed.set_footer(text=f"Страница {self.page + 1} из {self.max_pages} | Валюта: {self.curr_name}")
        return embed


class Leaderboard(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.Cog.listener()
    async def on_member_update(self, before: discord.Member, after: discord.Member):
        """Автоматически ставит/снимает флаг в БД при выдаче/снятии роли"""
        had_role = any(role.id == INVISIBLE_ROLE_ID for role in before.roles)
        has_role = any(role.id == INVISIBLE_ROLE_ID for role in after.roles)

        if had_role == has_role:
            return

        flag_value = 1 if has_role else 0
        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            await db.execute(
                "UPDATE users SET is_invisible = ? WHERE user_id = ?",
                (flag_value, after.id)
            )
            await db.commit()

    @app_commands.command(name="top", description="Таблица лидеров")
    async def top(self, interaction: discord.Interaction):
        is_admin = bool(interaction.guild and interaction.user.guild_permissions.administrator)
        await interaction.response.defer(ephemeral=is_admin)

        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            async with db.execute("SELECT currency_symbol, currency_name FROM settings WHERE id = 1") as cursor:
                row = await cursor.fetchone()
                symbol = row[0] if row and row[0] else "🪙"
                curr_name = row[1] if row and row[1] else "Ала-коины"

            async with db.execute("""
                SELECT
                    user_id,
                    COALESCE(balance, 0) + COALESCE(bank_balance, 0) AS total_balance,
                    COALESCE(is_invisible, 0) AS is_invisible
                FROM users
                ORDER BY total_balance DESC
            """) as cursor:
                top_users = await cursor.fetchall()

        if not top_users:
            await interaction.followup.send("❌ В экономике еще нет игроков с деньгами!", ephemeral=is_admin)
            return

        view = LeaderboardView(self.bot, top_users, symbol, curr_name, interaction.guild, is_admin)
        embed = view.build_embed(interaction.guild)

        await interaction.followup.send(embed=embed, view=view, ephemeral=is_admin)


async def setup(bot):
    await bot.add_cog(Leaderboard(bot))
