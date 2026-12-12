import discord
from discord.ext import commands, tasks
from discord import app_commands
import aiosqlite
import random
import uuid
import time
from datetime import datetime, timedelta
from core.config import DB_PATH, DB_TIMEOUT

COLOR_DAILY = discord.Color.blue()
COLOR_WEEKLY = discord.Color.purple()
COLOR_MONTHLY = discord.Color.red()
COLOR_GOLDEN = discord.Color.gold()

BANNER_DAILY = "https://cdn.discordapp.com/attachments/1565998014907027567/1568984812876857474/f0486fbe-d8a8-4115-8b31-c5469d4c715b.png"
BANNER_WEEKLY = "https://cdn.discordapp.com/attachments/1570000999060607036/1571190161394630727/ad69a20e773903ad.png?ex=6af9d45d&is=6af882dd&hm=1250567492ec19fef33bee1f49bc617f264b923d35c0675d8a5c632628d187e3&"
BANNER_MONTHLY = "https://cdn.discordapp.com/attachments/1570000999060607036/1571190186006683718/5d5586f7729c5106.png?ex=6af9d463&is=6af882e3&hm=84fb2d8f02293c9ede019243a662921d6753e2962ff25094688b12262c303c5c&"


async def send_quest_completed_dm(bot: commands.Bot, user_id: int, quest_title: str, reward_text: str):
    async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
        async with db.execute("SELECT COALESCE(notify_quests, 0) FROM users WHERE user_id = ?", (user_id,)) as cursor:
            row = await cursor.fetchone()
            if not row or row[0] != 1:
                return

    user = bot.get_user(user_id)
    if user is None:
        try:
            user = await bot.fetch_user(user_id)
        except Exception:
            return

    embed = discord.Embed(
        title="🎉 Квест выполнен!",
        description=(
            f"Вы выполнили задание **«{quest_title}»**!\n"
            f"🎁 Награда: {reward_text}\n\n"
            f"Зайдите в `/quests`, чтобы забрать её."
        ),
        color=discord.Color.gold()
    )
    try:
        await user.send(embed=embed)
    except Exception:
        pass


async def _ensure_quest_owner(interaction: discord.Interaction, owner_id: int | None) -> bool:
    if owner_id is not None and interaction.user.id != owner_id:
        await interaction.response.send_message(
            "❌ Это меню квестов принадлежит другому игроку! Вызовите `/quests`, чтобы открыть своё.",
            ephemeral=True
        )
        return False
    return True


def get_progress_bar(current, target):
    if target == 0:
        return "🟩" * 10
    percent = min(1.0, current / target)
    filled = int(percent * 10)
    return "🟩" * filled + "⬜" * (10 - filled)


def get_time_left(period):
    now = datetime.now()
    if period == "daily":
        reset_time = datetime(now.year, now.month, now.day) + timedelta(days=1)
    elif period == "weekly":
        days_ahead = 7 - now.weekday()
        if days_ahead == 0:
            days_ahead = 7
        reset_time = now + timedelta(days=days_ahead)
        reset_time = datetime(reset_time.year, reset_time.month, reset_time.day)
    elif period == "monthly":
        reset_time = datetime(now.year + 1, 1, 1) if now.month == 12 else datetime(now.year, now.month + 1, 1)
    else:
        return ""
    diff = reset_time - now
    return f"через {diff.days}д {diff.seconds // 3600}ч" if diff.days > 0 else f"через {diff.seconds // 3600}ч {(diff.seconds % 3600) // 60}м"


