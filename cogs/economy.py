import discord
from discord.ext import commands
from discord import app_commands
import aiosqlite
import time
import random
import asyncio
import io
from datetime import datetime
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont
from core.config import DB_PATH, DEFAULT_CURRENCY_SYMBOL, DB_TIMEOUT
from parasite_system import parasite_manager, PARASITE_ROLE_ID

WORK_JOBS = [
    ("грузчиком в порту Алатеи", "📦"),
    ("официантом в местной таверне", "🍺"),
    ("курьером по доставке пиццы", "🍕"),
    ("программистом на фрилансе", "💻"),
    ("уборщиком в штабе Алатеи", "🧹"),
    ("тестировщиком новых игр", "🎮"),
]

WORK_FAILS = [
    "Ты весь день пролистывал ленту в соцсетях и ничего не заработал...",
    "Ты случайно сломал кофемашину на работе, и тебе пришлось возмещать ущерб. Баланс не изменился.",
    "Ты проспал свою смену и получил выговор от начальства.",
]

VOICE_REWARD_AMOUNT = 300
VOICE_REWARD_INTERVAL = 600

BEGGAR_MAX_DEBT = 1_000_000
BEGGAR_GOLDEN_CHANCE = 0.5
BEGGAR_DONATE_GOLDEN_CHANCE = 2.0
BEGGAR_DONATE_BOOST_HOURS = 6

SERVER_FUND_TIERS = [
    {"goal": 50_000, "mult": 133, "hours": 4, "label": "1.33x"},
    {"goal": 100_000, "mult": 150, "hours": 6, "label": "1.5x"},
    {"goal": 150_000, "mult": 167, "hours": 8, "label": "1.67x"},
]

BASE_DIR = Path(__file__).resolve().parent.parent
ASSETS_DIR = BASE_DIR / "assets"


def _emoji_progress_bar(current: int, goal: int, blocks: int = 10, fill_emoji: str = "🟨", empty_emoji: str = "⬜") -> str:
    safe_goal = max(1, goal)
    ratio = max(0.0, min(1.0, current / safe_goal))
    filled = int(round(ratio * blocks))
    filled = max(0, min(blocks, filled))
    pct = int(ratio * 100)
    bar = (fill_emoji * filled) + (empty_emoji * (blocks - filled))
    return f"{bar} **{pct}%**"


def _load_bar_font(size: int, bold: bool = False):
    fname = "arialbd.ttf" if bold else "arial.ttf"
    paths = [
        str(ASSETS_DIR / fname),
        str(BASE_DIR / fname),
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "C:/Windows/Fonts/arialbd.ttf" if bold else "C:/Windows/Fonts/arial.ttf",
    ]
    for p in paths:
        try:
            return ImageFont.truetype(p, size)
        except OSError:
            pass
    return ImageFont.load_default()


