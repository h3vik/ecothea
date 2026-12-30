"""Season economy. All payouts and counters share the caller's write transaction."""

import os
from datetime import datetime
from pathlib import Path
import aiosqlite
from core.quest_catalog import BASE, CATALOG

JACKPOT = {1: 10, 2: 20, 3: 35, 4: 60, 5: 100, 6: 15, 7: 15, 8: 10}
DAILY = (0, 50, 100, 150, 250, 350, 750)
SHOP = {
    1: (600000, 700000),
    4: (75000, 90000),
    5: (50000, 65000),
    7: (40000, 25000),
    8: (450000, 350000),
    11: (180000, 150000),
    13: (5000, 7500),
}
CASES = {
    1: (2000, 1750),
    2: (5000, 4500),
    3: (10000, 9000),
    4: (20000, 22500),
    5: (50000, 60000),
    8: (5000, 2500),
}
CUSTOM = [
    ("daily", "case", 3000, 5000, 1200, 2000),
    ("daily", "work", 1000, 2500, 800, 1200),
    ("daily", "casino", 2000, 5000, 1000, 1800),
    ("daily", "chat", 1000, 1500, 700, 1000),
    ("weekly", "work", 5000, 10000, 3500, 5000),
    ("weekly", "casino", 4500, 9000, 3000, 5000),
    ("weekly", "earn", 4000, 10000, 3000, 5000),
    ("monthly", "work", 25000, 35000, 12000, 18000),
    ("monthly", "earn", 17000, 40000, 10000, 16000),
]
LABELS = dict(
    chat="Чат",
    voice="Голос",
    work="Работа",
    curse="Проклятие",
    beggar="Нищий",
    premium="Премии Нищего",
    daily="Дейлики",
    parasite="Паразит",
    quest="Квесты и бонусы",
    contract="Контракты",
    swap="Замены",
    cases="Кейсы",
    jackpot="Джекпот",
    games="Одиночные игры",
    pvp="PvP",
    shop="Магазин",
    donate="Фонд",
    transfer="Переводы",
    buyback="Выкуп призов",
    crime="Ограбления",
    items="Предметы",
    other="Прочее",
    bank="Банк",
    debt="Долг",
)