class ClaimQuestButton(discord.ui.Button):
    def __init__(self, quest_id, reward_amount, reward_role_id, owner_id):
        unique_id = str(uuid.uuid4())
        super().__init__(style=discord.ButtonStyle.success, label="Забрать награду", emoji="🎁", custom_id=f"claim_{quest_id}_{unique_id}")
        self.quest_id = quest_id
        self.reward_amount = reward_amount
        self.reward_role_id = reward_role_id
        self.owner_id = owner_id

    async def callback(self, interaction: discord.Interaction):
        owner_id = getattr(self.view, "user_id", self.owner_id)
        if not await _ensure_quest_owner(interaction, owner_id):
            return

        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            async with db.execute(
                "SELECT is_completed FROM user_quests WHERE id = ? AND user_id = ?",
                (self.quest_id, interaction.user.id)
            ) as cursor:
                row = await cursor.fetchone()

            if not row or row[0] != 1:
                await interaction.response.send_message("❌ Этот квест еще не выполнен или награда уже забрана!", ephemeral=True)
                return

            role = None
            if self.reward_role_id:
                role = interaction.guild.get_role(self.reward_role_id) if interaction.guild else None
                if role and isinstance(interaction.user, discord.Member):
                    try:
                        await interaction.user.add_roles(role)
                    except discord.Forbidden:
                        await interaction.response.send_message("❌ Бот не может выдать эту роль.", ephemeral=True)
                        return
                else:
                    await interaction.response.send_message("❌ Роль не найдена на сервере.", ephemeral=True)
                    return

            final_reward = self.reward_amount
            if self.reward_amount > 0:
                async with db.execute("SELECT donate_boost_until FROM users WHERE user_id = ?", (interaction.user.id,)) as u_cursor:
                    u_row = await u_cursor.fetchone()
                    boost_until = u_row[0] if u_row else 0

                role_ids = [r.id for r in getattr(interaction.user, "roles", [])]
                has_role_mult = False
                if role_ids:
                    placeholders = ','.join('?' for _ in role_ids)
                    async with db.execute(f"SELECT MAX(multiplier) FROM role_multipliers WHERE role_id IN ({placeholders})", role_ids) as r_cursor:
                        r_row = await r_cursor.fetchone()
                        if r_row and r_row[0] and r_row[0] > 100:
                            has_role_mult = True

                if time.time() < boost_until or has_role_mult:
                    final_reward = int(self.reward_amount * 1.25)

                await db.execute("UPDATE users SET balance = balance + ? WHERE user_id = ?", (final_reward, interaction.user.id))

            await db.execute(
                "UPDATE user_quests SET is_completed = 2 WHERE id = ? AND user_id = ?",
                (self.quest_id, interaction.user.id)
            )
            await db.commit()

            async with db.execute("SELECT currency_symbol FROM settings WHERE id = 1") as cursor:
                sym_row = await cursor.fetchone()
                symbol = sym_row[0] if sym_row else "🪙"

        embed = discord.Embed(title="🎁 Награда получена!", color=discord.Color.green())
        if self.reward_role_id and role:
            embed.description = f"Вы получили роль {role.mention} за выполнение квеста!"
        elif self.reward_amount > 0:
            if final_reward > self.reward_amount:
                embed.description = f"Вы забрали **{final_reward:,}** {symbol} за выполнение квеста!\n*(Базовая награда: {self.reward_amount:,}, применен буст x1.25)*"
            else:
                embed.description = f"Вы забрали **{final_reward:,}** {symbol} за выполнение квеста!"

        self.disabled = True
        await interaction.response.edit_message(view=self.view)
        await interaction.followup.send(embed=embed, ephemeral=True)


class QuestPageButton(discord.ui.Button):
    def __init__(self, label, page_type, current_page, user_id, symbol, quests_data, notify_enabled):
        style = discord.ButtonStyle.primary if page_type == current_page else discord.ButtonStyle.secondary
        unique_id = str(uuid.uuid4())
        super().__init__(style=style, label=label, custom_id=f"page_{page_type}_{unique_id}")
        self.page_type, self.user_id, self.symbol, self.quests_data, self.notify_enabled = page_type, user_id, symbol, quests_data, notify_enabled

    async def callback(self, interaction: discord.Interaction):
        owner_id = getattr(self.view, "user_id", self.user_id)
        if not await _ensure_quest_owner(interaction, owner_id):
            return

        new_view = QuestView(self.quests_data, self.symbol, self.user_id, self.notify_enabled, current_page=self.page_type)
        await interaction.response.edit_message(view=new_view)


