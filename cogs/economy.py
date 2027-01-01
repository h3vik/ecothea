from core import pirate
from ui.pirate import announce
from core import specs
from core.quest_service import advance
from core.season import VIP, COIN, event, bonus, EVENTS
from core import economy3 as eco
from core.quest_guild import BOOST
import discord
from discord.ext import commands,tasks
from discord import app_commands
import aiosqlite
import time
import random
import asyncio
import io
from datetime import datetime, timedelta
from types import SimpleNamespace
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
BEGGAR_GOLDEN_CHANCE = 1.0
BEGGAR_DONATE_GOLDEN_CHANCE = 3.0
BEGGAR_DONATE_BOOST_HOURS = 6

SERVER_FUND_TIERS = [
    {"goal": 50_000, "mult": 133, "hours": 4, "label": "1.33x"},
    {"goal": 100_000, "mult": 150, "hours": 6, "label": "1.5x"},
    {"goal": 150_000, "mult": 167, "hours": 8, "label": "1.67x"},
]

BASE_DIR = Path(__file__).resolve().parent.parent
ASSETS_DIR = BASE_DIR / "assets"


def _emoji_progress_bar(
    current: int, goal: int, blocks: int = 10, fill_emoji: str = "🟨", empty_emoji: str = "⬜"
) -> str:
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
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
        if bold
        else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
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

    d.text(
        (36, 32),
        f"Копилка сервера: {current:,} / {goal:,}".replace(",", " "),
        font=title_font,
        fill="#f3f4f6",
        anchor="lt",
    )
    status_text = f"Действует {mult_label}" if buff_active else f"Цель: {mult_label} на {hours}ч"
    status_color = "#fbbf24" if buff_active else "#a5b4fc"
    d.text((w - 36, 35), status_text, font=meta_font, fill=status_color, anchor="rt")

    bar_x1, bar_y1 = 36, 78
    bar_x2, bar_y2 = w - 36, 118
    d.rounded_rectangle(
        (bar_x1, bar_y1, bar_x2, bar_y2), radius=16, fill="#14151c", outline="#323548", width=2
    )

    fill_w = int((bar_x2 - bar_x1) * ratio)
    if fill_w > 0:
        fill_color = "#f59e0b" if buff_active else "#6366f1"
        d.rounded_rectangle(
            (bar_x1, bar_y1, max(bar_x1 + 24, bar_x1 + fill_w), bar_y2), radius=16, fill=fill_color
        )

    d.text(
        ((bar_x1 + bar_x2) // 2, (bar_y1 + bar_y2) // 2),
        f"{pct}%",
        font=pct_font,
        fill="#ffffff",
        anchor="mm",
    )

    rem = max(0, goal - current)
    d.text(
        (36, 130), f"Осталось собрать: {rem:,}".replace(",", " "), font=meta_font, fill="#9ca3af", anchor="lt"
    )

    buf = io.BytesIO()
    im.save(buf, format="PNG")
    buf.seek(0)
    return discord.File(buf, filename="server_fund.png")


async def contribute_fund(db, amount, now):
    row = await eco.row(
        db,
        "SELECT current_amount,goal_amount,bonus_mult,duration_hours,mult_label,buff_until FROM server_fund WHERE id=1",
    )
    if not row:
        raise RuntimeError("Копилка не настроена")
    current, goal, mult, hours, label, expires = row
    old = (label, hours, goal)
    current += amount
    cycles = 0
    while current >= goal > 0:
        current -= goal
        expires = max(expires or 0, now) + hours * 3600
        cycles += 1
        await db.execute("INSERT OR REPLACE INTO earned_buff(id,mult) VALUES (1,?)", (mult,))
        tier = random.choice(SERVER_FUND_TIERS)
        goal, mult, hours, label = (tier[k] for k in ("goal", "mult", "hours", "label"))
    await db.execute(
        """UPDATE server_fund SET current_amount=?,goal_amount=?,bonus_mult=?,duration_hours=?,mult_label=?,buff_until=? WHERE id=1""",
        (current, goal, mult, hours, label, expires),
    )
    return current, goal, hours, label, cycles, *old


WORK_JOBS.extend(
    [
        ("смотрителем маяка", "⚓"),
        ("флористом на набережной", "🌷"),
        ("бариста в ночной кофейне", "☕"),
        ("диспетчером воздушной почты", "✉️"),
        ("механиком на картодроме", "🏁"),
        ("звукооператором на концерте", "🎚️"),
        ("пекарем в утреннюю смену", "🥐"),
        ("садовником в оранжерее", "🌿"),
        ("экскурсоводом в обсерватории", "🔭"),
        ("кинологом на вокзале", "🐕"),
        ("гидом в ледяных пещерах", "🧊"),
        ("реставратором картин", "🎨"),
    ]
)
WORK_FAILS.extend(
    [
        "Из-за шторма порт закрыли. Сегодня смена без оплаты.",
        "В кофейне отключили воду. Смену отменили.",
        "Заказчик перенёс съёмку. Оплаты за смену нет.",
    ]
)
STORIES = [
    ("На складе перепутали две накладные. Курьер уже на пороге.", "Проверить коробки", "Позвонить клиенту"),
    (
        "В кофейне закончился фирменный сироп. Постоянный гость ждёт заказ.",
        "Смешать новый",
        "Предложить десерт",
    ),
    ("Ночью маяк погас. На горизонте виден корабль.", "Включить резерв", "Подать сигнал"),
    ("За минуту до концерта пропал звук в зале.", "Сменить кабель", "Перезапустить пульт"),
    ("У причала нашли запертый сундук без бирки.", "Искать владельца", "Позвать капитана"),
    (
        "В оранжерее зацвёл редкий кактус. Питомник готов заплатить за снимок.",
        "Снять самому",
        "Вызвать фотографа",
    ),
    ("К концу смены осталось несколько противней круассанов.", "Открыть киоск", "Предложить кафе"),
    ("Праздничный поезд задерживается, а туристы ждут экскурсию.", "Сменить маршрут", "Заказать автобус"),
]


def shift_kind(roll, gold):
    # One roll: guaranteed disjoint probabilities, in basis points.
    if roll <= 500:
        return "fail"
    if roll <= 550:
        return "diamond"
    if roll <= 1550:
        return "story"
    if roll <= 2550:
        return "rare"
    if roll <= 2550 + 100 * gold:
        return "gold"
    return "normal"


async def pay_shift(db, uid, member, reward, boost, gold=False):
    if reward:
        await db.execute(
            "UPDATE users SET eco_source='work',balance=balance+? WHERE user_id=?", (reward, uid)
        )
    notify = await advance(
        db,
        uid,
        "work",
        member=member,
        source="work",
        earn=reward,
        extra={"work_lucky": int(gold), "work_boost": int(bool(reward) and boost > 100)},
    )
    (balance,) = await eco.row(db, "SELECT balance FROM users WHERE user_id=?", uid)
    return balance, notify


async def settle_shift(db, uid, stamp, member, risk):
    await db.execute("BEGIN IMMEDIATE")
    row = await eco.row(db, "SELECT base,boost,expires FROM work_choices WHERE uid=? AND stamp=?", uid, stamp)
    if not row:
        await db.rollback()
        return
    base, boost, expires = row
    gamble=boost<0
    boost=abs(boost)
    factor=1
    if risk and time.time()<expires:
        factor=(2 if random.random()<0.45 else 0) if gamble else (2.5 if random.random()<0.25 else 0.5)
    reward = int(base * factor)
    k=await specs.active(db,uid,member)
    if k:await specs.stat(db,uid,k,amount=reward)
    await db.execute("DELETE FROM work_choices WHERE uid=? AND stamp=?", (uid, stamp))
    balance, notify = await pay_shift(db, uid, member, reward, boost)
    await db.commit()
    return factor, reward, balance, notify


def shift_card(title, color, desc, stamp, notify=False, admin=False, cooldown=3600):
    if notify:
        desc += "\n🎉 Заберите награду в `/quests`."
    desc += "\n\nНовая смена доступна." if admin or stamp+cooldown<=time.time() else f"\n\n🕒 Следующая смена <t:{int(stamp + cooldown)}:R>."
    return discord.Embed(title=title, description=desc, color=color)


class ShiftView(discord.ui.View):
    def __init__(self, origin, stamp, story, admin, gamble=False, next_stamp=None):
        self.next_stamp=next_stamp if next_stamp is not None else stamp
        super().__init__(timeout=45)
        self.origin, self.stamp, self.admin = origin, stamp, admin
        for i, label in enumerate(("Рискнуть", "Забрать") if gamble else (*story[1:], "Игнорировать")):
            button = discord.ui.Button(
                label=label, style=discord.ButtonStyle.primary if i < (1 if gamble else 2) else discord.ButtonStyle.secondary
            )

            async def choose(interaction, risk=i < (1 if gamble else 2)):
                await interaction.response.defer()
                await self.finish(risk)

            button.callback = choose
            self.add_item(button)

    async def interaction_check(self, interaction):
        if interaction.user.id == self.origin.user.id:
            return True
        await interaction.response.send_message("Это чужая смена.", ephemeral=True)
        return False

    async def finish(self, risk):
        member = self.origin.user
        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            result = await settle_shift(db, member.id, self.stamp, member, risk)
        self.stop()
        if result is None:
            return
        factor, reward, balance, notify = result
        title = {0:"Ставка не сыграла",2:"Вы удвоили награду!",1: "💼 Смена без риска", 2.5: "✨ Риск оправдался", 0.5: "🛠️ Заказ пришлось переделать"}[
            factor
        ]
        embed = shift_card(
            title,
            0x42BCA5 if factor >= 1 else 0xD88258,
            f"За смену **{reward:,}** {COIN} · ×{factor:g}\nБаланс **{balance:,}** {COIN}",
            self.next_stamp,
            notify,
            self.admin,
        )
        try:
            await self.origin.edit_original_response(embed=embed, view=None)
        except discord.HTTPException:
            pass

    async def on_timeout(self):
        await self.finish(False)


class Economy(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.voice_tasks = {}
        self.voice_since = {}
        self.voice_slots = asyncio.Semaphore(4)
        self.voice_config_lock = asyncio.Lock()
        self.voice_config = None
        self.voice_refresh = 0
        self.chat_cooldowns = {}
        self.chat_config = None
        self.chat_refresh = 0.0
        self.chat_config_lock = asyncio.Lock()

    @tasks.loop(seconds=60)
    async def deadlines(self):
        try:
            async with aiosqlite.connect(DB_PATH,timeout=DB_TIMEOUT) as db:
                if await eco.row(db,"SELECT 1 FROM curses WHERE due<=? LIMIT 1",time.time()):
                    await db.execute("BEGIN IMMEDIATE")
                    await specs.expire(db,time.time())
                    await db.commit()
        except aiosqlite.Error:
            import logging
            logging.exception("Ошибка обновления испытаний")
    async def cog_load(self):
        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            await parasite_manager.ensure_schema(db)
            await self._ensure_server_fund(db)
            await db.commit()
            # Views do not survive restart. Settle interrupted shifts without risk.
            for uid, stamp, gid in await db.execute_fetchall("SELECT uid,stamp,guild FROM work_choices"):
                member = SimpleNamespace(guild=SimpleNamespace(id=gid), roles=[]) if gid else None
                await settle_shift(db, uid, stamp, member, False)
        if self.bot is not None:self.deadlines.start()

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
            (tier["goal"], tier["mult"], tier["hours"], tier["label"]),
        )
        await db.commit()

    async def get_server_fund(self):
        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            async with db.execute(
                """SELECT current_amount, goal_amount, bonus_mult, duration_hours, mult_label, buff_until,
                   coalesce((SELECT mult FROM earned_buff WHERE id=1),bonus_mult) FROM server_fund WHERE id = 1"""
            ) as cursor:
                row = await cursor.fetchone()
                if row:
                    return {
                        "current": row[0] or 0,
                        "goal": row[1] or 100_000,
                        "mult": row[2] or 150,
                        "hours": row[3] or 6,
                        "label": row[4] or f"{(row[2] or 150) / 100:g}x",
                        "buff_until": float(row[5] or 0),
                        "active_label": f"×{row[6] / 100:g}",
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
                        "name": row[0],
                        "symbol": row[1],
                        "daily": row[2],
                        "work": row[3],
                        "min_p": row[4],
                        "max_p": row[5],
                        "lucky": row[6],
                        "mult": row[7],
                        "chat_min": row[8],
                        "chat_max": row[9],
                        "chat_cd": row[10],
                        "boost_mult": row[11],
                        "boost_dur": row[12],
                        "donate_min": row[13],
                        "donate_max": row[14],
                        "boost_min": row[15],
                        "chat_case_chance": row[16],
                        "chat_case_id": row[17],
                    }
                return {
                    "name": "Ала-коины",
                    "symbol": DEFAULT_CURRENCY_SYMBOL,
                    "daily": 500,
                    "work": 150,
                    "min_p": 80,
                    "max_p": 120,
                    "lucky": 5,
                    "mult": 3,
                    "chat_min": 250,
                    "chat_max": 350,
                    "chat_cd": 60,
                    "boost_mult": 200,
                    "boost_dur": 24,
                    "donate_min": 1000,
                    "donate_max": 100000,
                    "boost_min": 150,
                    "chat_case_chance": 2.0,
                    "chat_case_id": None,
                }

    async def get_user(self, user_id):
        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            async with db.execute(
                """SELECT balance, bank_balance, last_daily, last_work, donated,
                          last_chat_reward, donate_boost_until, last_donate, is_invisible,
                          COALESCE(donate_boost_mult, 0), COALESCE(beggar_golden_boost_until, 0)
                   FROM users WHERE user_id = ?""",
                (user_id,),
            ) as cursor:
                row = await cursor.fetchone()
                if not row:
                    await db.execute(
                        "INSERT OR IGNORE INTO users (user_id, balance, bank_balance) VALUES (?, 0, 0)",
                        (user_id,),
                    )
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

    async def get_multiplier(
        self, member: discord.Member, boost_until: float, boost_mult: int, personal_boost_mult: int = 0
    ):
        role_ids = [role.id for role in member.roles]
        placeholders = ",".join("?" for _ in role_ids) or "NULL"
        now = time.time()
        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            total_mult, case_mult, fund_mult, group_buff = (
                await db.execute_fetchall(
                    f"""
                SELECT (SELECT MAX(multiplier) FROM role_multipliers WHERE role_id IN ({placeholders})),
                       (SELECT MAX(mult) FROM case_boosts WHERE user_id=? AND expires>?),
                       (SELECT coalesce((SELECT mult FROM earned_buff WHERE id=1),bonus_mult) FROM server_fund WHERE id=1 AND buff_until>?),
                       EXISTS(SELECT 1 FROM quest_goals WHERE guild=? AND boost_until>?)
            """,
                    (*role_ids, member.id, now, now, getattr(getattr(member, "guild", None), "id", 0), now),
                )
            )[0]
        total_mult = max(total_mult or 100, 120 if VIP in role_ids else 100)
        if not any("Нищий" in role.name for role in member.roles):
            active_boost = 100
            if now < (boost_until or 0):
                active_boost = (
                    personal_boost_mult if personal_boost_mult and personal_boost_mult > 0 else boost_mult
                )
            total_mult += max(active_boost, case_mult or active_boost) - 100
        if fund_mult:
            total_mult += fund_mult - 100
        return total_mult + (BOOST if group_buff else 0)

    @commands.Cog.listener()
    async def on_member_update(self, before: discord.Member, after: discord.Member):
        if before.roles == after.roles:
            return

        had_role = any(r.id == PARASITE_ROLE_ID for r in before.roles)
        has_role = any(r.id == PARASITE_ROLE_ID for r in after.roles)

        if had_role and not has_role:
            parasite_manager.forget_holders()
        if not had_role and has_role:
            async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
                await self._ensure_donate_boost_column(db)
                await parasite_manager.mark_owner_ready(db, after.id)
                await db.execute(
                    "INSERT OR IGNORE INTO users (user_id, balance, bank_balance) VALUES (?, 0, 0)",
                    (after.id,),
                )
                await db.execute("UPDATE users SET has_parasite_role_ever = 1 WHERE user_id = ?", (after.id,))
                await db.commit()

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.author.bot or not message.guild:
            return
        if message.content.startswith(("/bot ", "/", "!")):
            return
        if len(message.content.strip()) < 2:
            return
        if (discord.utils.utcnow() - message.author.created_at).total_seconds() < 300:
            return

        await parasite_manager.record_chat_message(message.author.id)

        # Проверяем пару владелец–цель независимо от кулдауна оплаты чата.
        chat_payouts = await parasite_manager.collect_payouts(
            guild=message.guild,
            source_user_id=message.author.id,
            base_reward=0,
            source_type="chat",
        )

        if chat_payouts:
            async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
                await parasite_manager.ensure_schema(db)
                await db.execute("BEGIN IMMEDIATE")
                for owner_id, share in chat_payouts:
                    share = await eco.parasite(
                        db, owner_id, message.author.id, bonus("parasite", share), False, datetime.now()
                    )
                    if not share:
                        continue
                    await parasite_manager.record_victim_theft(db, owner_id, message.author.id, share, "chat")
                    await db.execute(
                        "INSERT OR IGNORE INTO users (user_id, balance, bank_balance) VALUES (?, 0, 0)",
                        (owner_id,),
                    )
                    await db.execute(
                        """UPDATE users
                           SET eco_source='parasite', balance = COALESCE(balance, 0) + ?,
                               parasite_earned = COALESCE(parasite_earned, 0) + ?,
                               has_parasite_role_ever = 1
                           WHERE user_id = ?""",
                        (share, share, owner_id),
                    )
                    await advance(
                        db,
                        owner_id,
                        "earn",
                        share,
                        member=message.guild.get_member(owner_id),
                        source="parasite",
                        extra={"parasite_income": share},
                    )
                await db.commit()

        user_id = message.author.id
        now = time.time()
        last_chat = self.chat_cooldowns.get(user_id, 0)
        async with self.chat_config_lock:
            if time.monotonic() >= self.chat_refresh:
                self.chat_config = await self.get_settings()
                self.chat_refresh = time.monotonic() + 15
            settings = self.chat_config

        if now - last_chat >= settings["chat_cd"]:
            _, _, _, _, _, _, boost_until, _, _, personal_boost_mult, _ = await self.get_user(user_id)
            reward = random.randint(settings["chat_min"], settings["chat_max"])
            multiplier = await self.get_multiplier(
                message.author, boost_until, settings["boost_mult"], personal_boost_mult
            )
            reward = (reward * multiplier) // 100

            async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
                await db.execute("BEGIN IMMEDIATE")
                rate = await eco.paid_chat(db, user_id, datetime.fromtimestamp(now))
                reward = bonus("chat", reward * rate // 100)
                result = await db.execute(
                    """UPDATE users SET eco_source='chat' ,balance=COALESCE(balance,0)+?, last_chat_reward=?
                       WHERE user_id=? AND COALESCE(last_chat_reward,0)<=?""",
                    (reward, now, user_id, now - settings["chat_cd"]),
                )
                if not result.rowcount:
                    await db.rollback()
                    self.chat_cooldowns.pop(user_id, None)
                    return
                await advance(
                    db,
                    user_id,
                    "earn",
                    reward,
                    member=message.author,
                    source="chat",
                    extra={"chat_income": reward, "chat_paid": 1},
                )
                self.chat_cooldowns[user_id] = now
                if settings["chat_case_id"] and settings["chat_case_chance"] > 0:
                    if random.random() * 100 < min(
                        100, (settings["chat_case_chance"]+(0.5 if await specs.active(db,user_id,message.author)=="luck" else 0)) * (2 if event() == "active" else 1)
                    ):
                        await db.execute(
                            """INSERT OR IGNORE INTO shop_items(name,price)
                            SELECT 'Кейс: ' || id,0 FROM cases WHERE id=? AND req_key_id IS NOT NULL""",
                            (settings["chat_case_id"],),
                        )
                        async with db.execute(
                            "SELECT s.id,c.name FROM shop_items s JOIN cases c ON s.name='Кейс: ' || c.id WHERE c.id=? AND c.req_key_id>0 AND EXISTS(SELECT 1 FROM shop_items WHERE id=c.req_key_id AND is_key=1) AND EXISTS(SELECT 1 FROM case_items WHERE case_id=c.id AND weight>0)",
                            (settings["chat_case_id"],),
                        ) as cursor:
                            case_item = await cursor.fetchone()

                        if case_item:
                            await db.execute(
                                "INSERT INTO inventory (user_id, item_id) VALUES (?, ?)",
                                (message.author.id, case_item[0]),
                            )
                            await db.commit()

                            embed = discord.Embed(
                                title=f"🎁 {case_item[1]}",
                                description="Кейс уже в `/inventory`. Купите ключ в `/shop` и откройте кейс через `/cases`.",
                                color=discord.Color.gold(),
                            )
                            try:
                                await message.channel.send(
                                    content=f"{message.author.mention}, вам выпал кейс!",
                                    embed=embed,
                                    delete_after=20,
                                )
                            except discord.HTTPException:
                                pass

                await db.commit()

    def _track_voice(self, channel):
        if not channel:
            return
        now = time.monotonic()
        active = [
            m
            for m in channel.members
            if not m.bot
            and m.voice
            and not (
                m.voice.self_deaf or m.voice.self_mute or m.voice.deaf or m.voice.mute or m.voice.suppress
            )
            and channel != channel.guild.afk_channel
        ]
        for m in channel.members:
            if m.bot:
                continue
            key = (channel.guild.id, m.id)
            if m not in active or len(active) < 2:
                self.voice_since.pop(key, None)
                continue
            prev = self.voice_since.get(key, (now, None, None))
            self.voice_since[key] = (
                prev[0],
                (prev[1] or now) if len(active) >= 4 else None,
                (prev[2] or now) if len(active) >= 6 else None,
            )
            if key not in self.voice_tasks or self.voice_tasks[key].done():
                self.voice_tasks[key] = asyncio.create_task(self.voice_reward_task(m, channel))

    @commands.Cog.listener()
    async def on_ready(self):
        for guild in self.bot.guilds:
            for channel in guild.voice_channels:
                if channel.members:
                    self._track_voice(channel)

    def cog_unload(self):
        self.deadlines.cancel()
        for task in self.voice_tasks.values():
            task.cancel()

    @commands.Cog.listener()
    async def on_voice_state_update(self, member, before, after):
        if member.bot:
            return
        if before.channel != after.channel:
            key = (member.guild.id, member.id)
            task = self.voice_tasks.pop(key, None)
            if task:
                task.cancel()
            self.voice_since.pop(key, None)
            self._track_voice(before.channel)
        self._track_voice(after.channel)

    async def voice_settings(self):
        # Reconnects or a large channel move should issue just one settings query.
        async with self.voice_config_lock:
            if self.voice_config is None or time.monotonic() >= self.voice_refresh:
                async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
                    rows = await db.execute_fetchall(
                        "SELECT voice_reward_amount, voice_reward_interval FROM settings WHERE id=1"
                    )
                amount, interval = rows[0] if rows else (300, 600)
                self.voice_config = (amount, max(1, interval))
                self.voice_refresh = time.monotonic() + 60
            return self.voice_config

    async def voice_reward_task(self, member, channel):
        key = (member.guild.id, member.id)
        while True:
            amount, interval = await self.voice_settings()
            started = time.monotonic()
            await asyncio.sleep(interval)
            if member.voice is None or member.voice.channel != channel:
                return
            since, group_since, six_since = self.voice_since.get(key, (None, None, None))
            if since is None or since > started:
                continue

            async with self.voice_slots:
                if six_since is not None and six_since <= started:
                    amount = amount * 140 // 100
                elif group_since is not None and group_since <= started:
                    amount = amount * 120 // 100
                await self._pay_voice(
                    member, channel, amount, interval, group_since is not None and group_since <= started
                )

    async def _pay_voice(self, member, channel, amount, interval, group_active):
        amount = bonus("voice", amount)
        voice_payouts = await parasite_manager.collect_payouts(
            guild=channel.guild,
            source_user_id=member.id,
            base_reward=amount,
            source_type="voice",
        )

        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            await parasite_manager.ensure_schema(db)
            await db.execute("INSERT OR IGNORE INTO users(user_id) VALUES(?)", (member.id,))
            await db.execute(
                "UPDATE users SET eco_source='voice',balance = COALESCE(balance, 0) + ? WHERE user_id = ?",
                (amount, member.id),
            )
            for owner_id, share in voice_payouts:
                share = await eco.parasite(
                    db, owner_id, member.id, bonus("parasite", share), True, datetime.now()
                )
                if not share:
                    continue
                await parasite_manager.record_victim_theft(db, owner_id, member.id, share, "voice")
                await db.execute(
                    "INSERT OR IGNORE INTO users (user_id, balance, bank_balance) VALUES (?, 0, 0)",
                    (owner_id,),
                )
                await db.execute(
                    """UPDATE users
                       SET eco_source='parasite', balance = COALESCE(balance, 0) + ?,
                           parasite_earned = COALESCE(parasite_earned, 0) + ?,
                           has_parasite_role_ever = 1
                       WHERE user_id = ?""",
                    (share, share, owner_id),
                )
                await advance(
                    db,
                    owner_id,
                    "earn",
                    share,
                    member=channel.guild.get_member(owner_id),
                    source="parasite",
                    extra={"parasite_income": share},
                )
            await advance(
                db,
                member.id,
                "voice_minutes",
                interval // 60,
                earn=amount,
                member=member,
                source="voice",
                extra={
                    "voice_income": amount,
                    "voice_seconds": interval,
                    "group_seconds": interval if group_active else 0,
                },
            )
            await db.commit()

    @app_commands.command(name="daily", description="Получить ежедневную награду")
    async def daily(self, interaction: discord.Interaction):
        settings = await self.get_settings()
        _, _, last_daily, _, _, _, boost_until, _, is_inv, personal_boost_mult, _ = await self.get_user(
            interaction.user.id
        )

        now = time.time()
        date = datetime.fromtimestamp(now)
        start = date.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
        is_admin = interaction.user.guild_permissions.administrator
        multiplier = await self.get_multiplier(
            interaction.user, boost_until, settings["boost_mult"], personal_boost_mult
        )
        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            await db.execute("BEGIN IMMEDIATE")
            first_today = not await eco.row(
                db,
                "SELECT 1 FROM users WHERE user_id=? AND daily_date=?",
                interaction.user.id,
                date.date().isoformat(),
            )
            restored=0
            if first_today and await specs.active(db,interaction.user.id,interaction.user)=="clock":
                week=date.strftime("%G-%V")
                yesterday_gap=(date-timedelta(days=2)).date().isoformat()
                if (await db.execute("UPDATE specs SET week=? WHERE uid=? AND week IS NOT ? AND changed<=? AND EXISTS(SELECT 1 FROM users WHERE user_id=uid AND daily_date=?)",(week,interaction.user.id,week,start,yesterday_gap))).rowcount:
                    restored=settings["daily"]
                    await eco.streak(db,interaction.user.id,date-timedelta(days=1))
                    await specs.stat(db,interaction.user.id,"clock",amount=restored)
            n, total, skips, series_bonus = await eco.streak(db, interaction.user.id, date)
            reward = restored + (settings["daily"] + series_bonus) * multiplier // 100 + (
                300 if first_today and event(date) == "daily" else 0
            )
            result = await db.execute(
                """
                UPDATE users SET eco_source='daily',balance=balance+?,last_daily=?
                WHERE user_id=? AND (? OR COALESCE(last_daily,0)<?)""",
                (reward, now, interaction.user.id, is_admin, start),
            )
            if not result.rowcount:
                await db.rollback()
                await interaction.response.send_message("Сегодняшняя награда уже получена.", ephemeral=True)
                return
            is_quest_done = await advance(
                db,
                interaction.user.id,
                "daily",
                member=interaction.user,
                source="daily",
                earn=reward,
                now=datetime.fromtimestamp(now),
            )
            token = first_today and await pirate.roll(db, interaction, "daily", now)
            await db.commit()
            async with db.execute(
                "SELECT balance FROM users WHERE user_id = ?", (interaction.user.id,)
            ) as cursor:
                new_balance = (await cursor.fetchone())[0]

        embed = discord.Embed(
            title="🎁 Ежедневная награда!",
            description=f"Вы получили **{reward:,}** {settings['symbol']}!\nБаланс: **{new_balance:,}** {COIN}",
            color=discord.Color.green(),
        )
        embed.add_field(
            name=f"🔥 Серия {n} · день {(n - 1) % 7 + 1}/7",
            value=f"Бонус серии +{series_bonus} {COIN} • Защита от пропуска ×{skips}\nНовый день начинается в полночь по времени бота.",
        )
        if restored:embed.add_field(name="Путешественник во времени",value=f"В сумму включена пропущенная награда за вчера **{restored:,}** {COIN}. Серия восстановлена.")
        embed.set_footer(text="Каждые 14 наград дают защиту серии на один пропущенный день.")
        if multiplier > 100:
            embed.add_field(name="Бонусы", value=f"Множитель **x{multiplier / 100}**", inline=False)
        if is_admin:
            embed.set_footer(text="Кулдаун отключен. Повторный дейлик не увеличивает серию.")

        await interaction.response.send_message(embed=embed, ephemeral=(is_inv == 1))
        if token:
            await announce(interaction, private=bool(is_inv))

        if is_quest_done:
            quest_embed = discord.Embed(
                title="🎉 Квест выполнен!",
                description="Задание выполнено!\nЗайдите в `/quests`, чтобы забрать награду.",
                color=discord.Color.gold(),
            )
            await interaction.followup.send(embed=quest_embed, ephemeral=True)

    @app_commands.command(name="work", description="Поработать и заработать монеты")
    async def work(self, interaction: discord.Interaction):
        settings = await self.get_settings()
        (
            _,
            _,
            _,
            last_work,
            _,
            _,
            boost_until,
            _,
            is_inv,
            personal_boost_mult,
            beggar_golden_until,
        ) = await self.get_user(interaction.user.id)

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
            base_reward = settings["work"]
            job, emoji = random.choice(WORK_JOBS)

        if beggar_role and not is_admin and (now - last_work < cooldown):
            await interaction.response.send_message(
                f"🕒 Следующая смена <t:{int(last_work + cooldown)}:R>.", ephemeral=True
            )
            return

        if beggar_role:
            async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
                await db.execute("BEGIN IMMEDIATE")
                async with db.execute(
                    "SELECT COALESCE(balance, 0), COALESCE(bank_balance, 0),last_work,premiums,aid_done FROM users WHERE user_id = ?",
                    (interaction.user.id,),
                ) as cursor:
                    u_row = await cursor.fetchone()
                    cur_balance, cur_bank, previous, prior, aid_done = u_row
                if not is_admin and now - (previous or 0) < cooldown:
                    await db.rollback()
                    await interaction.response.send_message("Смена уже учтена.", ephemeral=True)
                    return

                assisted = not aid_done and cur_balance + cur_bank < 0
                has_donate_golden_boost = assisted and now < beggar_golden_until
                golden_chance = BEGGAR_DONATE_GOLDEN_CHANCE if has_donate_golden_boost else BEGGAR_GOLDEN_CHANCE
                is_golden_beggar = assisted and random.uniform(0, 100) <= golden_chance
                golden_mult = random.randint(5, 10) if is_golden_beggar else 1
                reward = base_reward * golden_mult
                repaid_amount = 0
                if cur_bank < 0 and reward > 0:
                    debt = abs(cur_bank)
                    share = 0.65
                    repaid_amount = min(debt, max(1, int(reward * share)))

                pocket_gain = reward - repaid_amount
                new_balance = cur_balance + pocket_gain
                new_bank = cur_bank + repaid_amount

                await db.execute(
                    "UPDATE users SET eco_source='beggar',balance = ?, bank_balance = ?, last_work = ? WHERE user_id = ?",
                    (new_balance, new_bank, now, interaction.user.id),
                )
                is_quest_done = await advance(
                    db,
                    interaction.user.id,
                    "work",
                    member=interaction.user,
                    source="work",
                    earn=reward,
                    extra={"work_lucky": int(is_golden_beggar), "work_boost": int(has_donate_golden_boost)},
                )
                new_balance, new_bank, paid, n, flags = await eco.row(
                    db,
                    """SELECT balance,bank_balance,premiums,coalesce(shifts,0),coalesce(flags,0)
                    FROM users LEFT JOIN eco_day ON user_id=uid AND day=date('now','localtime') WHERE user_id=?""",
                    interaction.user.id,
                )
                token = await pirate.roll(db, interaction, "work", now)
                await db.commit()

            if is_golden_beggar:
                desc = (
                    f"Императоры заметили вашу нищую жизнь и решили вам дать подаяние в размере **{reward:,}** {settings['symbol']} *(x{golden_mult})*!\n\n"
                    f"💰 Карман: **{new_balance:,}** {settings['symbol']}\n"
                    f"🏦 Банк: **{new_bank:,}** {settings['symbol']}"
                )
                if repaid_amount > 0:
                    desc += f"\n📉 Погашено долга в банке: **+{repaid_amount:,}** {settings['symbol']}"
                embed = discord.Embed(
                    title="👑 Милость Императоров!", description=desc, color=discord.Color.gold()
                )
            else:
                desc = (
                    f"Вы {job} {emoji} и получили **{reward:,}** {settings['symbol']}.\n\n"
                    f"💰 Карман: **{new_balance:,}** {settings['symbol']}\n"
                    f"🏦 Банк: **{new_bank:,}** {settings['symbol']}"
                )
                if repaid_amount > 0:
                    desc += f"\n📉 Погашено долга в банке: **+{repaid_amount:,}** {settings['symbol']}"
                embed = discord.Embed(title="🥺 Подаяние", description=desc, color=discord.Color.dark_grey())

            if paid > prior:
                embed.description += f"\nПремия в счёт долга **+{paid - prior:,}** {COIN}"
            if assisted and new_balance + new_bank < 0 and paid < 900000:
                embed.add_field(
                    name=f"Путь из нищеты • {paid:,} / 900 000 {COIN}",
                    value=f"Смены {n}/30 • 2 задания {'✅' if flags & 4 else '-'}\nДо 6 000 за 15 и 30 смен и за 2 ежедневных задания.",
                )
            elif assisted and new_balance + new_bank >= 0:
                embed.description += "\nВы вышли в плюс или в ноль! Теперь до конца сезона каждая смена приносит 125 монет."
            embed.description += f"\n\n🕒 Следующая смена <t:{int(now + cooldown)}:R>."
            footer_parts = ["65% идёт в счёт долга"] if new_bank < 0 else []
            if has_donate_golden_boost and new_balance + new_bank < 0:
                footer_parts.append(f"Шанс золотой смены: {golden_chance:g}%.")
            if footer_parts:
                embed.set_footer(text=" ".join(footer_parts))
            await interaction.response.send_message(embed=embed, ephemeral=(is_inv == 1))
            if token:
                await announce(interaction, private=bool(is_inv))
            if is_quest_done:
                quest_embed = discord.Embed(
                    title="🎉 Квест выполнен!",
                    description="Задание выполнено!\nЗайдите в `/quests`, чтобы забрать награду.",
                    color=discord.Color.gold(),
                )
                await interaction.followup.send(embed=quest_embed, ephemeral=True)
            return

        multiplier = await self.get_multiplier(
            interaction.user, boost_until, settings["boost_mult"], personal_boost_mult
        )
        uid=interaction.user.id
        async with aiosqlite.connect(DB_PATH,timeout=DB_TIMEOUT) as db:
            await db.execute("BEGIN IMMEDIATE")
            k=await specs.active(db,uid,interaction.user)
            slot=await specs.reserve(db,uid,now,is_admin,k)
            if slot is None:
                last,=await eco.row(db,"SELECT last_work FROM users WHERE user_id=?",uid)
                await db.rollback()
                return await interaction.response.send_message(f"Смена уже начата. Следующая смена <t:{int(last+3600)}:R>.",ephemeral=True)
            stamp,spare=slot
            if spare:stamp=now-3600
            roll=random.randint(1,10000)
            gold=settings["lucky"]+(3 if event()=="gold" else 0)
            kind,special=specs.roll(k,roll,gold) if k in ("luck","risk") else (shift_kind(roll,gold),None)
            golden=settings["mult"]
            factor=special if special is not None else {"fail":0,"gold":golden,"diamond":golden*2,"rare":max(1,golden-1)}.get(kind,1)
            base=int(base_reward*random.uniform(settings["min_p"],settings["max_p"])/100)
            rate={"clock":90,"luck":95}.get(k,100)
            reward=bonus("work",int(base*factor*multiplier*rate//10000))
            gamble=k=="risk" and reward>0
            if gamble:kind="story"
            if k and kind!="story":
                await specs.stat(db,uid,k,int(k=="luck" and kind in ("gold","diamond","rare")),reward)
            if kind == "story":
                await db.execute(
                    "INSERT INTO work_choices VALUES(?,?,?,?,?,?)",
                    (uid, now, reward, -multiplier if gamble else multiplier, now + 45, getattr(interaction.guild, "id", None)),
                )
            else:
                balance, notify = await pay_shift(
                    db, uid, interaction.user, reward, multiplier, kind == "gold"
                )
            token = await pirate.roll(db, interaction, "work", now)
            await db.commit()
        if kind == "story":
            story = random.choice(STORIES)
            view = ShiftView(interaction, now, story, is_admin, gamble, stamp)
            embed = shift_card(
                "💼 Решение за вами",
                0x897CE5,
                f"{story[0]}\n\nЛюбое действие - **25%** получить **{int(reward * 2.5):,}** {COIN}, иначе **{reward // 2:,}** {COIN}.\n"
                f"Игнорировать или подождать 45 с - **{reward:,}** {COIN}.",
                stamp,
                admin=is_admin,
            )
            if gamble:
                embed=shift_card("Авантюрист • Всё или ничего",0xFFB656,f"Забрать **{reward:,}** {COIN} или рискнуть? Шанс получить **{reward*2:,}** - 45%. Иначе получите 0. Через 45 секунд заберёте исходную сумму.",stamp,admin=is_admin)
            try:
                await interaction.response.send_message(embed=embed, view=view, ephemeral=bool(is_inv))
            except discord.HTTPException:
                await view.finish(False)
            if token:
                await announce(interaction, private=bool(is_inv))
            return
        title, color = {
            "fail": ("💼 Неудачная смена", 0xC95A60),
            "diamond": ("💎 Бриллиантовая смена", 0x64DDF5),
            "gold": ("🌟 Золотая смена", 0xFFBB49),
            "rare": ("🔮 Редкая смена", 0xA089FD),
            "normal": ("💼 Смена окончена", 0x5086DC),
        }[kind]
        desc = (
            random.choice(WORK_FAILS)
            if not reward
            else f"Вы поработали **{job}** {emoji}\nЗа смену **{reward:,}** {COIN}"
        )
        if factor > 1:
            desc += f" · ×{factor:g}"
        if multiplier > 100 and reward:
            desc += f"\nМножитель дохода ×{multiplier / 100:g}"
        desc += f"\nБаланс **{balance:,}** {COIN}"
        await interaction.response.send_message(
            embed=shift_card(title, color, desc+(f"\nЗапас смен {spare}" if k=="clock" else ""), stamp, notify, is_admin), ephemeral=bool(is_inv)
        )
        if token:
            await announce(interaction, private=bool(is_inv))

    @app_commands.command(name="event", description="Какой бонус действует сегодня?")
    async def daily_event(self, interaction: discord.Interaction):
        from ui.season_cards import event_card

        await interaction.response.defer()
        today = datetime.now()
        key = event(today)
        title, effect, subtitle, details, color = EVENTS[key]
        tomorrow = today.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
        embed = discord.Embed(
            color=color,
            description=f"**{title} · {effect}**\n{details}\n\n🕒 Следующее событие <t:{int(tomorrow.timestamp())}:R>",
        )
        try:
            raw = await asyncio.to_thread(event_card, key, today.strftime("%d.%m"))
            embed.set_image(url="attachment://event.png")
            await interaction.edit_original_response(
                embed=embed, attachments=[discord.File(io.BytesIO(raw), filename="event.png")]
            )
        except (OSError, discord.HTTPException):
            embed.set_image(url=None)
            await interaction.edit_original_response(embed=embed)

    @app_commands.command(name="pay", description="Перевести деньги другому игроку")
    async def pay(self, interaction: discord.Interaction, member: discord.Member, amount: str):
        if member.id == interaction.user.id or member.bot:
            await interaction.response.send_message("❌ Некорректный перевод.", ephemeral=True)
            return

        settings = await self.get_settings()
        symbol = settings["symbol"]

        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            async with db.execute(
                "SELECT balance FROM users WHERE user_id = ?", (interaction.user.id,)
            ) as cursor:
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
            await interaction.response.send_message(
                f"❌ Недостаточно средств! Ваш баланс: **{sender_balance:,}** {symbol}", ephemeral=True
            )
            return

        commission = int(transfer_amount * 0.02)
        amount_to_receive = transfer_amount - commission

        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            await db.execute("BEGIN IMMEDIATE")
            debit = await db.execute(
                "UPDATE users SET eco_source='transfer',balance=balance-? WHERE user_id=? AND balance>=?",
                (transfer_amount, interaction.user.id, transfer_amount),
            )
            if not debit.rowcount:
                await db.rollback()
                await interaction.response.send_message(
                    "Баланс изменился, повторите перевод.", ephemeral=True
                )
                return

            async with db.execute("SELECT balance FROM users WHERE user_id = ?", (member.id,)) as cursor:
                target_row = await cursor.fetchone()
            if not target_row:
                await db.execute(
                    "INSERT INTO users (user_id, balance, bank_balance) VALUES (?, 0, 0)", (member.id,)
                )

            await db.execute(
                "UPDATE users SET eco_source='transfer',balance = balance + ? WHERE user_id = ?",
                (amount_to_receive, member.id),
            )
            if transfer_amount >= 100:
                await advance(
                    db, interaction.user.id, "pay", member=interaction.user, unique={"pay_unique": member.id}
                )
            await db.commit()

        embed = discord.Embed(
            title="💸 Перевод выполнен!",
            description=f"Вы перевели **{transfer_amount:,}** {symbol} игроку {member.mention}.\nКомиссия: **{commission:,}** {symbol}\nПолучатель получил: **{amount_to_receive:,}** {symbol}",
            color=discord.Color.green(),
        )
        await interaction.response.send_message(embed=embed)

    @app_commands.command(
        name="donate", description="Пожертвовать деньги (личный бафф + вклад в копилку сервера)"
    )
    @app_commands.describe(amount="Сколько монет пожертвовать? (напиши 'all' для всего баланса)")
    async def donate(self, interaction: discord.Interaction, amount: str):
        settings = await self.get_settings()
        symbol = settings["symbol"]

        balance, _, _, _, _, _, _, last_donate, is_inv, _, _ = await self.get_user(interaction.user.id)

        now = time.time()
        cooldown = 86400
        if now - last_donate < cooldown:
            remaining = int(cooldown - (now - last_donate))
            await interaction.response.send_message(
                f"❌ Вы уже делали пожертвование! Следующее доступно через **{remaining // 3600}ч {(remaining % 3600) // 60}м**.",
                ephemeral=True,
            )
            return

        if amount.lower() in ("all", "все", "всё"):
            donate_amount = balance
        else:
            try:
                donate_amount = int(amount)
            except ValueError:
                await interaction.response.send_message("❌ Введи число или слово 'all'.", ephemeral=True)
                return

        if donate_amount < settings["donate_min"]:
            await interaction.response.send_message(
                f"❌ Минимальная сумма пожертвования для получения баффа - **{settings['donate_min']:,}** {symbol}.",
                ephemeral=True,
            )
            return

        if balance < donate_amount:
            await interaction.response.send_message(
                f"❌ Недостаточно средств! Баланс: **{balance:,}** {symbol}", ephemeral=True
            )
            return

        is_beggar = any("Нищий" in role.name for role in getattr(interaction.user, "roles", []))

        min_amount = settings["donate_min"]
        max_amount = settings["donate_max"]
        min_mult = settings["boost_min"]
        max_mult = settings["boost_mult"]

        actual_amount = min(donate_amount, max_amount)

        if max_amount > min_amount:
            percent = (actual_amount - min_amount) / (max_amount - min_amount)
        else:
            percent = 1.0

        final_multiplier = int(min_mult + ((max_mult - min_mult) * percent))

        boost_dur = settings["boost_dur"] * 3600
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
            if not await eco.row(
                db,
                "SELECT 1 FROM users WHERE user_id=? AND balance>=? AND coalesce(last_donate,0)<=?",
                interaction.user.id,
                donate_amount,
                now - cooldown,
            ):
                await db.rollback()
                await interaction.response.send_message(
                    "Баланс или время пожертвования изменились.", ephemeral=True
                )
                return

            if is_beggar:
                aid_active = bool(await eco.row(db, "SELECT 1 FROM users WHERE user_id=? AND aid_done=0 AND balance+bank_balance<0", interaction.user.id))
                if not aid_active:
                    beggar_boost_until = 0
                await db.execute(
                    """UPDATE users
                       SET eco_source='donate',balance = balance - ?,
                           donated = donated + ?,
                           beggar_golden_boost_until = ?,
                           last_donate = ?
                       WHERE user_id = ?""",
                    (donate_amount, donate_amount, beggar_boost_until, now, interaction.user.id),
                )
            else:
                await db.execute(
                    """UPDATE users
                       SET eco_source='donate',balance = balance - ?,
                           donated = donated + ?,
                           donate_boost_until = ?,
                           donate_boost_mult = ?,
                           last_donate = ?
                       WHERE user_id = ?""",
                    (
                        donate_amount,
                        donate_amount,
                        new_boost_until,
                        final_multiplier,
                        now,
                        interaction.user.id,
                    ),
                )

            fund_amount = bonus("fund", donate_amount)
            (
                rem_fund,
                out_goal,
                out_hours,
                out_label,
                fund_cycles_completed,
                completed_label,
                completed_hours,
                completed_goal,
            ) = await contribute_fund(db, fund_amount, now)
            fund_triggered = bool(fund_cycles_completed)
            is_quest_done = await advance(
                db,
                interaction.user.id,
                "donate",
                donate_amount,
                member=interaction.user,
                extra={"fund_finish": int(fund_triggered)},
            )
            await db.commit()
        emoji_bar = _emoji_progress_bar(rem_fund, out_goal)

        if is_beggar and not aid_active:
            boost_block = "Взнос засчитан. После выхода в ноль смена приносит ровно 125 монет без усилений."
        elif is_beggar:
            boost_increase = max(0.0, BEGGAR_DONATE_GOLDEN_CHANCE - BEGGAR_GOLDEN_CHANCE)
            boost_block = (
                f"Множитель наград для роли **Нищий** не выдаётся.\n"
                f"Шанс на золотую смену повышен на **+{boost_increase:g}%** (итого **{BEGGAR_DONATE_GOLDEN_CHANCE:g}%** вместо {BEGGAR_GOLDEN_CHANCE:g}%).\n"
                f"Длительность: **{BEGGAR_DONATE_BOOST_HOURS} часов** или до выхода в ноль."
            )
        else:
            boost_block = (
                f"Вы получили **Благословение Алатеи**!\n"
                f"Множитель наград: **x{final_multiplier / 100}**\n"
                f"Длительность: **{settings['boost_dur']} часов**."
            )

        embed = discord.Embed(
            title="❤️ Благодарим за поддержку!",
            description=f"Ваш взнос **{donate_amount:,}** {symbol}. В копилку поступило **{fund_amount:,}** {symbol}.\n\n"
            f"{boost_block}\n\n"
            f"🏦 Копилка сервера: **{rem_fund:,} / {out_goal:,}** {symbol} *(цель: {out_label} на {out_hours}ч)*\n"
            f"{emoji_bar}",
            color=discord.Color.magenta(),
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
                color=discord.Color.gold(),
            )
            try:
                await interaction.channel.send(embed=announce_embed)
            except Exception:
                pass

        if is_quest_done:
            quest_embed = discord.Embed(
                title="🎉 Квест выполнен!",
                description="Задание выполнено!\nЗайдите в `/quests`, чтобы забрать награду.",
                color=discord.Color.gold(),
            )
            await interaction.followup.send(embed=quest_embed, ephemeral=True)

    @app_commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    @app_commands.command(name="reset_donate_cd", description="Сбросить кулдаун пожертвований (/donate)")
    @app_commands.describe(member="Игрок, которому нужно сбросить КД доната (по умолчанию - вы)")
    async def reset_donate_cd(self, interaction: discord.Interaction, member: discord.Member | None = None):
        if not interaction.user.guild_permissions.administrator:
            await interaction.response.send_message(
                "❌ Эта команда доступна только администраторам.", ephemeral=True
            )
            return

        target = member or interaction.user

        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            await self._ensure_donate_boost_column(db)
            await db.execute(
                "INSERT OR IGNORE INTO users (user_id, balance, bank_balance) VALUES (?, 0, 0)", (target.id,)
            )
            await db.execute("UPDATE users SET last_donate = 0 WHERE user_id = ?", (target.id,))
            await db.commit()

        await interaction.response.send_message(
            f"✅ Кулдаун `/donate` для {target.mention} сброшен.", ephemeral=True
        )

    @app_commands.command(name="fund", description="Посмотреть прогресс общей копилки сервера")
    async def fund(self, interaction: discord.Interaction):
        settings = await self.get_settings()
        fund = await self.get_server_fund()
        symbol = settings["symbol"]
        now = time.time()
        buff_active = now < fund["buff_until"]

        if buff_active:
            buff_status = f"Действует **{fund['active_label']}**, закончится <t:{int(fund['buff_until'])}:R>"
        else:
            buff_status = "Не активен"

        bar_file = render_fund_bar(
            current=fund["current"],
            goal=fund["goal"],
            mult_label=fund["active_label"] if buff_active else fund["label"],
            hours=fund["hours"],
            buff_active=buff_active,
        )

        embed = discord.Embed(
            title="🏦 Копилка сервера",
            description=f"Накоплено: **{fund['current']:,} / {fund['goal']:,}** {symbol}\n"
            f"Награда за закрытие: **{fund['label']}** на **{fund['hours']}ч** для всех\n"
            f"Усиление: {buff_status}",
            color=discord.Color.gold(),
        )
        embed.set_image(url="attachment://server_fund.png")
        await interaction.response.send_message(embed=embed, file=bar_file)

    @app_commands.command(name="top_donate", description="Топ игроков, пожертвовавших больше всего")
    async def top_donate(self, interaction: discord.Interaction):
        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            async with db.execute("SELECT currency_symbol FROM settings WHERE id = 1") as cursor:
                row = await cursor.fetchone()
                symbol = row[0] if row else "🪙"
            async with db.execute(
                "SELECT user_id, donated FROM users WHERE donated > 0 ORDER BY donated DESC LIMIT 10"
            ) as cursor:
                top_users = await cursor.fetchall()

        if not top_users:
            await interaction.response.send_message("Пока никто не сделал пожертвований.", ephemeral=True)
            return

        embed = discord.Embed(
            title="❤️ Топ благотворителей",
            description="Самые щедрые игроки Алатеи:",
            color=discord.Color.magenta(),
        )
        for index, (user_id, donated) in enumerate(top_users):
            member = interaction.guild.get_member(user_id)
            name = member.display_name if member else "Неизвестный игрок"
            medals = ["🥇", "🥈", "🥉"]
            place = medals[index] if index < 3 else f"**{index + 1}.**"
            embed.add_field(
                name=f"{place} {name}", value=f"> Пожертвовано: **{donated:,}** {symbol}", inline=False
            )

        await interaction.response.send_message(embed=embed)

    @app_commands.command(
        name="economy_stats", description="Доходы и расходы всех игроков за выбранное число дней"
    )
    @app_commands.default_permissions(administrator=True)
    @app_commands.checks.has_permissions(administrator=True)
    @app_commands.guild_only()
    async def economy_stats(self, interaction: discord.Interaction, days: app_commands.Range[int, 1, 90] = 7):
        await interaction.response.defer(ephemeral=True)
        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            data = await db.execute_fetchall(
                """SELECT source,sum(income),sum(spent),count(distinct uid)
                FROM eco_flows WHERE day>=date('now','localtime',?) GROUP BY source ORDER BY sum(income+spent) DESC""",
                (f"-{days - 1} days",),
            )
        lines = []
        net = 0
        for key, plus, minus, count in data:
            if key not in ("bank", "debt"):
                net += plus - minus
            lines.append(f"**{eco.LABELS.get(key, key)}** · {count} чел. · +{plus:,} / -{minus:,} {COIN}")
        embed = discord.Embed(
            title=f"Экономика • {days} дн. • итог {net:+,}",
            description="\n".join(lines) or "За этот период операций нет.",
            colour=0x26A875,
        )
        embed.set_footer(
            text="С начала сбора • Банк и долг показаны отдельно и не входят в итог повторно. В играх учтены возвраты."
        )
        await interaction.edit_original_response(embed=embed)


async def setup(bot):
    await bot.add_cog(Economy(bot))
