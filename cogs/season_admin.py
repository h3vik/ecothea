import discord
from core.season import COIN
from discord.ext import commands
from discord import app_commands
import aiosqlite
import datetime
import asyncio
import re
import uuid
from core.config import DB_PATH, DB_TIMEOUT


def parse_role_ids(raw_text: str) -> set[int]:
    """Извлекает числовые ID ролей из строки (через запятую, пробел, перенос строки)."""
    if not raw_text or not raw_text.strip():
        return set()
    return {int(match) for match in re.findall(r"\d+", raw_text)}


def parse_item_tokens(raw_text: str) -> tuple[set[int], set[str]]:
    """Разбирает строку предметов-исключений на числовые ID и текстовые названия."""
    if not raw_text or not raw_text.strip():
        return set(), set()

    item_ids: set[int] = set()
    item_names: set[str] = set()

    for part in re.split(r"[,\n;]+", raw_text):
        cleaned = part.strip()
        if not cleaned:
            continue
        if cleaned.isdigit():
            item_ids.add(int(cleaned))
        else:
            item_names.add(cleaned.casefold())

    return item_ids, item_names


# --- ФОНОВАЯ ЗАДАЧА ДЛЯ СНЯТИЯ РОЛЕЙ ---
async def remove_advantage_roles(guild: discord.Guild, role_ids: list, channel: discord.TextChannel):
    removed_count = 0
    for member in guild.members:
        if member.bot:
            continue
        roles_to_remove = [role for role in member.roles if role.id in role_ids]
        if roles_to_remove:
            try:
                await member.remove_roles(*roles_to_remove, reason="Сброс сезона экономики")
                removed_count += 1
                await asyncio.sleep(1.0)
            except discord.Forbidden:
                pass
            except Exception as e:
                print(f"Ошибка при снятии ролей: {e}")

    if channel:
        try:
            embed = discord.Embed(
                title="🧹 Очистка ролей завершена",
                description=f"Успешно снято преимущественных ролей у **{removed_count}** участников.",
                color=discord.Color.blue()
            )
            await channel.send(embed=embed)
        except Exception:
            pass