class ToggleNotifyButton(discord.ui.Button):
    def __init__(self, user_id, is_enabled, quests_data, symbol, current_page):
        label = "🔕 Отключить уведомления" if is_enabled else "🔔 Включить уведомления о выполнении"
        style = discord.ButtonStyle.secondary if is_enabled else discord.ButtonStyle.success
        unique_id = str(uuid.uuid4())
        super().__init__(style=style, label=label, custom_id=f"toggle_notify_{user_id}_{unique_id}")
        self.user_id, self.quests_data, self.symbol, self.current_page = user_id, quests_data, symbol, current_page

    async def callback(self, interaction: discord.Interaction):
        owner_id = getattr(self.view, "user_id", self.user_id)
        if not await _ensure_quest_owner(interaction, owner_id):
            return

        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            await db.execute("INSERT OR IGNORE INTO users (user_id, balance, bank_balance) VALUES (?, 0, 0)", (self.user_id,))
            async with db.execute("SELECT COALESCE(notify_quests, 0) FROM users WHERE user_id = ?", (self.user_id,)) as cursor:
                row = await cursor.fetchone()
                current_state = row[0] if row else 0

            new_state = 0 if current_state == 1 else 1
            await db.execute("UPDATE users SET notify_quests = ? WHERE user_id = ?", (new_state, self.user_id))
            await db.commit()

        if new_state == 1:
            msg = "✅ Уведомления включены! Бот будет присылать вам сообщения выполненных квестах."
        else:
            msg = "🔕 Уведомления отключены. Теперь бот не будет вам писать о выполнении квестов."

        new_view = QuestView(self.quests_data, self.symbol, self.user_id, bool(new_state), current_page=self.current_page)
        await interaction.response.edit_message(view=new_view)
        await interaction.followup.send(msg, ephemeral=True)