async def backup(db, path):
    if not await db.execute_fetchall("SELECT 1 FROM sqlite_master WHERE name='users'"):
        return
    if await db.execute_fetchall("SELECT 1 FROM sqlite_master WHERE name='specs'"):
        return
    dest = Path(path).with_name(f"economy.pre-v3.4-{datetime.now():%Y%m%d-%H%M%S-%f}.db")
    os.close(os.open(dest, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    async with aiosqlite.connect(dest) as target:
        await db.backup(target)
        if await target.execute_fetchall("PRAGMA quick_check") != [("ok",)]:
            raise RuntimeError("Не удалось проверить резервную копию")


async def migrate(db):
    await db.execute("BEGIN IMMEDIATE")
    existing = await db.execute_fetchall("SELECT 1 FROM sqlite_master WHERE name='eco_flows'")
    if not await db.execute_fetchall("SELECT 1 FROM sqlite_master WHERE name='beggar_break_even'"):
        await db.execute("ALTER TABLE users ADD COLUMN aid_done INTEGER NOT NULL DEFAULT 0")
        if existing:
            await db.execute("""UPDATE users SET aid_done=1 WHERE has_paid_debt=1 OR
                ((bank_balance<0 OR premiums>0) AND balance+bank_balance>=0)""")
        # A transfer, quest, sale or any other income can end support between shifts.
        await db.execute("""CREATE TRIGGER beggar_break_even AFTER UPDATE OF balance,bank_balance ON users
            WHEN NEW.aid_done=0 AND NEW.balance+NEW.bank_balance>=0
            AND (OLD.balance+OLD.bank_balance<0 OR NEW.bank_balance<0)
            BEGIN UPDATE users SET aid_done=1 WHERE user_id=NEW.user_id; END""")
    if existing:
        return
    await db.execute("""CREATE TABLE eco_flows(day TEXT,uid INTEGER,source TEXT,income INTEGER,spent INTEGER,
        PRIMARY KEY(day,uid,source)) WITHOUT ROWID""")
    await db.execute("""CREATE TABLE eco_day(uid INTEGER,day TEXT,chat INTEGER DEFAULT 0,parasite INTEGER DEFAULT 0,
        shifts INTEGER DEFAULT 0,flags INTEGER DEFAULT 0,PRIMARY KEY(uid,day)) WITHOUT ROWID""")
    await db.execute(
        """CREATE TABLE eco_hits(owner INTEGER,target INTEGER,ts REAL,PRIMARY KEY(owner,target))"""
    )
    await db.execute("""CREATE TABLE eco_empty(uid INTEGER,kind INTEGER,n INTEGER,PRIMARY KEY(uid,kind))""")
    await db.execute(
        """CREATE TABLE eco_team(guild INTEGER,day TEXT,uid INTEGER,n INTEGER,PRIMARY KEY(guild,day,uid))"""
    )
    await db.execute(
        """CREATE TABLE eco_weeks(guild INTEGER,week TEXT,kind TEXT,n INTEGER DEFAULT 0,PRIMARY KEY(guild,week,kind))"""
    )
    for spec in (
        "eco_source TEXT",
        "par_floor INTEGER DEFAULT 0",
        "premiums INTEGER DEFAULT 0",
        "series INTEGER DEFAULT 0",
        "daily_date TEXT",
        "daily_total INTEGER DEFAULT 0",
        "skips INTEGER DEFAULT 0",
    ):
        await db.execute("ALTER TABLE users ADD COLUMN " + spec)
    await db.execute("""UPDATE users SET par_floor=CASE WHEN parasite_earned>=75000 THEN 5
      WHEN parasite_earned>=35000 THEN 4 WHEN parasite_earned>=15000 THEN 3 WHEN parasite_earned>=5000 THEN 2 ELSE 1 END,
      has_paid_debt=CASE WHEN bank_balance<0 THEN 0 ELSE has_paid_debt END""")
    if await db.execute_fetchall("SELECT 1 FROM sqlite_master WHERE name='special_items_catalog'"):
        await db.execute("UPDATE special_items_catalog SET max_level=7 WHERE item_id='8'")
    await db.execute("""UPDATE settings SET daily_reward=750,work_reward=500, work_lucky_chance=7,
        chat_min_reward=40,chat_max_reward=60,chat_cooldown=60,chat_case_chance=0.75,
        voice_reward_amount=250,voice_reward_interval=600,boost_mult_min=110,boost_multiplier=175,
        donate_max_amount=15000,boost_duration=24,bj_min_bet=100,bj_max_bet=5000,bj_daily_limit=8,
        ttt_max_bet=2500,ttt_daily_limit=4,coinflip_max_bet=3000,roulette_min_bet=250,roulette_max_bet=5000,
        roulette_daily_limit=8,bj_pvp_max_bet=25000,ttt_pvp_max_bet=25000 WHERE id=1""")
    for table, values in (("shop_items", SHOP), ("cases", CASES)):
        await db.executemany(
            f"UPDATE {table} SET price=? WHERE id=? AND price=?",
            [(new, i, old) for i, (old, new) in values.items()],
        )
    sql = """UPDATE quest_templates SET reward_min=?,reward_max=? WHERE period=? AND quest_type=?
          AND reward_min=? AND reward_max=? AND built_in=? AND reward_role_id IS NULL"""
    updates = [(x, y, p, k, a, b, 0) for p, k, a, b, x, y in CUSTOM]
    for k, (group, *_) in CATALOG.items():
        factor = {"Игры": 65, "Банк": 80, "Предметы": 85}.get(group, 100)
        for p, old in (("weekly", 1600), ("monthly", 3600)):
            a, b = old * factor // 100, BASE[p] * factor // 100
            updates.append((b * 9 // 10, b * 11 // 10, p, k, a * 9 // 10, a * 11 // 10, 1))
    await db.executemany(sql, updates)
    for k, t in (("work", 250), ("chat_paid", 1800)):
        await db.execute(
            """UPDATE quest_goals SET target=? WHERE week=? AND kind=? AND progress<? AND boost_until=0
           AND NOT EXISTS(SELECT 1 FROM quest_rules WHERE guild=quest_goals.guild)""",
            (t, datetime.now().strftime("%Y-W%W"), k, t),
        )
    # Aggregate net changes, separating bank movements from currency creation.
    net = "(NEW.balance-OLD.balance+NEW.bank_balance-OLD.bank_balance)"
    await db.execute(f"""CREATE TRIGGER eco_track AFTER UPDATE OF balance,bank_balance ON users BEGIN
      INSERT INTO eco_flows SELECT date('now','localtime'),NEW.user_id,coalesce(NEW.eco_source,'other'),
        max(0,{net}),max(0,-{net}) WHERE {net}!=0 AND NEW.eco_source IS NOT 'wipe'
      ON CONFLICT(day,uid,source) DO UPDATE SET income=income+excluded.income,spent=spent+excluded.spent;
      INSERT INTO eco_flows SELECT date('now','localtime'),NEW.user_id,'bank',
        max(0,NEW.bank_balance-OLD.bank_balance),max(0,OLD.bank_balance-NEW.bank_balance)
        WHERE NEW.bank_balance!=OLD.bank_balance AND NEW.eco_source IS NOT 'wipe'
      ON CONFLICT(day,uid,source) DO UPDATE SET income=income+excluded.income,spent=spent+excluded.spent;
      INSERT INTO eco_flows SELECT date('now','localtime'),NEW.user_id,'debt',
        max(0,min(0,NEW.bank_balance)-min(0,OLD.bank_balance)),max(0,min(0,OLD.bank_balance)-min(0,NEW.bank_balance))
        WHERE min(0,NEW.bank_balance)!=min(0,OLD.bank_balance) AND NEW.eco_source IS NOT 'wipe'
      ON CONFLICT(day,uid,source) DO UPDATE SET income=income+excluded.income,spent=spent+excluded.spent;
      UPDATE users SET eco_source=NULL,has_paid_debt=CASE
        WHEN NEW.eco_source='wipe' THEN 0
        WHEN OLD.bank_balance<0 AND NEW.bank_balance>=0 THEN 1 ELSE NEW.has_paid_debt END
        WHERE user_id=NEW.user_id AND (NEW.eco_source IS NOT NULL OR OLD.bank_balance<0);
    END""")


async def row(db, sql, *params):
    rows = await db.execute_fetchall(sql, params)
    return rows[0] if rows else None


async def streak(db, uid, now):
    day = now.date()
    last, n, total, skips = await row(
        db, "SELECT daily_date,series,daily_total,skips FROM users WHERE user_id=?", uid
    )
    if last != day.isoformat():
        missed = (day - datetime.fromisoformat(last).date()).days - 1 if last else 0
        if missed == 1 and skips:
            skips -= 1
        elif missed:
            n = 0
        n += 1
        total += 1
        skips += int(total % 14 == 0)
        await db.execute(
            "UPDATE users SET daily_date=?,series=?,daily_total=?,skips=? WHERE user_id=?",
            (day.isoformat(), n, total, skips, uid),
        )
    else:
        return n, total, skips, 0
    return n, total, skips, DAILY[(n - 1) % 7]


async def premium(db, uid, now, work, completed):
    day = now.date().isoformat()
    if not work and completed < 2:
        return
    paid, net, done = await row(db, "SELECT premiums,balance+bank_balance,aid_done FROM users WHERE user_id=?", uid)
    if done or net >= 0:
        return
    await db.execute(
        """INSERT INTO eco_day(uid,day,shifts) VALUES(?,?,?)
        ON CONFLICT(uid,day) DO UPDATE SET shifts=shifts+excluded.shifts""",
        (uid, day, int(work)),
    )
    n, flags = await row(db, "SELECT shifts,flags FROM eco_day WHERE uid=? AND day=?", uid, day)
    flags_new = (n >= 15) | ((n >= 30) << 1) | ((completed >= 2) << 2)
    if not (flags_new & ~flags):
        return
    amount = min(-net, 900000 - paid, 6000 * bin(flags_new & ~flags).count("1"))
    await db.execute("UPDATE eco_day SET flags=flags|? WHERE uid=? AND day=?", (flags_new, uid, day))
    if amount > 0:
        await db.execute(
            """UPDATE users SET eco_source='premium',premiums=premiums+?,
            bank_balance=bank_balance+? WHERE user_id=?""", (amount, amount, uid),
        )


async def paid_chat(db, uid, now):
    day = now.date().isoformat()
    await db.execute(
        """INSERT INTO eco_day(uid,day,chat) VALUES(?,?,1)
        ON CONFLICT(uid,day) DO UPDATE SET chat=chat+1""",
        (uid, day),
    )
    (n,) = await row(db, "SELECT chat FROM eco_day WHERE uid=? AND day=?", uid, day)
    return 100 if n <= 120 else 70 if n <= 240 else 40 if n <= 360 else 20


async def parasite(db, owner, target, raw, voice, now):
    day = now.date().isoformat()
    if not voice:
        changed = await db.execute(
            """INSERT INTO eco_hits VALUES(?,?,?) ON CONFLICT(owner,target)
             DO UPDATE SET ts=excluded.ts WHERE ts<=excluded.ts-15""",
            (owner, target, now.timestamp()),
        )
        if not changed.rowcount:
            return 0
    got = await row(db, "SELECT parasite FROM eco_day WHERE uid=? AND day=?", owner, day)
    current = got[0] if got else 0
    value = max(1, raw * (100 if current < 10000 else 50 if current < 20000 else 20) // 100)
    await db.execute(
        """INSERT INTO eco_day(uid,day,parasite) VALUES(?,?,?)
        ON CONFLICT(uid,day) DO UPDATE SET parasite=parasite+excluded.parasite""",
        (owner, day, value),
    )
    return value


async def reset(db):
    for table in ("specs","careers","curses"):
        await db.execute("DELETE FROM "+table)
    await db.execute("DELETE FROM work_choices")
    await db.execute("DELETE FROM earned_buff")
    await db.execute("UPDATE users SET swap_tokens=0")
    for table in ("eco_day", "eco_empty", "eco_hits", "eco_team", "eco_weeks", "eco_flows"):
        await db.execute("DELETE FROM " + table)
    await db.execute("""UPDATE users SET series=0,daily_total=0,skips=0,daily_date=NULL,par_floor=0,
        premiums=0,has_paid_debt=0,aid_done=0""")
