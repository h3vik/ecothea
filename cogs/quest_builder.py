import discord
from discord.ext import commands
from discord import app_commands
import aiosqlite
import random
from datetime import datetime
from core.config import DB_PATH, DB_TIMEOUT

# --- МОДАЛКА ДЛЯ ВВОДА ДАННЫХ КВЕСТА (5 ПОЛЕЙ) ---
class QuestDetailsModal(discord.ui.Modal, title="Детали квеста"):
    title_input = discord.ui.TextInput(label="Название", placeholder="Например: 💼 Работяга", max_length=50)
    description = discord.ui.TextInput(label="Описание ({target}, {channel})", placeholder="Напишите {target} раз в {channel}", max_length=100)
    targets = discord.ui.TextInput(label="Цели (мин, макс через запятую)", placeholder="2, 5", max_length=15)
    rewards = discord.ui.TextInput(label="Награды (мин, макс через запятую)", placeholder="2000, 5000", max_length=20)
    role_id = discord.ui.TextInput(label="ID роли (необязательно)", placeholder="Оставь пустым, если награда деньги", required=False, max_length=25)

    def __init__(self, quest_type, period, channel_id=None):
        super().__init__()
        self.quest_type = quest_type
        self.period = period
        self.channel_id = channel_id

    async def on_submit(self, interaction: discord.Interaction):
        try:
            t_parts = self.targets.value.split(',')
            min_t = int(t_parts[0].strip())
            max_t = int(t_parts[1].strip()) if len(t_parts) > 1 else min_t
            
            r_parts = self.rewards.value.split(',')
            r_min = int(r_parts[0].strip())
            r_max = int(r_parts[1].strip()) if len(r_parts) > 1 else r_min
            
            r_id = int(self.role_id.value.strip()) if self.role_id.value.strip() else None
        except (ValueError, IndexError):
            await interaction.response.send_message("❌ Неверный формат! Проверь числа.", ephemeral=True)
            return

        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            async with db.execute("PRAGMA table_info(quest_templates)") as cursor:
                columns = [col[1] for col in await cursor.fetchall()]
                if "channel_id" not in columns:
                    await db.execute("ALTER TABLE quest_templates ADD COLUMN channel_id INTEGER DEFAULT NULL")
                    await db.commit()

            await db.execute(
                "INSERT INTO quest_templates (quest_type, title, description, min_target, max_target, reward_min, reward_max, reward_role_id, period, channel_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (self.quest_type, self.title_input.value, self.description.value, min_t, max_t, r_min, r_max, r_id, self.period, self.channel_id)
            )
            await db.commit()
            
        reward_text = f"Роль (ID: {r_id})" if r_id else "Деньги"
        await interaction.response.send_message(f"✅ Шаблон **{self.title_input.value}** добавлен!", ephemeral=True)

