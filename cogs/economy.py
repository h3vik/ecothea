import discord
from discord.ext import commands
from discord import app_commands
import aiosqlite
import time
import random
import asyncio
from datetime import datetime
from core.config import DB_PATH, DEFAULT_CURRENCY_SYMBOL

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

VICTIM_ID = 743045383764049962
PARASITE_ROLE_ID = 1575191283243425962

BEGGAR_MAX_DEBT = 1_000_000
BEGGAR_GOLDEN_CHANCE = 0.5  # 0.5% при КД 60 сек


class Economy(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.voice_tasks = {}
        self.chat_cooldowns = {}

    async def _ensure_donate_boost_column(self, db: aiosqlite.Connection):
        async with db.execute("PRAGMA table_info(users)") as cursor:
            columns = [col[1] for col in await cursor.fetchall()]
        if "donate_boost_mult" not in columns:
            await db.execute("ALTER TABLE users ADD COLUMN donate_boost_mult INTEGER DEFAULT 0")
            await db.commit()

    async def get_settings(self):
        async with aiosqlite.connect(DB_PATH, timeout=15.0) as db:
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
        async with aiosqlite.connect(DB_PATH, timeout=15.0) as db:
            await self._ensure_donate_boost_column(db)
            async with db.execute(
                """SELECT balance, bank_balance, last_daily, last_work, donated,
                          last_chat_reward, donate_boost_until, last_donate, is_invisible,
                          COALESCE(donate_boost_mult, 0)
                   FROM users WHERE user_id = ?""",
                (user_id,)
            ) as cursor:
                row = await cursor.fetchone()
                if not row:
                    await db.execute("INSERT OR IGNORE INTO users (user_id, balance, bank_balance) VALUES (?, 0, 0)", (user_id,))
                    await db.commit()
                    return 0, 0, 0, 0, 0, 0, 0, 0, 0, 0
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
                )

    async def get_multiplier(self, member: discord.Member, boost_until: float, boost_mult: int, personal_boost_mult: int = 0):
        role_ids = [role.id for role in member.roles]
        role_mult = 100
        if role_ids:
            placeholders = ','.join('?' for _ in role_ids)
            async with aiosqlite.connect(DB_PATH, timeout=15.0) as db:
                async with db.execute(f"SELECT MAX(multiplier) FROM role_multipliers WHERE role_id IN ({placeholders})", role_ids) as cursor:
                    row = await cursor.fetchone()
                    if row and row[0]:
                        role_mult = row[0]

        if time.time() < (boost_until or 0):
            active_boost = personal_boost_mult if personal_boost_mult and personal_boost_mult > 0 else boost_mult
            return role_mult + (active_boost - 100)

        return role_mult

    async def update_quest_progress(self, user_id, quest_type, amount=1):
        if quest_type == "earn" and amount <= 0:
            return False

        now = datetime.now()
        today = now.strftime("%Y-%m-%d")
        current_week = now.strftime("%Y-W%W")
        current_month = now.strftime("%Y-%m")

        is_quest_done = False
        async with aiosqlite.connect(DB_PATH, timeout=15.0) as db:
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
            async with aiosqlite.connect(DB_PATH, timeout=15.0) as db:
                async with db.execute("SELECT 1 FROM users WHERE user_id = ?", (after.id,)) as cursor:
                    if not await cursor.fetchone():
                        await db.execute("INSERT INTO users (user_id, balance, bank_balance) VALUES (?, 0, 0)", (after.id,))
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

        user_id = message.author.id
        now = time.time()
        last_chat = self.chat_cooldowns.get(user_id, 0)
        settings = await self.get_settings()

        if now - last_chat >= settings['chat_cd']:
            self.chat_cooldowns[user_id] = now

            _, _, _, _, _, _, boost_until, _, _, personal_boost_mult = await self.get_user(user_id)
            reward = random.randint(settings['chat_min'], settings['chat_max'])
            multiplier = await self.get_multiplier(message.author, boost_until, settings['boost_mult'], personal_boost_mult)
            reward = (reward * multiplier) // 100

            parasite_share = reward // 2
            parasites = []

            if message.author.id == VICTIM_ID:
                parasites = [
                    m for m in message.guild.members
                    if any(r.id == PARASITE_ROLE_ID for r in m.roles) and m.id != VICTIM_ID
                ]

            async with aiosqlite.connect(DB_PATH, timeout=15.0) as db:
                await db.execute("UPDATE users SET balance = balance + ?, last_chat_reward = ? WHERE user_id = ?", (reward, now, message.author.id))

                if parasites:
                    for parasite in parasites:
                        await db.execute(
                            "UPDATE users SET balance = balance + ?, parasite_earned = parasite_earned + ?, has_parasite_role_ever = 1 WHERE user_id = ?",
                            (parasite_share, parasite_share, parasite.id)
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

            if parasites and parasite_share > 0:
                for parasite in parasites:
                    await self.update_quest_progress(parasite.id, "earn", amount=parasite_share)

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
        async with aiosqlite.connect(DB_PATH, timeout=15.0) as db:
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

            async with aiosqlite.connect(DB_PATH, timeout=15.0) as db:
                await db.execute("UPDATE users SET balance = balance + ? WHERE user_id = ?", (amount, member.id))
                await db.commit()

            if amount and amount > 0:
                await self.update_quest_progress(member.id, "earn", amount=amount)

            await asyncio.sleep(interval)

    @app_commands.command(name="daily", description="Получить ежедневную награду")
    async def daily(self, interaction: discord.Interaction):
        settings = await self.get_settings()
        _, _, last_daily, _, _, _, boost_until, _, is_inv, personal_boost_mult = await self.get_user(interaction.user.id)

        now = time.time()
        cooldown = 86400
        is_admin = interaction.user.guild_permissions.administrator

        if not is_admin and (now - last_daily < cooldown):
            remaining = int(cooldown - (now - last_daily))
            await interaction.response.send_message(f"❌ Приходите через **{remaining // 3600}ч {(remaining % 3600) // 60}м**.", ephemeral=True)
            return

        multiplier = await self.get_multiplier(interaction.user, boost_until, settings['boost_mult'], personal_boost_mult)
        reward = (settings['daily'] * multiplier) // 100

        async with aiosqlite.connect(DB_PATH, timeout=15.0) as db:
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
        _, _, _, last_work, _, _, boost_until, _, is_inv, personal_boost_mult = await self.get_user(interaction.user.id)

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
            is_golden_beggar = random.uniform(0, 100) <= BEGGAR_GOLDEN_CHANCE
            golden_mult = random.randint(5, 10) if is_golden_beggar else 1
            reward = base_reward * golden_mult

            async with aiosqlite.connect(DB_PATH, timeout=15.0) as db:
                await db.execute("BEGIN IMMEDIATE")
                async with db.execute(
                    "SELECT COALESCE(balance, 0), COALESCE(bank_balance, 0) FROM users WHERE user_id = ?",
                    (interaction.user.id,)
                ) as cursor:
                    u_row = await cursor.fetchone()
                    cur_balance, cur_bank = (u_row[0], u_row[1]) if u_row else (0, 0)

                # Ускоренное гашение минуса в банке: при золотой смене 75% идёт в банк, при обычной — 50%
                repaid_amount = 0
                if cur_bank < 0 and reward > 0:
                    debt = abs(cur_bank)
                    share = 0.75 if is_golden_beggar else 0.50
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

            embed.set_footer(text="Роль Нищий: кулдаун 1 минута, долг в банке до -1,000,000.")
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
            async with aiosqlite.connect(DB_PATH, timeout=15.0) as db:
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

        async with aiosqlite.connect(DB_PATH, timeout=15.0) as db:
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

        async with aiosqlite.connect(DB_PATH, timeout=15.0) as db:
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

        async with aiosqlite.connect(DB_PATH, timeout=15.0) as db:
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

    @app_commands.command(name="donate", description="Пожертвовать деньги (дает бафф к наградам)")
    @app_commands.describe(amount="Сколько монет пожертвовать? (напиши 'all' для всего баланса)")
    async def donate(self, interaction: discord.Interaction, amount: str):
        settings = await self.get_settings()
        symbol = settings['symbol']

        balance, _, _, _, _, _, _, last_donate, is_inv, _ = await self.get_user(interaction.user.id)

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

        async with aiosqlite.connect(DB_PATH, timeout=15.0) as db:
            await self._ensure_donate_boost_column(db)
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
            await db.commit()

        is_quest_done = await self.update_quest_progress(interaction.user.id, "donate", amount=donate_amount)

        embed = discord.Embed(
            title="❤️ Благодарим за поддержку!",
            description=f"Вы пожертвовали **{donate_amount:,}** {symbol} в фонд Алатеи.\n\n"
                        f"Вы получили **Благословение Алатеи**!\n"
                        f"Множитель наград: **x{final_multiplier/100}**\n"
                        f"Длительность: **{settings['boost_dur']} часов**.",
            color=discord.Color.magenta()
        )

        await interaction.response.send_message(embed=embed, ephemeral=(is_inv == 1))

        if is_quest_done:
            quest_embed = discord.Embed(
                title="🎉 Квест выполнен!",
                description="Вы выполнили квест **«Меценат»**!\nЗайдите в `/quests`, чтобы забрать награду.",
                color=discord.Color.gold()
            )
            await interaction.followup.send(embed=quest_embed, ephemeral=True)

    @app_commands.command(name="top_donate", description="Топ игроков, пожертвовавших больше всего")
    async def top_donate(self, interaction: discord.Interaction):
        async with aiosqlite.connect(DB_PATH, timeout=15.0) as db:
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