class QuestView(discord.ui.LayoutView):
    def __init__(self, quests_data, symbol, user_id, notify_enabled, current_page="daily"):
        super().__init__(timeout=180)
        self.quests_data, self.symbol, self.user_id = quests_data, symbol, user_id
        self.notify_enabled, self.current_page = notify_enabled, current_page

        has_golden = any(q.get("is_golden") for q in self.quests_data if q["period"] == current_page and q["is_completed"] != 2)
        self.accent_color = COLOR_GOLDEN if has_golden else (COLOR_DAILY if current_page == "daily" else (COLOR_WEEKLY if current_page == "weekly" else COLOR_MONTHLY))

        self.build_ui()

    def build_ui(self):
        self.clear_items()
        components = []

        current_banner = BANNER_DAILY if self.current_page == "daily" else (BANNER_WEEKLY if self.current_page == "weekly" else BANNER_MONTHLY)
        if current_banner:
            components.append(discord.ui.MediaGallery(discord.MediaGalleryItem(media=current_banner)))
            components.append(discord.ui.Separator(visible=True))

        components.append(discord.ui.TextDisplay("## 📜 Квесты\nВыполняйте задания, чтобы получать награды!"))
        components.append(discord.ui.Separator(visible=True))

        period_quests = [q for q in self.quests_data if q["period"] == self.current_page]
        period_names = {"daily": "📅 Ежедневные", "weekly": "📆 Еженедельные", "monthly": "🗓️ Ежемесячные"}

        if not period_quests:
            components.append(discord.ui.TextDisplay(f"### {period_names[self.current_page]}\nУ вас нет активных квестов."))
        else:
            components.append(discord.ui.TextDisplay(f"### {period_names[self.current_page]} *(сброс {get_time_left(self.current_page)})*"))
            for q in period_quests:
                q_title = q["title"]

                if q.get("is_golden"):
                    q_title = f"🌟 **{q_title}** (ЗОЛОТОЙ)"

                channel_mention = f"<#{q['channel_id']}>" if q.get('channel_id') else ""
                try:
                    q_desc = q["description"].format_map({"target": q["target"], "channel": channel_mention})
                except Exception:
                    q_desc = q["description"].replace("{channel}", "").replace(" в ", " ").format(target=q["target"]).strip()

                status = "✅ **НАГРАДА ЗАБРАНА**" if q["is_completed"] == 2 else ("🎁 **ГОТОВО К ПОЛУЧЕНИЮ**" if q["is_completed"] == 1 else f"{q['progress']}/{q['target']}")
                reward_text = f"<@&{q['reward_role_id']}>" if q['reward_role_id'] else f"**{q['reward']:,}** {self.symbol}"

                text = f"**{q_title}**\n{q_desc}\n> {get_progress_bar(q['progress'], q['target'])}\n> {status}\n> 🎁 Награда: {reward_text}"
                components.append(discord.ui.TextDisplay(text))

                if q["is_completed"] == 1:
                    row = discord.ui.ActionRow()
                    row.add_item(ClaimQuestButton(q["id"], q["reward"], q["reward_role_id"], self.user_id))
                    components.append(row)
                components.append(discord.ui.Separator(visible=True))

        pages_row = discord.ui.ActionRow()
        pages_row.add_item(QuestPageButton("📅 Ежедневные", "daily", self.current_page, self.user_id, self.symbol, self.quests_data, self.notify_enabled))
        pages_row.add_item(QuestPageButton("📆 Еженедельные", "weekly", self.current_page, self.user_id, self.symbol, self.quests_data, self.notify_enabled))
        pages_row.add_item(QuestPageButton("🗓️ Ежемесячные", "monthly", self.current_page, self.user_id, self.symbol, self.quests_data, self.notify_enabled))
        components.append(pages_row)

        notify_row = discord.ui.ActionRow()
        notify_row.add_item(ToggleNotifyButton(self.user_id, self.notify_enabled, self.quests_data, self.symbol, self.current_page))
        components.append(notify_row)

        self.add_item(discord.ui.Container(*components, accent_colour=self.accent_color))