# --- НОВАЯ МОДАЛКА РЕДАКТИРОВАНИЯ (СТРОГО 5 ПОЛЕЙ) ---
class EditQuestTemplateModal(discord.ui.Modal, title="Редактировать шаблон"):
    quest_id = discord.ui.TextInput(label="ID шаблона", placeholder="Введите ID из списка", max_length=10)
    new_title = discord.ui.TextInput(label="Новое название", placeholder="Оставь пустым, чтобы не менять", required=False, max_length=50)
    new_desc = discord.ui.TextInput(label="Новое описание", placeholder="Оставь пустым, чтобы не менять", required=False, max_length=100)
    new_targets = discord.ui.TextInput(label="Новые цели (мин, макс)", placeholder="Например: 3, 6", required=False, max_length=15)
    new_rewards = discord.ui.TextInput(label="Новые награды или ID роли", placeholder="2000,5000 (деньги) или 123456789 (роль)", required=False, max_length=25)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            q_id = int(self.quest_id.value)
        except ValueError:
            await interaction.response.send_message("❌ ID должен быть числом!", ephemeral=True)
            return

        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            # Проверяем существование
            async with db.execute("SELECT id FROM quest_templates WHERE id = ?", (q_id,)) as cursor:
                if not await cursor.fetchone():
                    await interaction.response.send_message("❌ Шаблон с таким ID не найден!", ephemeral=True)
                    return

            updates = []
            params = []

            if self.new_title.value.strip():
                updates.append("title = ?")
                params.append(self.new_title.value.strip())
            
            if self.new_desc.value.strip():
                updates.append("description = ?")
                params.append(self.new_desc.value.strip())
            
            if self.new_targets.value.strip():
                try:
                    t_parts = self.new_targets.value.split(',')
                    min_t = int(t_parts[0].strip())
                    max_t = int(t_parts[1].strip()) if len(t_parts) > 1 else min_t
                    updates.append("min_target = ?")
                    params.append(min_t)
                    updates.append("max_target = ?")
                    params.append(max_t)
                except (ValueError, IndexError):
                    await interaction.response.send_message("❌ Неверный формат целей! Пример: 2, 5", ephemeral=True)
                    return

            if self.new_rewards.value.strip():
                val = self.new_rewards.value.strip()
                if "," in val:
                    # Ввели деньги (мин, макс)
                    try:
                        r_parts = val.split(',')
                        r_min = int(r_parts[0].strip())
                        r_max = int(r_parts[1].strip()) if len(r_parts) > 1 else r_min
                        updates.append("reward_min = ?")
                        params.append(r_min)
                        updates.append("reward_max = ?")
                        params.append(r_max)
                        updates.append("reward_role_id = NULL") # Сбрасываем роль, раз даем деньги
                    except (ValueError, IndexError):
                        await interaction.response.send_message("❌ Неверный формат наград (деньги)! Пример: 2000, 5000", ephemeral=True)
                        return
                else:
                    # Ввели одиночное число (ID роли)
                    try:
                        r_id = int(val)
                        updates.append("reward_role_id = ?")
                        params.append(r_id)
                        updates.append("reward_min = 0")
                        updates.append("reward_max = 0") # Сбрасываем деньги, раз даем роль
                    except ValueError:
                        await interaction.response.send_message("❌ Неверный формат! Введи '2000,5000' для денег или ID роли числом.", ephemeral=True)
                        return

            if updates:
                params.append(q_id)
                query = f"UPDATE quest_templates SET {', '.join(updates)} WHERE id = ?"
                await db.execute(query, params)
                await db.commit()
                await interaction.response.send_message(f"✅ Шаблон ID {q_id} успешно обновлен!", ephemeral=True)
            else:
                await interaction.response.send_message("❌ Ты ничего не изменил.", ephemeral=True)

# --- ВЫБОР КАНАЛА ---
class ChannelSelect(discord.ui.Select):
    def __init__(self, guild, period):
        self.period = period
        options = [
            discord.SelectOption(label=channel.name, value=str(channel.id), emoji="💬")
            for channel in guild.text_channels
        ][:25]
        super().__init__(placeholder="Выберите канал для квеста...", min_values=1, max_values=1, options=options)

    async def callback(self, interaction: discord.Interaction):
        channel_id = int(self.values[0])
        await interaction.response.send_modal(QuestDetailsModal("chat", self.period, channel_id))

class SelectChannelView(discord.ui.View):
    def __init__(self, guild, period):
        super().__init__(timeout=120)
        self.add_item(ChannelSelect(guild, period))

