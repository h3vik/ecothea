import discord
from discord.ext import commands
from discord import app_commands
import aiosqlite
import random
from core.config import DB_PATH

# хардкод роли невидимый
INVISIBLE_ROLE_ID = 1571093975962751007


class LeaderboardView(discord.ui.View):
    def __init__(self, bot, top_users, symbol, curr_name, guild, is_admin):
        super().__init__(timeout=120)
        self.bot = bot
        self.symbol = symbol
        self.curr_name = curr_name
        self.is_admin = is_admin

        # Перемешиваем невидимок ТОЛЬКО если смотрит НЕ админ
        if not self.is_admin:
            self.top_users = self.shuffle_invisible(top_users, guild)
        else:
            self.top_users = top_users

        self.page = 0
        self.per_page = 10
        self.max_pages = max(1, (len(self.top_users) + self.per_page - 1) // self.per_page)
        self.update_buttons()

    def shuffle_invisible(self, users, guild):
        visible_users = []
        invisible_users = []

        # users — список кортежей (user_id, total_balance, is_invisible)
        for uid, total_bal, inv_flag in users:
            if inv_flag == 1:
                invisible_users.append((uid, total_bal, inv_flag))
            else:
                visible_users.append((uid, total_bal, inv_flag))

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

        prev_btn = discord.ui.Button(style=discord.ButtonStyle.secondary, label="◀ Назад", disabled=(self.page == 0))
        prev_btn.callback = self.prev_page

        next_btn = discord.ui.Button(style=discord.ButtonStyle.secondary, label="Вперед ▶", disabled=(self.page >= self.max_pages - 1))
        next_btn.callback = self.next_page

        self.add_item(prev_btn)
        self.add_item(next_btn)

    async def prev_page(self, interaction: discord.Interaction):
        self.page -= 1
        self.update_buttons()
        embed = self.build_embed(interaction.guild)
        await interaction.response.edit_message(embed=embed, view=self)

    async def next_page(self, interaction: discord.Interaction):
        self.page += 1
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

            member = guild.get_member(user_id) if guild else None
            name = member.display_name if member else "Неизвестный игрок"

            # Скрываем баланс, если флаг 1 и смотрит не админ
            is_invisible = (inv_flag == 1) and (not self.is_admin)

            if global_index < 3:
                place = medals[global_index]
            else:
                place = f"**{global_index + 1}.**"

            display_balance = "???" if is_invisible else f"{total_balance:,}"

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

        if not had_role and has_role:
            async with aiosqlite.connect(DB_PATH) as db:
                await db.execute("UPDATE users SET is_invisible = 1 WHERE user_id = ?", (after.id,))
                await db.commit()
        elif had_role and not has_role:
            async with aiosqlite.connect(DB_PATH) as db:
                await db.execute("UPDATE users SET is_invisible = 0 WHERE user_id = ?", (after.id,))
                await db.commit()

    @app_commands.command(name="top", description="Таблица лидеров")
    async def top(self, interaction: discord.Interaction):
        # Проверяем, админ ли это
        is_admin = interaction.user.guild_permissions.administrator

        # Если админ — ответ скрытый, если игрок — публичный
        await interaction.response.defer(ephemeral=is_admin)

        async with aiosqlite.connect(DB_PATH) as db:
            async with db.execute("SELECT currency_symbol, currency_name FROM settings WHERE id = 1") as cursor:
                row = await cursor.fetchone()
                symbol = row[0] if row else "🪙"
                curr_name = row[1] if row else "Ала-коины"

            # Суммируем баланс в кармане и в банке
            async with db.execute("""
                SELECT user_id, COALESCE(balance, 0) + COALESCE(bank_balance, 0) AS total_balance, is_invisible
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