# --- МОДАЛКА ДЛЯ ПОДТВЕРЖДЕНИЯ СБРОСА ---
class ResetSeasonModal(discord.ui.Modal, title="Подтверждение сброса сезона"):
    confirm_word = discord.ui.TextInput(
        label="Введите слово RESET",
        placeholder="RESET",
        max_length=10,
        required=True
    )
    excluded_roles = discord.ui.TextInput(
        label="Роли-исключения (ID через запятую)",
        placeholder="Например: 123456789012345678, 987654321098765432 (опционально)",
        style=discord.TextStyle.paragraph,
        required=False,
        max_length=1000
    )
    excluded_items = discord.ui.TextInput(
        label="Предметы-исключения (ID или названия)",
        placeholder="Например: 1, 4 или Ключ, VIP-билет (опционально)",
        style=discord.TextStyle.paragraph,
        required=False,
        max_length=1000
    )

    async def on_submit(self, interaction: discord.Interaction):
        if self.confirm_word.value.strip().upper() != "RESET":
            await interaction.response.send_message("❌ Сброс отменен.", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True)

        exempt_role_ids = parse_role_ids(self.excluded_roles.value)
        exempt_item_ids, exempt_item_names = parse_item_tokens(self.excluded_items.value)

        now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        season_id = datetime.datetime.now().strftime("%Y_%m_%d")
        guild = interaction.guild
        channel = interaction.channel

        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            await db.execute("""
                CREATE TABLE IF NOT EXISTS season_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    season_id TEXT,
                    user_id INTEGER,
                    username TEXT,
                    balance INTEGER,
                    date TEXT
                )
            """)

            async with db.execute("SELECT user_id, COALESCE(balance,0)+COALESCE(bank_balance,0) AS capital FROM users ORDER BY capital DESC, user_id LIMIT 10") as cursor:
                top_players = await cursor.fetchall()

            for rank, (uid, bal) in enumerate(top_players, 1):
                member = guild.get_member(uid)
                name = member.display_name if member else "Неизвестный"
                await db.execute(
                    "INSERT INTO season_history (season_id, user_id, username, balance, date) VALUES (?, ?, ?, ?, ?)",
                    (season_id, uid, name, bal, now)
                )

            role_ids_to_remove = set()
            async with db.execute("SELECT role_id FROM role_multipliers") as cursor:
                async for row in cursor:
                    if row[0]:
                        role_ids_to_remove.add(row[0])
            async with db.execute("SELECT role_id FROM shop_items WHERE is_protected = 1 AND role_id IS NOT NULL") as cursor:
                async for row in cursor:
                    if row[0]:
                        role_ids_to_remove.add(row[0])

            # ИСПРАВЛЕНИЕ: Ищем роли по частичному совпадению
            special_role_names = ["Нищий"]
            for role in guild.roles:
                if any(name in role.name for name in special_role_names):
                    role_ids_to_remove.add(role.id)

            # Применяем исключения по ролям
            role_ids_to_remove -= exempt_role_ids

            # Собираем итоговый список ID предметов-исключений из shop_items
            final_exempt_item_ids = set(exempt_item_ids)
            if exempt_item_names:
                async with db.execute("SELECT id, name FROM shop_items") as cursor:
                    async for item_id, item_name in cursor:
                        if item_name and item_name.casefold() in exempt_item_names:
                            final_exempt_item_ids.add(item_id)

            # 🚀 ДОБАВЛЕН СБРОС ДЛЯ ПАРАЗИТА
            await db.execute("""
                UPDATE users SET eco_source='wipe',
                    balance = 0, bank_balance = 0, last_daily = 0, last_work = 0, last_rob = 0, 
                    last_chat_reward = 0, donated = 0, donate_boost_until = 0, last_donate = 0, 
                    tickets = 0, bj_plays_today = 0, ttt_wins_today = 0, cases_opened = 0,
                    bj_pvp_plays_today = 0, ttt_pvp_plays_today = 0, coinflip_plays_today = 0,
                    roulette_plays_today = 0, beggar_golden_boost_until = 0, donate_boost_mult = 0,
                    parasite_earned = 0, has_parasite_role_ever = 0
            """)

            if final_exempt_item_ids:
                placeholders = ",".join("?" for _ in final_exempt_item_ids)
                await db.execute(
                    f"DELETE FROM inventory WHERE item_id IS NULL OR item_id NOT IN ({placeholders})",
                    tuple(final_exempt_item_ids)
                )
            else:
                await db.execute("DELETE FROM inventory")

            await db.execute("DELETE FROM user_quests")
            await db.execute("INSERT INTO quest_resets VALUES(-1,1) ON CONFLICT(user_id) DO UPDATE SET revision=revision+1")
            await db.execute("DELETE FROM quest_goals")
            await db.execute("DELETE FROM quest_contributions")
            from core.economy3 import reset
            await reset(db)
            await db.execute("DELETE FROM case_boosts")
            await db.execute("DELETE FROM role_multipliers")
            await db.commit()

        top_list = ""
        for i, (uid, bal) in enumerate(top_players[:3], 1):
            member = guild.get_member(uid)
            name = member.display_name if member else "Неизвестный"
            top_list += f"{i}. **{name}** - {bal:,} {COIN}\n"

        roles_info = (
            ", ".join(f"<@&{rid}>" for rid in sorted(exempt_role_ids))
            if exempt_role_ids else "нет"
        )
        items_info = (
            ", ".join(f"`ID:{iid}`" for iid in sorted(final_exempt_item_ids))
            if final_exempt_item_ids else "нет"
        )

        embed = discord.Embed(
            title="🔄 Сезон успешно сброшен!",
            description=f"**ID сезона:** `{season_id}`\n\n"
                        f"### 🏆 Топ-3 на момент сброса:\n{top_list}\n"
                        f"**Роли-исключения:** {roles_info}\n"
                        f"**Предметы-исключения:** {items_info}\n\n"
                        f"*Экономика обнулена. В фоне запущено снятие ролей...*",
            color=discord.Color.green()
        )
        await interaction.followup.send(embed=embed, ephemeral=True)

        if role_ids_to_remove:
            bot = interaction.client
            bot.loop.create_task(remove_advantage_roles(guild, list(role_ids_to_remove), channel))


# --- ФУНКЦИЯ ДЛЯ ГЕНЕРАЦИИ КРАСИВОГО EMBED'А ИСТОРИИ ---
def generate_history_embed(history_data, page):
    season = history_data[page]
    season_id = season[0][0]
    date_str = season[0][4]

    season_number = len(history_data) - page

    try:
        dt = datetime.datetime.strptime(date_str, "%Y-%m-%d %H:%M:%S")
        month = dt.month
        year = dt.year

        if month in [12, 1, 2]:
            season_name = "❄️ Зима"
            season_year = f"{year}/{year + 1}" if month == 12 else f"{year - 1}/{year}"
        elif month in [3, 4, 5]:
            season_name = "🌱 Весна"
            season_year = str(year)
        elif month in [6, 7, 8]:
            season_name = "☀️ Лето"
            season_year = str(year)
        else:
            season_name = "🍂 Осень"
            season_year = str(year)

        period_text = f"**{season_name} {season_year}**"
    except Exception:
        period_text = f"Сезон {season_id}"

    embed = discord.Embed(
        title=f"📜 История сезонов (Страница {page + 1}/{len(history_data)})",
        description=f"**Сезон #{season_number}** • {period_text}\n*Сброс: {date_str.split(' ')[0]}*\n\n",
        color=discord.Color.blurple()
    )

    for index, row in enumerate(season):
        username = row[2]
        balance = row[3]
        medals = ["🥇", "🥈", "🥉"]
        place = medals[index] if index < 3 else f"**{index + 1}.**"
        embed.add_field(name=f"{place} {username}", value=f"> Баланс: **{balance:,}**", inline=False)

    return embed