# --- МЕНЮ ВЫБОРА ПЕРИОДА ---
class SelectPeriodView(discord.ui.View):
    def __init__(self, quest_type):
        super().__init__(timeout=120)
        self.quest_type = quest_type

    @discord.ui.button(label="Ежедневный", style=discord.ButtonStyle.primary, emoji="📅")
    async def daily(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.quest_type == "chat":
            view = SelectChannelView(interaction.guild, "daily")
            await interaction.response.send_message("Выбери канал для квеста:", view=view, ephemeral=True)
        else:
            await interaction.response.send_modal(QuestDetailsModal(self.quest_type, "daily"))

    @discord.ui.button(label="Еженедельный", style=discord.ButtonStyle.secondary, emoji="📆")
    async def weekly(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.quest_type == "chat":
            view = SelectChannelView(interaction.guild, "weekly")
            await interaction.response.send_message("Выбери канал для квеста:", view=view, ephemeral=True)
        else:
            await interaction.response.send_modal(QuestDetailsModal(self.quest_type, "weekly"))

    @discord.ui.button(label="Ежемесячный", style=discord.ButtonStyle.danger, emoji="🗓️")
    async def monthly(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.quest_type == "chat":
            view = SelectChannelView(interaction.guild, "monthly")
            await interaction.response.send_message("Выбери канал для квеста:", view=view, ephemeral=True)
        else:
            await interaction.response.send_modal(QuestDetailsModal(self.quest_type, "monthly"))

# --- МЕНЮ ВЫБОРА ТИПА ---
class SelectQuestTypeView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=120)

    @discord.ui.button(label="Работа (work)", style=discord.ButtonStyle.primary, emoji="💼", row=0)
    async def add_work(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message("Выбери период:", view=SelectPeriodView("work"), ephemeral=True)

    @discord.ui.button(label="Казино (casino)", style=discord.ButtonStyle.primary, emoji="🎰", row=0)
    async def add_casino(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message("Выбери период:", view=SelectPeriodView("casino"), ephemeral=True)

    @discord.ui.button(label="Заработок (earn)", style=discord.ButtonStyle.success, emoji="💰", row=1)
    async def add_earn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message("Выбери период:", view=SelectPeriodView("earn"), ephemeral=True)

    @discord.ui.button(label="Кейсы (case)", style=discord.ButtonStyle.success, emoji="📦", row=1)
    async def add_case(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message("Выбери период:", view=SelectPeriodView("case"), ephemeral=True)

    @discord.ui.button(label="Донат (donate)", style=discord.ButtonStyle.danger, emoji="❤️", row=2)
    async def add_donate(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message("Выбери период:", view=SelectPeriodView("donate"), ephemeral=True)

    @discord.ui.button(label="Банк (bank)", style=discord.ButtonStyle.secondary, emoji="🏦", row=2)
    async def add_bank(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message("Выбери период:", view=SelectPeriodView("bank"), ephemeral=True)

    @discord.ui.button(label="Дейли (daily)", style=discord.ButtonStyle.secondary, emoji="🎁", row=3)
    async def add_daily(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message("Выбери период:", view=SelectPeriodView("daily"), ephemeral=True)

    @discord.ui.button(label="Считалочка (chat)", style=discord.ButtonStyle.secondary, emoji="🔢", row=3)
    async def add_chat(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message("Выбери период:", view=SelectPeriodView("chat"), ephemeral=True)

# --- ГЛАВНОЕ МЕНЮ КОНСТРУКТОРА ---
class QuestBuilderMainView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=180)

    @discord.ui.button(label="Создать квест", style=discord.ButtonStyle.success, emoji="➕", row=0)
    async def create_quest(self, interaction: discord.Interaction, button: discord.ui.Button):
        embed = discord.Embed(title="Шаг 1: Выбери тип квеста", description="Нажми на кнопку ниже, чтобы выбрать тип.", color=discord.Color.blurple())
        await interaction.response.send_message(embed=embed, view=SelectQuestTypeView(), ephemeral=True)

    @discord.ui.button(label="Список квестов", style=discord.ButtonStyle.secondary, emoji="📋", row=0)
    async def list_quests(self, interaction: discord.Interaction, button: discord.ui.Button):
        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            async with db.execute("PRAGMA table_info(quest_templates)") as cursor:
                columns = [col[1] for col in await cursor.fetchall()]
                if "channel_id" not in columns:
                    await db.execute("ALTER TABLE quest_templates ADD COLUMN channel_id INTEGER DEFAULT NULL")
                    await db.commit()

            async with db.execute("SELECT id, title, quest_type, min_target, max_target, reward_min, reward_max, reward_role_id, period, channel_id FROM quest_templates") as cursor:
                templates = await cursor.fetchall()

        if not templates:
            await interaction.response.send_message("❌ В базе нет шаблонов квестов.", ephemeral=True)
            return

        embed = discord.Embed(title="📋 Список шаблонов", color=discord.Color.blurple())
        for t in templates:
            reward_text = f"Роль (ID: {t[7]})" if t[7] else f"{t[5]:,}-{t[6]:,} монет"
            channel_text = f"\nКанал: <#{t[9]}>" if t[9] else ""
            embed.add_field(
                name=f"ID: {t[0]} | {t[1]} ({t[8]})",
                value=f"Тип: `{t[2]}`\nЦель: {t[3]}-{t[4]}\nНаграда: {reward_text}{channel_text}",
                inline=False
            )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @discord.ui.button(label="Редактировать квест", style=discord.ButtonStyle.primary, emoji="✏️", row=1)
    async def edit_quest(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(EditQuestTemplateModal())

    @discord.ui.button(label="Удалить квест", style=discord.ButtonStyle.danger, emoji="🗑️", row=1)
    async def delete_quest(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(DeleteQuestTemplateModal())

class DeleteQuestTemplateModal(discord.ui.Modal, title="Удалить шаблон"):
    quest_id = discord.ui.TextInput(label="ID шаблона", placeholder="Введите ID", max_length=10)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            q_id = int(self.quest_id.value)
        except ValueError:
            return
        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            await db.execute("DELETE FROM quest_templates WHERE id = ?", (q_id,))
            await db.commit()
        await interaction.response.send_message(f"✅ Шаблон ID {q_id} удален!", ephemeral=True)


# --- КОГ ---
class QuestBuilder(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="quest_builder", description="Конструктор квестов (Админ)")
    @app_commands.default_permissions(administrator=True)
    async def quest_builder(self, interaction: discord.Interaction):
        embed = discord.Embed(title="🛠 Конструктор квестов", color=discord.Color.dark_purple())
        await interaction.response.send_message(embed=embed, view=QuestBuilderMainView(), ephemeral=True)

    @app_commands.command(name="resetquests", description="Сбросить квесты игроку (Админ)")
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(member="Кому сбросить квесты? (Оставь пустым, чтобы сбросить всем)")
    async def resetquests(self, interaction: discord.Interaction, member: discord.Member = None):
        today = datetime.now().strftime("%Y-%m-%d")
        current_week = datetime.now().strftime("%Y-W%W")
        current_month = datetime.now().strftime("%Y-%m")

        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            async with db.execute("PRAGMA table_info(user_quests)") as cursor:
                columns = [col[1] for col in await cursor.fetchall()]
                if "template_id" not in columns:
                    await db.execute("ALTER TABLE user_quests ADD COLUMN template_id INTEGER DEFAULT NULL")
                    await db.commit()

            if member:
                await db.execute("DELETE FROM user_quests WHERE user_id = ?", (member.id,))
                await db.commit()
                
                for period, count_needed, curr_reset in [("daily", 3, today), ("weekly", 1, current_week), ("monthly", 1, current_month)]:
                    async with db.execute("SELECT id, quest_type, min_target, max_target, reward_min, reward_max, reward_role_id, channel_id FROM quest_templates WHERE period = ?", (period,)) as t_cursor:
                        templates = await t_cursor.fetchall()
                    if templates:
                        for t in random.sample(templates, min(count_needed, len(templates))):
                            t_id, q_type, min_t, max_t, r_min, r_max, r_id, ch_id = t[0], t[1], t[2], t[3], t[4], t[5], t[6], t[7]
                            target = random.randint(min_t, max_t)
                            reward = random.randint(r_min, r_max) if not r_id else 0
                            await db.execute("INSERT INTO user_quests (user_id, quest_type, target, reward, reward_role_id, period, last_reset, channel_id, template_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", (member.id, q_type, target, reward, r_id, period, curr_reset, ch_id, t_id))
                
                await db.commit()
                await interaction.response.send_message(f"✅ Квесты игрока {member.mention} успешно обновлены!", ephemeral=True)
                
            else:
                await db.execute("DELETE FROM user_quests")
                await db.commit()
                await interaction.response.send_message("⚠️ Все квесты у всех игроков удалены. Новые сгенерируются автоматически при заходе в `/quests`.", ephemeral=True)

async def setup(bot):
    await bot.add_cog(QuestBuilder(bot))