def render_fund_bar(current: int, goal: int, mult_label: str, hours: int, buff_active: bool) -> discord.File:
    w, h = 860, 170
    im = Image.new("RGB", (w, h), "#1b1c24")
    d = ImageDraw.Draw(im)

    d.rounded_rectangle((12, 12, w - 12, h - 12), radius=22, fill="#242532", outline="#3c3f54", width=2)

    safe_goal = max(1, goal)
    ratio = max(0.0, min(1.0, current / safe_goal))
    pct = int(ratio * 100)

    title_font = _load_bar_font(26, bold=True)
    meta_font = _load_bar_font(20, bold=False)
    pct_font = _load_bar_font(22, bold=True)

    d.text((36, 32), f"Копилка сервера: {current:,} / {goal:,}".replace(",", " "), font=title_font, fill="#f3f4f6", anchor="lt")
    status_text = f"Буст {mult_label} ({hours}ч) АКТИВЕН" if buff_active else f"Цель: {mult_label} на {hours}ч"
    status_color = "#fbbf24" if buff_active else "#a5b4fc"
    d.text((w - 36, 35), status_text, font=meta_font, fill=status_color, anchor="rt")

    bar_x1, bar_y1 = 36, 78
    bar_x2, bar_y2 = w - 36, 118
    d.rounded_rectangle((bar_x1, bar_y1, bar_x2, bar_y2), radius=16, fill="#14151c", outline="#323548", width=2)

    fill_w = int((bar_x2 - bar_x1) * ratio)
    if fill_w > 0:
        fill_color = "#f59e0b" if buff_active else "#6366f1"
        d.rounded_rectangle((bar_x1, bar_y1, max(bar_x1 + 24, bar_x1 + fill_w), bar_y2), radius=16, fill=fill_color)

    d.text(((bar_x1 + bar_x2) // 2, (bar_y1 + bar_y2) // 2), f"{pct}%", font=pct_font, fill="#ffffff", anchor="mm")

    rem = max(0, goal - current)
    d.text((36, 130), f"Осталось собрать: {rem:,}".replace(",", " "), font=meta_font, fill="#9ca3af", anchor="lt")

    buf = io.BytesIO()
    im.save(buf, format="PNG")
    buf.seek(0)
    return discord.File(buf, filename="server_fund.png")


class Economy(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.voice_tasks = {}
        self.chat_cooldowns = {}

    async def cog_load(self):
        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            await parasite_manager.ensure_schema(db)
            await db.commit()

    async def _ensure_donate_boost_column(self, db: aiosqlite.Connection):
        async with db.execute("PRAGMA table_info(users)") as cursor:
            columns = [col[1] for col in await cursor.fetchall()]
        if "donate_boost_mult" not in columns:
            await db.execute("ALTER TABLE users ADD COLUMN donate_boost_mult INTEGER DEFAULT 0")
        if "beggar_golden_boost_until" not in columns:
            await db.execute("ALTER TABLE users ADD COLUMN beggar_golden_boost_until REAL DEFAULT 0")
        if "parasite_earned" not in columns:
            await db.execute("ALTER TABLE users ADD COLUMN parasite_earned INTEGER DEFAULT 0")
        if "has_parasite_role_ever" not in columns:
            await db.execute("ALTER TABLE users ADD COLUMN has_parasite_role_ever INTEGER DEFAULT 0")
        await db.commit()

    async def _ensure_server_fund(self, db: aiosqlite.Connection):
        await db.execute(
            """CREATE TABLE IF NOT EXISTS server_fund (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                current_amount INTEGER DEFAULT 0,
                goal_amount INTEGER DEFAULT 100000,
                bonus_mult INTEGER DEFAULT 150,
                duration_hours INTEGER DEFAULT 6,
                mult_label TEXT DEFAULT '1.5x',
                buff_until REAL DEFAULT 0
            )"""
        )
        async with db.execute("PRAGMA table_info(server_fund)") as cur:
            cols = [c[1] for c in await cur.fetchall()]
        if "mult_label" not in cols:
            await db.execute("ALTER TABLE server_fund ADD COLUMN mult_label TEXT DEFAULT '1.5x'")

        tier = random.choice(SERVER_FUND_TIERS)
        await db.execute(
            """INSERT OR IGNORE INTO server_fund
               (id, current_amount, goal_amount, bonus_mult, duration_hours, mult_label, buff_until)
               VALUES (1, 0, ?, ?, ?, ?, 0)""",
            (tier["goal"], tier["mult"], tier["hours"], tier["label"])
        )
        await db.commit()

    async def get_server_fund(self):
        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            await self._ensure_server_fund(db)
            async with db.execute(
                """SELECT current_amount, goal_amount, bonus_mult, duration_hours, mult_label, buff_until
                   FROM server_fund WHERE id = 1"""
            ) as cursor:
                row = await cursor.fetchone()
                if row:
                    return {
                        "current": row[0] or 0,
                        "goal": row[1] or 100_000,
                        "mult": row[2] or 150,
                        "hours": row[3] or 6,
                        "label": row[4] or f"{(row[2] or 150)/100:g}x",
                        "buff_until": float(row[5] or 0),
                    }
                return {
                    "current": 0,
                    "goal": 100_000,
                    "mult": 150,
                    "hours": 6,
                    "label": "1.5x",
                    "buff_until": 0.0,
                }

    async def get_settings(self):
        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            async with db.execute("""SELECT currency_name, currency_symbol, daily_reward, work_reward, 
                work_min_percent, work_max_percent, work_lucky_chance, work_lucky_multiplier,
                chat_min_reward, chat_max_reward, chat_cooldown, boost_multiplier, boost_duration,
                donate_min_amount, donate_max_amount, boost_mult_min,
                chat_case_chance, chat_case_id
                FROM settings WHERE id = 1""") as cursor:
                row = await cursor.fetchone()
                if row:
                    return {
                        "name": row[0], "symbol": row[1], "daily": row[2], "work": row[3],
                        "min_p": row[4], "max_p": row[5], "lucky": row[6], "mult": row[7],
                        "chat_min": row[8], "chat_max": row[9], "chat_cd": row[10],
                        "boost_mult": row[11], "boost_dur": row[12],
                        "donate_min": row[13], "donate_max": row[14], "boost_min": row[15],
                        "chat_case_chance": row[16], "chat_case_id": row[17]
                    }
                return {
                    "name": "Ала-коины", "symbol": DEFAULT_CURRENCY_SYMBOL, "daily": 500, "work": 150,
                    "min_p": 80, "max_p": 120, "lucky": 5, "mult": 3,
                    "chat_min": 250, "chat_max": 350, "chat_cd": 60,
                    "boost_mult": 200, "boost_dur": 24, "donate_min": 1000, "donate_max": 100000, "boost_min": 150,
                    "chat_case_chance": 2.0, "chat_case_id": None
                }

    async def get_user(self, user_id):
        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            await self._ensure_donate_boost_column(db)
            async with db.execute(
                """SELECT balance, bank_balance, last_daily, last_work, donated,
                          last_chat_reward, donate_boost_until, last_donate, is_invisible,
                          COALESCE(donate_boost_mult, 0), COALESCE(beggar_golden_boost_until, 0)
                   FROM users WHERE user_id = ?""",
                (user_id,)
            ) as cursor:
                row = await cursor.fetchone()
                if not row:
                    await db.execute("INSERT OR IGNORE INTO users (user_id, balance, bank_balance) VALUES (?, 0, 0)", (user_id,))
                    await db.commit()
                    return 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0.0
                return (
                    row[0] or 0,
                    row[1] or 0,
                    row[2] or 0,
                    row[3] or 0,
                    row[4] or 0,
                    row[5] or 0,
                    row[6] or 0,
                    row[7] or 0,
                    row[8] or 0,
                    row[9] or 0,
                    float(row[10] or 0),
                )

    async def get_multiplier(self, member: discord.Member, boost_until: float, boost_mult: int, personal_boost_mult: int = 0):
        role_ids = [role.id for role in member.roles]
        role_mult = 100
        if role_ids:
            placeholders = ','.join('?' for _ in role_ids)
            async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
                async with db.execute(f"SELECT MAX(multiplier) FROM role_multipliers WHERE role_id IN ({placeholders})", role_ids) as cursor:
                    row = await cursor.fetchone()
                    if row and row[0]:
                        role_mult = row[0]

        now = time.time()
        total_mult = role_mult
        is_beggar = any("Нищий" in role.name for role in member.roles)

        if not is_beggar and now < (boost_until or 0):
            active_boost = personal_boost_mult if personal_boost_mult and personal_boost_mult > 0 else boost_mult
            total_mult += (active_boost - 100)

        fund = await self.get_server_fund()
        if now < fund["buff_until"]:
            total_mult += (fund["mult"] - 100)

        return total_mult

    async def update_quest_progress(self, user_id, quest_type, amount=1):
        if quest_type == "earn" and amount <= 0:
            return False

        now = datetime.now()
        today = now.strftime("%Y-%m-%d")
        current_week = now.strftime("%Y-W%W")
        current_month = now.strftime("%Y-%m")

        is_quest_done = False
        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            async with db.execute("SELECT id, progress, target, is_completed, period, last_reset FROM user_quests WHERE user_id = ? AND quest_type = ? AND is_completed = 0", (user_id, quest_type)) as cursor:
                quests = await cursor.fetchall()

            for q in quests:
                q_id, progress, target, is_completed, period, last_reset = q

                is_valid = False
                if period == "daily" and last_reset == today:
                    is_valid = True
                elif period == "weekly" and last_reset == current_week:
                    is_valid = True
                elif period == "monthly" and last_reset == current_month:
                    is_valid = True

                if not is_valid:
                    continue

                progress += amount
                if progress >= target:
                    progress = target
                    await db.execute("UPDATE user_quests SET progress = ?, is_completed = 1 WHERE id = ?", (progress, q_id))

                    async with db.execute("SELECT notify_quests FROM users WHERE user_id = ?", (user_id,)) as u_cursor:
                        u_row = await u_cursor.fetchone()
                        if u_row and u_row[0] == 1:
                            is_quest_done = True
                else:
                    await db.execute("UPDATE user_quests SET progress = ? WHERE id = ?", (progress, q_id))

            await db.commit()
        return is_quest_done

    @commands.Cog.listener()
    async def on_member_update(self, before: discord.Member, after: discord.Member):
        if before.roles == after.roles:
            return

        had_role = any(r.id == PARASITE_ROLE_ID for r in before.roles)
        has_role = any(r.id == PARASITE_ROLE_ID for r in after.roles)

        if not had_role and has_role:
            async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
                await self._ensure_donate_boost_column(db)
                await parasite_manager.mark_owner_ready(db, after.id)
                await db.execute("INSERT OR IGNORE INTO users (user_id, balance, bank_balance) VALUES (?, 0, 0)", (after.id,))
                await db.execute("UPDATE users SET has_parasite_role_ever = 1 WHERE user_id = ?", (after.id,))
                await db.commit()

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.author.bot or not message.guild:
            return
        if message.content.startswith(('/bot ', '/', '!')):
            return
        if len(message.content.strip()) < 2:
            return
        if (discord.utils.utcnow() - message.author.created_at).total_seconds() < 300:
            return

        await parasite_manager.record_chat_message(message.author.id)

        # Списание Паразита срабатывает на КАЖДОЕ сообщение (база 50..75), без ожидания КД чата
        chat_payouts = await parasite_manager.collect_payouts(
            guild=message.guild,
            source_user_id=message.author.id,
            base_reward=0,
            source_type="chat",
        )

        if chat_payouts:
            async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
                await self._ensure_donate_boost_column(db)
                await parasite_manager.ensure_schema(db)
                for owner_id, share in chat_payouts:
                    await db.execute("INSERT OR IGNORE INTO users (user_id, balance, bank_balance) VALUES (?, 0, 0)", (owner_id,))
                    await db.execute(
                        """UPDATE users
                           SET balance = COALESCE(balance, 0) + ?,
                               parasite_earned = COALESCE(parasite_earned, 0) + ?,
                               has_parasite_role_ever = 1
                           WHERE user_id = ?""",
                        (share, share, owner_id)
                    )
                await db.commit()

            for owner_id, share in chat_payouts:
                if share > 0:
                    await self.update_quest_progress(owner_id, "earn", amount=share)

        user_id = message.author.id
        now = time.time()
        last_chat = self.chat_cooldowns.get(user_id, 0)
        settings = await self.get_settings()

        if now - last_chat >= settings['chat_cd']:
            self.chat_cooldowns[user_id] = now

            _, _, _, _, _, _, boost_until, _, _, personal_boost_mult, _ = await self.get_user(user_id)
            reward = random.randint(settings['chat_min'], settings['chat_max'])
            multiplier = await self.get_multiplier(message.author, boost_until, settings['boost_mult'], personal_boost_mult)
            reward = (reward * multiplier) // 100

            async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
                await db.execute(
                    "UPDATE users SET balance = COALESCE(balance, 0) + ?, last_chat_reward = ? WHERE user_id = ?",
                    (reward, now, message.author.id)
                )

                if settings['chat_case_id'] and settings['chat_case_chance'] > 0:
                    if random.uniform(0, 100) <= settings['chat_case_chance']:
                        async with db.execute("SELECT id FROM shop_items WHERE name = ?", (f"Кейс: {settings['chat_case_id']}",)) as cursor:
                            case_item = await cursor.fetchone()

                        if case_item:
                            await db.execute("INSERT INTO inventory (user_id, item_id) VALUES (?, ?)", (message.author.id, case_item[0]))
                            await db.commit()

                            embed = discord.Embed(
                                title="🎁 Вам выпал кейс!",
                                description=f"{message.author.mention}, за активность в чате вам выпал **Кейс (ID: {settings['chat_case_id']})**!\n"
                                            f"Он добавлен в ваш инвентарь (`/inventory`).\n\n"
                                            f"⚠️ *Чтобы открыть его, вам понадобится ключ из магазина.*",
                                color=discord.Color.gold()
                            )

                            try:
                                await message.reply(content=message.author.mention, embed=embed, mention_author=False, ephemeral=True)
                            except Exception:
                                pass

                await db.commit()

            if reward > 0:
                await self.update_quest_progress(message.author.id, "earn", amount=reward)

    @commands.Cog.listener()
    async def on_voice_state_update(self, member: discord.Member, before: discord.VoiceState, after: discord.VoiceState):
        if member.bot:
            return

        if before.channel is None and after.channel is not None:
            self.voice_tasks[member.id] = self.bot.loop.create_task(self.voice_reward_task(member, after.channel))

        elif before.channel is not None and after.channel is None:
            if member.id in self.voice_tasks:
                self.voice_tasks[member.id].cancel()
                del self.voice_tasks[member.id]

    async def voice_reward_task(self, member: discord.Member, channel: discord.VoiceChannel):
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

        await asyncio.sleep(interval)

        while True:
            if member.voice is None or member.voice.channel != channel:
                break

            if len([m for m in channel.members if not m.bot]) < 2:
                await asyncio.sleep(interval)
                continue

            if member.voice.self_deaf or member.voice.self_mute:
                await asyncio.sleep(interval)
                continue

            voice_payouts = await parasite_manager.collect_payouts(
                guild=channel.guild,
                source_user_id=member.id,
                base_reward=amount,
                source_type="voice",
            )

            async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
                await self._ensure_donate_boost_column(db)
                await parasite_manager.ensure_schema(db)
                await db.execute("UPDATE users SET balance = COALESCE(balance, 0) + ? WHERE user_id = ?", (amount, member.id))
                for owner_id, share in voice_payouts:
                    await db.execute("INSERT OR IGNORE INTO users (user_id, balance, bank_balance) VALUES (?, 0, 0)", (owner_id,))
                    await db.execute(
                        """UPDATE users
                           SET balance = COALESCE(balance, 0) + ?,
                               parasite_earned = COALESCE(parasite_earned, 0) + ?,
                               has_parasite_role_ever = 1
                           WHERE user_id = ?""",
                        (share, share, owner_id)
                    )
                await db.commit()

            if amount and amount > 0:
                await self.update_quest_progress(member.id, "earn", amount=amount)

            for owner_id, share in voice_payouts:
                if share > 0:
                    await self.update_quest_progress(owner_id, "earn", amount=share)

            await asyncio.sleep(interval)

    @app_commands.command(name="daily", description="Получить ежедневную награду")
    async def daily(self, interaction: discord.Interaction):
        settings = await self.get_settings()
        _, _, last_daily, _, _, _, boost_until, _, is_inv, personal_boost_mult, _ = await self.get_user(interaction.user.id)

        now = time.time()
        cooldown = 86400
        is_admin = interaction.user.guild_permissions.administrator

        if not is_admin and (now - last_daily < cooldown):
            remaining = int(cooldown - (now - last_daily))
            await interaction.response.send_message(f"❌ Приходите через **{remaining // 3600}ч {(remaining % 3600) // 60}м**.", ephemeral=True)
            return

        multiplier = await self.get_multiplier(interaction.user, boost_until, settings['boost_mult'], personal_boost_mult)
        reward = (settings['daily'] * multiplier) // 100

        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            await db.execute("UPDATE users SET balance = balance + ?, last_daily = ? WHERE user_id = ?", (reward, now, interaction.user.id))
            await db.commit()
            async with db.execute("SELECT balance FROM users WHERE user_id = ?", (interaction.user.id,)) as cursor:
                new_balance = (await cursor.fetchone())[0]

        is_quest_done = await self.update_quest_progress(interaction.user.id, "daily")
        await self.update_quest_progress(interaction.user.id, "earn", amount=reward)

        embed = discord.Embed(title="🎁 Ежедневная награда!", description=f"Вы получили **{reward:,}** {settings['symbol']}!\nБаланс: **{new_balance:,}**", color=discord.Color.green())
        if multiplier > 100:
            embed.add_field(name="Бонусы", value=f"Множитель **x{multiplier/100}**", inline=False)
        if is_admin:
            embed.set_footer(text="Кулдаун отключен.")

        await interaction.response.send_message(embed=embed, ephemeral=(is_inv == 1))

        if is_quest_done:
            quest_embed = discord.Embed(
                title="🎉 Квест выполнен!",
                description="Вы выполнили квест **«Ежедневный»**!\nЗайдите в `/quests`, чтобы забрать награду.",
                color=discord.Color.gold()
            )
            await interaction.followup.send(embed=quest_embed, ephemeral=True)

    @app_commands.command(name="work", description="Поработать и заработать монеты")
    async def work(self, interaction: discord.Interaction):
        settings = await self.get_settings()
        _, _, _, last_work, _, _, boost_until, _, is_inv, personal_boost_mult, beggar_golden_until = await self.get_user(interaction.user.id)

        now = time.time()
        is_admin = interaction.user.guild_permissions.administrator

        beggar_role = next((role for role in interaction.user.roles if "Нищий" in role.name), None)

        if beggar_role:
            cooldown = 60
            base_reward = 125
            job = "попрошайничали на улицах Алатеи"
            emoji = "🥺"
        else:
            cooldown = 3600
            base_reward = settings['work']
            job, emoji = random.choice(WORK_JOBS)

        if not is_admin and (now - last_work < cooldown):
            remaining = int(cooldown - (now - last_work))
            await interaction.response.send_message(f"❌ Вы устали! Отдохните еще **{remaining // 60} мин {remaining % 60} сек**.", ephemeral=True)
            return

        if beggar_role:
            has_donate_golden_boost = now < beggar_golden_until
            golden_chance = BEGGAR_DONATE_GOLDEN_CHANCE if has_donate_golden_boost else BEGGAR_GOLDEN_CHANCE
            is_golden_beggar = random.uniform(0, 100) <= golden_chance
            golden_mult = random.randint(5, 10) if is_golden_beggar else 1
            reward = base_reward * golden_mult

            async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
                await db.execute("BEGIN IMMEDIATE")
                async with db.execute(
                    "SELECT COALESCE(balance, 0), COALESCE(bank_balance, 0) FROM users WHERE user_id = ?",
                    (interaction.user.id,)
                ) as cursor:
                    u_row = await cursor.fetchone()
                    cur_balance, cur_bank = (u_row[0], u_row[1]) if u_row else (0, 0)

                repaid_amount = 0
                if cur_bank < 0 and reward > 0:
                    debt = abs(cur_bank)
                    share = 0.5 if is_golden_beggar else 0.50
                    repaid_amount = min(debt, max(1, int(reward * share)))

                pocket_gain = reward - repaid_amount
                new_balance = cur_balance + pocket_gain
                new_bank = cur_bank + repaid_amount

                await db.execute(
                    "UPDATE users SET balance = ?, bank_balance = ?, last_work = ? WHERE user_id = ?",
                    (new_balance, new_bank, now, interaction.user.id)
                )
                await db.commit()

            is_quest_done = await self.update_quest_progress(interaction.user.id, "work")
            await self.update_quest_progress(interaction.user.id, "earn", amount=reward)

            if is_golden_beggar:
                desc = (
                    f"Императоры заметили вашу нищую жизнь и решили вам дать подаяние в размере **{reward:,}** {settings['symbol']} *(x{golden_mult})*!\n\n"
                    f"💰 Карман: **{new_balance:,}** {settings['symbol']}\n"
                    f"🏦 Банк: **{new_bank:,}** {settings['symbol']}"
                )
                if repaid_amount > 0:
                    desc += f"\n📉 Погашено долга в банке: **+{repaid_amount:,}** {settings['symbol']}"
                embed = discord.Embed(
                    title="👑 Милость Императоров!",
                    description=desc,
                    color=discord.Color.gold()
                )
            else:
                desc = (
                    f"Вы {job} {emoji} и получили **{reward:,}** {settings['symbol']}.\n\n"
                    f"💰 Карман: **{new_balance:,}** {settings['symbol']}\n"
                    f"🏦 Банк: **{new_bank:,}** {settings['symbol']}"
                )
                if repaid_amount > 0:
                    desc += f"\n📉 Погашено долга в банке: **+{repaid_amount:,}** {settings['symbol']}"
                embed = discord.Embed(
                    title="🥺 Подаяние",
                    description=desc,
                    color=discord.Color.dark_grey()
                )

            footer_parts = ["Роль Нищий: кулдаун 1 минута, долг в банке до -1,000,000."]
            if has_donate_golden_boost:
                footer_parts.append(f"Шанс золотой смены: {golden_chance:g}%.")
            embed.set_footer(text=" ".join(footer_parts))
            await interaction.response.send_message(embed=embed, ephemeral=(is_inv == 1))

            if is_quest_done:
                quest_embed = discord.Embed(
                    title="🎉 Квест выполнен!",
                    description="Вы выполнили квест **«Работяга»**!\nЗайдите в `/quests`, чтобы забрать награду.",
                    color=discord.Color.gold()
                )
                await interaction.followup.send(embed=quest_embed, ephemeral=True)
            return

        if random.randint(1, 20) == 1:
            fail_msg = random.choice(WORK_FAILS)
            async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
                await db.execute("UPDATE users SET last_work = ? WHERE user_id = ?", (now, interaction.user.id))
                await db.commit()
            embed = discord.Embed(title="💼 Неудачная смена...", description=fail_msg, color=discord.Color.dark_red())
            await interaction.response.send_message(embed=embed, ephemeral=(is_inv == 1))
            return

        multiplier = await self.get_multiplier(interaction.user, boost_until, settings['boost_mult'], personal_boost_mult)

        min_p = settings['min_p']
        max_p = settings['max_p']
        reward = int(base_reward * (random.uniform(min_p, max_p) / 100.0))

        is_lucky = random.randint(1, 100) <= settings['lucky']
        if is_lucky:
            reward *= settings['mult']

        reward = (reward * multiplier) // 100

        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            await db.execute("UPDATE users SET balance = balance + ?, last_work = ? WHERE user_id = ?", (reward, now, interaction.user.id))
            await db.commit()
            async with db.execute("SELECT balance FROM users WHERE user_id = ?", (interaction.user.id,)) as cursor:
                new_balance = (await cursor.fetchone())[0]

        is_quest_done = await self.update_quest_progress(interaction.user.id, "work")
        await self.update_quest_progress(interaction.user.id, "earn", amount=reward)

        title = "🌟 ЗОЛОТАЯ СМЕНА!" if is_lucky else "💼 Смена окончена"
        color = discord.Color.gold() if is_lucky else discord.Color.blue()

        embed = discord.Embed(
            title=title,
            description=f"Вы поработали **{job}** {emoji} и заработали **{reward:,}** {settings['symbol']}!\n\n"
                        f"💰 Ваш баланс: **{new_balance:,}** {settings['symbol']}",
            color=color
        )
        if multiplier > 100:
            embed.add_field(name="Бонусы", value=f"Множитель **x{multiplier/100}**", inline=False)
        if is_lucky:
            embed.set_footer(text="Невероятная удача!")
        elif is_admin:
            embed.set_footer(text="Кулдаун отключен.")

        await interaction.response.send_message(embed=embed, ephemeral=(is_inv == 1))

        if is_quest_done:
            quest_embed = discord.Embed(
                title="🎉 Квест выполнен!",
                description="Вы выполнили квест **«Работяга»**!\nЗайдите в `/quests`, чтобы забрать награду.",
                color=discord.Color.gold()
            )
            await interaction.followup.send(embed=quest_embed, ephemeral=True)

    @app_commands.command(name="pay", description="Перевести деньги другому игроку")
    async def pay(self, interaction: discord.Interaction, member: discord.Member, amount: str):
        if member.id == interaction.user.id or member.bot:
            await interaction.response.send_message("❌ Некорректный перевод.", ephemeral=True)
            return

        settings = await self.get_settings()
        symbol = settings['symbol']

        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            async with db.execute("SELECT balance FROM users WHERE user_id = ?", (interaction.user.id,)) as cursor:
                row = await cursor.fetchone()
                sender_balance = row[0] if row else 0

        if amount.lower() in ("all", "все", "всё"):
            transfer_amount = sender_balance
        else:
            try:
                transfer_amount = int(amount)
            except ValueError:
                await interaction.response.send_message("❌ Введи число или слово 'all'.", ephemeral=True)
                return

        if transfer_amount <= 0:
            await interaction.response.send_message("❌ Сумма должна быть больше нуля!", ephemeral=True)
            return

        if transfer_amount > 50000:
            if amount.lower() in ("all", "все", "всё"):
                transfer_amount = 50000
            else:
                await interaction.response.send_message("❌ Максимум 50,000 за раз.", ephemeral=True)
                return

        if sender_balance < transfer_amount:
            await interaction.response.send_message(f"❌ Недостаточно средств! Ваш баланс: **{sender_balance:,}** {symbol}", ephemeral=True)
            return

        commission = int(transfer_amount * 0.02)
        amount_to_receive = transfer_amount - commission

        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            await db.execute("BEGIN IMMEDIATE")
            await db.execute("UPDATE users SET balance = balance - ? WHERE user_id = ?", (transfer_amount, interaction.user.id))

            async with db.execute("SELECT balance FROM users WHERE user_id = ?", (member.id,)) as cursor:
                target_row = await cursor.fetchone()
            if not target_row:
                await db.execute("INSERT INTO users (user_id, balance, bank_balance) VALUES (?, 0, 0)", (member.id,))

            await db.execute("UPDATE users SET balance = balance + ? WHERE user_id = ?", (amount_to_receive, member.id))
            await db.commit()

        embed = discord.Embed(title="💸 Перевод выполнен!", description=f"Вы перевели **{transfer_amount:,}** {symbol} игроку {member.mention}.\nКомиссия: **{commission:,}** {symbol}\nПолучатель получил: **{amount_to_receive:,}** {symbol}", color=discord.Color.green())
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="donate", description="Пожертвовать деньги (личный бафф + вклад в копилку сервера)")
    @app_commands.describe(amount="Сколько монет пожертвовать? (напиши 'all' для всего баланса)")
    async def donate(self, interaction: discord.Interaction, amount: str):
        settings = await self.get_settings()
        symbol = settings['symbol']

        balance, _, _, _, _, _, _, last_donate, is_inv, _, _ = await self.get_user(interaction.user.id)

        now = time.time()
        cooldown = 86400
        if now - last_donate < cooldown:
            remaining = int(cooldown - (now - last_donate))
            await interaction.response.send_message(f"❌ Вы уже делали пожертвование! Следующее доступно через **{remaining // 3600}ч {(remaining % 3600) // 60}м**.", ephemeral=True)
            return

        if amount.lower() in ("all", "все", "всё"):
            donate_amount = balance
        else:
            try:
                donate_amount = int(amount)
            except ValueError:
                await interaction.response.send_message("❌ Введи число или слово 'all'.", ephemeral=True)
                return

        if donate_amount < settings['donate_min']:
            await interaction.response.send_message(f"❌ Минимальная сумма пожертвования для получения баффа — **{settings['donate_min']:,}** {symbol}.", ephemeral=True)
            return

        if balance < donate_amount:
            await interaction.response.send_message(f"❌ Недостаточно средств! Баланс: **{balance:,}** {symbol}", ephemeral=True)
            return

        is_beggar = any("Нищий" in role.name for role in getattr(interaction.user, "roles", []))

        min_amount = settings['donate_min']
        max_amount = settings['donate_max']
        min_mult = settings['boost_min']
        max_mult = settings['boost_mult']

        actual_amount = min(donate_amount, max_amount)

        if max_amount > min_amount:
            percent = (actual_amount - min_amount) / (max_amount - min_amount)
        else:
            percent = 1.0

        final_multiplier = int(min_mult + ((max_mult - min_mult) * percent))

        boost_dur = settings['boost_dur'] * 3600
        new_boost_until = now + boost_dur
        beggar_boost_until = now + (BEGGAR_DONATE_BOOST_HOURS * 3600)

        fund_triggered = False
        fund_cycles_completed = 0
        completed_label = "1.5x"
        completed_hours = 6
        completed_goal = 100_000

        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            await self._ensure_donate_boost_column(db)
            await self._ensure_server_fund(db)
            await db.execute("BEGIN IMMEDIATE")

            if is_beggar:
                await db.execute(
                    """UPDATE users
                       SET balance = balance - ?,
                           donated = donated + ?,
                           beggar_golden_boost_until = ?,
                           last_donate = ?
                       WHERE user_id = ?""",
                    (donate_amount, donate_amount, beggar_boost_until, now, interaction.user.id)
                )
            else:
                await db.execute(
                    """UPDATE users
                       SET balance = balance - ?,
                           donated = donated + ?,
                           donate_boost_until = ?,
                           donate_boost_mult = ?,
                           last_donate = ?
                       WHERE user_id = ?""",
                    (donate_amount, donate_amount, new_boost_until, final_multiplier, now, interaction.user.id)
                )

            async with db.execute(
                """SELECT current_amount, goal_amount, bonus_mult, duration_hours, mult_label, buff_until
                   FROM server_fund WHERE id = 1"""
            ) as f_cursor:
                f_row = await f_cursor.fetchone()
                cur_fund, goal_fund, bonus_mult, dur_hours, cur_label, cur_buff_until = (
                    f_row[0] or 0,
                    f_row[1] or 100_000,
                    f_row[2] or 150,
                    f_row[3] or 6,
                    f_row[4] or "1.5x",
                    float(f_row[5] or 0),
                )

            total_in_fund = cur_fund + donate_amount
            new_buff_until = cur_buff_until
            out_goal = goal_fund
            out_mult = bonus_mult
            out_hours = dur_hours
            out_label = cur_label

            if goal_fund > 0 and total_in_fund >= goal_fund:
                fund_cycles_completed = total_in_fund // goal_fund
                rem_fund = total_in_fund % goal_fund
                fund_triggered = True
                completed_label = cur_label
                completed_hours = dur_hours
                completed_goal = goal_fund

                base_time = max(now, cur_buff_until)
                new_buff_until = base_time + (fund_cycles_completed * dur_hours * 3600)

                next_tier = random.choice(SERVER_FUND_TIERS)
                out_goal = next_tier["goal"]
                out_mult = next_tier["mult"]
                out_hours = next_tier["hours"]
                out_label = next_tier["label"]
                if rem_fund >= out_goal:
                    rem_fund = out_goal - 1
            else:
                rem_fund = total_in_fund

            await db.execute(
                """UPDATE server_fund
                   SET current_amount = ?, goal_amount = ?, bonus_mult = ?, duration_hours = ?, mult_label = ?, buff_until = ?
                   WHERE id = 1""",
                (rem_fund, out_goal, out_mult, out_hours, out_label, new_buff_until)
            )

            await db.commit()

        is_quest_done = await self.update_quest_progress(interaction.user.id, "donate", amount=donate_amount)
        emoji_bar = _emoji_progress_bar(rem_fund, out_goal)

        if is_beggar:
            boost_increase = max(0.0, BEGGAR_DONATE_GOLDEN_CHANCE - BEGGAR_GOLDEN_CHANCE)
            boost_block = (
                f"Множитель наград для роли **Нищий** не выдаётся.\n"
                f"Шанс на золотую смену повышен на **+{boost_increase:g}%** (итого **{BEGGAR_DONATE_GOLDEN_CHANCE:g}%** вместо {BEGGAR_GOLDEN_CHANCE:g}%).\n"
                f"Длительность: **{BEGGAR_DONATE_BOOST_HOURS} часов**."
            )
        else:
            boost_block = (
                f"Вы получили **Благословение Алатеи**!\n"
                f"Множитель наград: **x{final_multiplier/100}**\n"
                f"Длительность: **{settings['boost_dur']} часов**."
            )

        embed = discord.Embed(
            title="❤️ Благодарим за поддержку!",
            description=f"Вы пожертвовали **{donate_amount:,}** {symbol} в фонд Алатеи.\n\n"
                        f"{boost_block}\n\n"
                        f"🏦 Копилка сервера: **{rem_fund:,} / {out_goal:,}** {symbol} *(цель: {out_label} на {out_hours}ч)*\n"
                        f"{emoji_bar}",
            color=discord.Color.magenta()
        )

        await interaction.response.send_message(embed=embed, ephemeral=(is_inv == 1))

        if fund_triggered and interaction.channel:
            total_added_hours = fund_cycles_completed * completed_hours
            next_bar = _emoji_progress_bar(rem_fund, out_goal)
            announce_embed = discord.Embed(
                title="🔥 Серверная копилка наполнена!",
                description=f"{interaction.user.mention} закрыл цель копилки сервера (**{completed_goal:,}** {symbol})!\n\n"
                            f"Весь сервер получает бонус **{completed_label}** на **{total_added_hours}ч**!\n"
                            f"Новая цель: **{out_goal:,}** {symbol} за **{out_label}** на **{out_hours}ч**\n"
                            f"В копилке: **{rem_fund:,} / {out_goal:,}** {symbol}\n"
                            f"{next_bar}",
                color=discord.Color.gold()
            )
            try:
                await interaction.channel.send(embed=announce_embed)
            except Exception:
                pass

        if is_quest_done:
            quest_embed = discord.Embed(
                title="🎉 Квест выполнен!",
                description="Вы выполнили квест **«Меценат»**!\nЗайдите в `/quests`, чтобы забрать награду.",
                color=discord.Color.gold()
            )
            await interaction.followup.send(embed=quest_embed, ephemeral=True)

    @app_commands.command(name="reset_donate_cd", description="Сбросить кулдаун пожертвований (/donate)")
    @app_commands.describe(member="Игрок, которому нужно сбросить КД доната (по умолчанию — вы)")
    async def reset_donate_cd(self, interaction: discord.Interaction, member: discord.Member | None = None):
        if not interaction.user.guild_permissions.administrator:
            await interaction.response.send_message("❌ Эта команда доступна только администраторам.", ephemeral=True)
            return

        target = member or interaction.user

        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            await self._ensure_donate_boost_column(db)
            await db.execute("INSERT OR IGNORE INTO users (user_id, balance, bank_balance) VALUES (?, 0, 0)", (target.id,))
            await db.execute("UPDATE users SET last_donate = 0 WHERE user_id = ?", (target.id,))
            await db.commit()

        await interaction.response.send_message(
            f"✅ Кулдаун `/donate` для {target.mention} сброшен.",
            ephemeral=True
        )

    @app_commands.command(name="fund", description="Посмотреть прогресс общей копилки сервера")
    async def fund(self, interaction: discord.Interaction):
        settings = await self.get_settings()
        fund = await self.get_server_fund()
        symbol = settings["symbol"]
        now = time.time()
        buff_active = now < fund["buff_until"]

        if buff_active:
            rem_sec = int(fund["buff_until"] - now)
            buff_status = f"Активен (**{fund['label']}**), осталось **{rem_sec // 3600}ч {(rem_sec % 3600) // 60}м**"
        else:
            buff_status = "Не активен"

        bar_file = render_fund_bar(
            current=fund["current"],
            goal=fund["goal"],
            mult_label=fund["label"],
            hours=fund["hours"],
            buff_active=buff_active,
        )

        embed = discord.Embed(
            title="🏦 Копилка сервера",
            description=f"Накоплено: **{fund['current']:,} / {fund['goal']:,}** {symbol}\n"
                        f"Награда за закрытие: **{fund['label']}** на **{fund['hours']}ч** для всех\n"
                        f"Статус баффа: {buff_status}",
            color=discord.Color.gold()
        )
        embed.set_image(url="attachment://server_fund.png")
        await interaction.response.send_message(embed=embed, file=bar_file)

    @app_commands.command(name="top_donate", description="Топ игроков, пожертвовавших больше всего")
    async def top_donate(self, interaction: discord.Interaction):
        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            async with db.execute("SELECT currency_symbol FROM settings WHERE id = 1") as cursor:
                row = await cursor.fetchone()
                symbol = row[0] if row else "🪙"
            async with db.execute("SELECT user_id, donated FROM users WHERE donated > 0 ORDER BY donated DESC LIMIT 10") as cursor:
                top_users = await cursor.fetchall()

        if not top_users:
            await interaction.response.send_message("Пока никто не сделал пожертвований.", ephemeral=True)
            return

        embed = discord.Embed(title="❤️ Топ благотворителей", description="Самые щедрые игроки Алатеи:", color=discord.Color.magenta())
        for index, (user_id, donated) in enumerate(top_users):
            member = interaction.guild.get_member(user_id)
            name = member.display_name if member else "Неизвестный игрок"
            medals = ["🥇", "🥈", "🥉"]
            place = medals[index] if index < 3 else f"**{index + 1}.**"
            embed.add_field(name=f"{place} {name}", value=f"> Пожертвовано: **{donated:,}** {symbol}", inline=False)

        await interaction.response.send_message(embed=embed)


async def setup(bot):
    await bot.add_cog(Economy(bot))