# --- КНОПКИ ПАГИНАЦИИ ИСТОРИИ ---
class HistoryPageButton(discord.ui.Button):
    def __init__(self, label, new_page, current_page, history_data):
        unique_id = str(uuid.uuid4())
        super().__init__(style=discord.ButtonStyle.primary, label=label, custom_id=f"hist_{unique_id}")
        self.new_page = new_page
        self.current_page = current_page
        self.history_data = history_data

    async def callback(self, interaction: discord.Interaction):
        embed = generate_history_embed(self.history_data, self.new_page)
        view = HistoryView(self.history_data, self.new_page)
        await interaction.response.edit_message(embed=embed, view=view)


# --- ВЬЮ ДЛЯ ИСТОРИИ СЕЗОНОВ ---
class HistoryView(discord.ui.View):
    def __init__(self, history_data, page=0):
        super().__init__(timeout=180)
        self.history_data = history_data
        self.page = page

        if self.page > 0:
            self.add_item(HistoryPageButton("◀ Предыдущий сезон", self.page - 1, self.page, self.history_data))
        if self.page < len(self.history_data) - 1:
            self.add_item(HistoryPageButton("Следующий сезон ▶", self.page + 1, self.page, self.history_data))


# --- ВСПОМОГАТЕЛЬНАЯ ФУНКЦИЯ ДЛЯ ОТПРАВКИ ИСТОРИИ ---
async def show_history_menu(interaction: discord.Interaction):
    async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
        async with db.execute("SELECT DISTINCT season_id FROM season_history ORDER BY id DESC") as cursor:
            seasons = [row[0] for row in await cursor.fetchall()]

        if not seasons:
            await interaction.response.send_message("📜 История сезонов пуста. Ещё не было ни одного сброса.", ephemeral=True)
            return

        history_data = []
        for s_id in seasons:
            async with db.execute("""
                SELECT season_id, user_id, username, balance, date FROM season_history 
                WHERE season_id = ? ORDER BY balance DESC LIMIT 10
            """, (s_id,)) as cursor:
                history_data.append(await cursor.fetchall())

    embed = generate_history_embed(history_data, 0)
    view = HistoryView(history_data, 0)
    await interaction.response.send_message(embed=embed, view=view, ephemeral=True)


# --- ПАНЕЛЬ УПРАВЛЕНИЯ (АДМИН) ---
class SeasonAdminView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=180)

    @discord.ui.button(label="Сбросить сезон", style=discord.ButtonStyle.danger, emoji="🔄", row=0)
    async def reset_season(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(ResetSeasonModal())

    @discord.ui.button(label="Текущий топ", style=discord.ButtonStyle.primary, emoji="🏆", row=0)
    async def current_top(self, interaction: discord.Interaction, button: discord.ui.Button):
        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            async with db.execute("SELECT currency_symbol FROM settings WHERE id = 1") as cursor:
                row = await cursor.fetchone()
                symbol = row[0] if row else "🪙"
            async with db.execute("SELECT user_id, COALESCE(balance,0)+COALESCE(bank_balance,0) AS capital FROM users ORDER BY capital DESC, user_id LIMIT 10") as cursor:
                top_users = await cursor.fetchall()

        if not top_users:
            await interaction.response.send_message("❌ В базе пока нет игроков.", ephemeral=True)
            return

        embed = discord.Embed(title="🏆 Текущий топ игроков", color=discord.Color.gold())
        for index, (user_id, balance) in enumerate(top_users):
            member = interaction.guild.get_member(user_id)
            name = member.display_name if member else "Неизвестный"
            medals = ["🥇", "🥈", "🥉"]
            place = medals[index] if index < 3 else f"**{index + 1}.**"
            embed.add_field(name=f"{place} {name}", value=f"> Баланс: **{balance:,}** {symbol}", inline=False)

        await interaction.response.send_message(embed=embed, ephemeral=True)

    @discord.ui.button(label="История сезонов", style=discord.ButtonStyle.secondary, emoji="📜", row=1)
    async def season_history(self, interaction: discord.Interaction, button: discord.ui.Button):
        await show_history_menu(interaction)


class SeasonAdmin(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="seasonconf", description="Управление сезонами экономики (Админ)")
    @app_commands.default_permissions(administrator=True)
    async def seasonconf(self, interaction: discord.Interaction):
        embed = discord.Embed(
            title="⚙️ Управление сезонами",
            description="Здесь ты можешь сбросить экономику, посмотреть текущий топ и историю победителей.\n\n"
                        "⚠️ **Внимание:** Сброс обнуляет балансы и **снимает роли с преимуществами**.",
            color=discord.Color.dark_purple()
        )
        await interaction.response.send_message(embed=embed, view=SeasonAdminView(), ephemeral=True)

    @app_commands.command(name="season_history", description="Посмотреть историю прошлых сезонов")
    async def season_history_public(self, interaction: discord.Interaction):
        await show_history_menu(interaction)


async def setup(bot):
    await bot.add_cog(SeasonAdmin(bot))