async def ensure_quest_rows(db, user_id: int):
    """Гарантирует, что у игрока есть актуальные квесты на все периоды.

    Вызывается и из слеш-команды /quests, и из фонового цикла кога,
    чтобы прогресс квестов отслеживался автоматически — без первого
    запуска команды игроком.
    """
    now = datetime.now()
    today, current_week, current_month = now.strftime("%Y-%m-%d"), now.strftime("%Y-W%W"), now.strftime("%Y-%m")

    async with db.execute("PRAGMA table_info(user_quests)") as cursor:
        columns = [col[1] for col in await cursor.fetchall()]
        if "template_id" not in columns:
            await db.execute("ALTER TABLE user_quests ADD COLUMN template_id INTEGER DEFAULT NULL")
        if "channel_id" not in columns:
            await db.execute("ALTER TABLE user_quests ADD COLUMN channel_id INTEGER DEFAULT NULL")
        if "is_golden" not in columns:
            await db.execute("ALTER TABLE user_quests ADD COLUMN is_golden INTEGER DEFAULT 0")
    await db.commit()

    await db.execute("INSERT OR IGNORE INTO users (user_id, balance, bank_balance) VALUES (?, 0, 0)", (user_id,))

    await db.execute("DELETE FROM user_quests WHERE user_id = ? AND period = 'daily' AND last_reset != ?", (user_id, today))
    await db.execute("DELETE FROM user_quests WHERE user_id = ? AND period = 'weekly' AND last_reset != ?", (user_id, current_week))
    await db.execute("DELETE FROM user_quests WHERE user_id = ? AND period = 'monthly' AND last_reset != ?", (user_id, current_month))

    for period, count_needed, curr_reset in [("daily", 3, today), ("weekly", 2, current_week), ("monthly", 1, current_month)]:
        async with db.execute("SELECT COUNT(*) FROM user_quests WHERE user_id = ? AND period = ?", (user_id, period)) as cursor:
            count = (await cursor.fetchone())[0]

        if count == 0:
            async with db.execute("PRAGMA table_info(quest_templates)") as cursor:
                columns = [col[1] for col in await cursor.fetchall()]
                if "channel_id" not in columns:
                    await db.execute("ALTER TABLE quest_templates ADD COLUMN channel_id INTEGER DEFAULT NULL")
                    await db.commit()

            async with db.execute("SELECT id, quest_type, min_target, max_target, reward_min, reward_max, reward_role_id, channel_id FROM quest_templates WHERE period = ?", (period,)) as t_cursor:
                templates = await t_cursor.fetchall()
            if templates:
                for t in random.sample(templates, min(count_needed, len(templates))):
                    t_id, q_type, min_t, max_t, r_min, r_max, r_id, ch_id = t
                    target = random.randint(min_t, max_t)
                    reward = random.randint(r_min, r_max) if not r_id else 0

                    await db.execute("INSERT INTO user_quests (user_id, quest_type, target, reward, reward_role_id, period, last_reset, channel_id, template_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", (user_id, q_type, target, reward, r_id, period, curr_reset, ch_id, t_id))

    await db.commit()


class Quests(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.quest_sync_loop.start()

    def cog_unload(self):
        self.quest_sync_loop.cancel()

    @tasks.loop(minutes=5)
    async def quest_sync_loop(self):
        await self.bot.wait_until_ready()
        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            async with db.execute("SELECT user_id FROM users") as cursor:
                user_ids = [row[0] for row in await cursor.fetchall()]
            for user_id in user_ids:
                try:
                    await ensure_quest_rows(db, user_id)
                except Exception:
                    continue

    @quest_sync_loop.error
    async def quest_sync_loop_error(self, error):
        print(f"Quests sync loop error: {error!r}")

    @app_commands.command(name="quests", description="Посмотреть свои квесты")
    async def quests(self, interaction: discord.Interaction):
        user_id = interaction.user.id

        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            await ensure_quest_rows(db, user_id)

            async with db.execute("SELECT currency_symbol FROM settings WHERE id = 1") as cursor:
                row = await cursor.fetchone()
                symbol = row[0] if row else "🪙"

            async with db.execute("SELECT COALESCE(notify_quests, 0) FROM users WHERE user_id = ?", (user_id,)) as cursor:
                row = await cursor.fetchone()
                notify_enabled = bool(row[0]) if row else False

            async with db.execute("""
                SELECT u.id, u.quest_type, u.progress, u.target, u.is_completed, u.reward, u.reward_role_id, u.period, t.title, t.description, u.channel_id
                FROM user_quests u
                LEFT JOIN quest_templates t ON u.template_id = t.id
                WHERE u.user_id = ?
            """, (user_id,)) as cursor:
                all_quests_raw = await cursor.fetchall()

        quests_data = []
        for q in all_quests_raw:
            q_id, q_type, progress, target, is_completed, reward, reward_role_id, period, title, desc, channel_id = q
            quests_data.append({
                "id": q_id, "title": title if title else q_type, "description": desc if desc else "Выполните задание",
                "progress": progress, "target": target, "is_completed": is_completed, "reward": reward,
                "reward_role_id": reward_role_id, "period": period, "channel_id": channel_id
            })

        await interaction.response.send_message(view=QuestView(quests_data, symbol, user_id, notify_enabled, current_page="daily"))


async def setup(bot):
    await bot.add_cog(Quests(bot))
