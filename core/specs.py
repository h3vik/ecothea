"""Specializations share the caller's SQLite transaction. Timestamps are local bot time."""

import random, os
from datetime import datetime
from core.economy3 import row

DAY = 86400
ICONS = {"luck": "🍀", "risk": "🎲", "curse": "💀", "clock": "⏳"}
CAT = {
    "luck": (
        "Счастливчик",
        45000,
        "#49E0A1",
        '**Чаще получаете особые смены.** В `/work` чаще выпадают редкие, золотые и бриллиантовые смены, но базовая оплата ниже на 5%.\n«Удача дня» платит вдвое больше. Из 4 замен квестов первые 2 бесплатны. Шанс получить Актикейс за чат выше на 0,5 процентного пункта.',
    ),
    "risk": (
        "Авантюрист",
        40000,
        "#FFB656",
        '**Каждая смена в `/work` как бросок кубика.** В 30% случаев вы останетесь без зарплаты. В остальных получите от половины до десяти обычных выплат.\nДеньги можно забрать сразу или рискнуть один раз. С шансом 45% вы удвоите заработок, с шансом 55% потеряете всю выплату за эту смену.',
    ),
    "curse": (
        "Проклятый",
        1,
        "#C798FF",
        '**30 дней без права отказа.** Каждые сутки у вас одно задание. За выполнение в срок вы получите **5 000** монет. Если не успеете, потеряете **8 000**, даже если не заходили в бот. Баланс может уйти в минус.\nЗа 20 и более выполненных заданий в конце испытания получите ещё от 10 000 до 75 000 монет.',
    ),
    "clock": (
        "Путешественник во времени",
        60000,
        "#69BFFF",
        '**Копите смены, пока вас нет.** Через 4 часа можно вызвать `/work` 4 раза подряд. Это 1 обычная смена и 3 из запаса. За сутки можно потратить до 6 запасных смен. Оплата всех смен ниже на 10%.\nПропустили вчерашний `/daily`? Раз в неделю бот сохранит серию и добавит вчерашнюю базовую награду к сегодняшней.',
    ),
}
TASKS = [
    ("work", 6, "Отработайте 6 смен"),
    ("chat_paid", 40, "Получите 40 выплат за чат"),
    ("voice_minutes", 60, "Проведите 60 оплачиваемых минут в голосе"),
    ("earn", 8000, "Заработайте 8 000 монет"),
    ("quests", 4, "Выполните 4 ежедневных задания"),
    ("donate", 3000, "Внесите 3 000 в фонд"),
    ("pvp_finish", 3, "Завершите 3 PvP-матча"),
]


async def init(db):
    await db.execute(
        """CREATE TABLE IF NOT EXISTS specs(uid INTEGER PRIMARY KEY,kind TEXT,changed REAL,extra INTEGER DEFAULT 0,day TEXT,used INTEGER DEFAULT 0,week TEXT)"""
    )
    await db.execute(
        """CREATE TABLE IF NOT EXISTS careers(uid INTEGER,kind TEXT,n INTEGER DEFAULT 0,peak INTEGER DEFAULT 0,total INTEGER DEFAULT 0,PRIMARY KEY(uid,kind))"""
    )
    await db.execute(
        """CREATE TABLE IF NOT EXISTS curses(uid INTEGER PRIMARY KEY,due REAL,day INTEGER,task INTEGER,progress INTEGER,wins INTEGER)"""
    )
    await db.execute("CREATE INDEX IF NOT EXISTS curse_due ON curses(due)")


async def active(db, uid, member=None):
    if any("Нищий" in getattr(r, "name", "") for r in getattr(member, "roles", ())):
        return None
    a = await row(db, "SELECT kind FROM specs WHERE uid=?", uid)
    return a and a[0]


def cutoff(now):
    date = datetime.fromtimestamp(now)
    override = os.getenv("ECOTHEA_SEASON_END")
    if override:
        return datetime.fromisoformat(override).timestamp()
    month = (date.month // 3 + 1) * 3
    return datetime(
        date.year + int(month == 15), month if month <= 12 else 3, 1
    ).timestamp()


async def choose(db, member, k, now, expected):
    uid = member.id
    if any("Нищий" in r.name for r in member.roles):
        raise ValueError("Нищему специализации недоступны.")
    await progress(db, uid, now, {})
    old = await row(db, "SELECT kind,changed FROM specs WHERE uid=?", uid)
    if old and old[0] == "curse":
        raise ValueError("Сначала завершите испытание.")
    if old and old[0] == k:
        raise ValueError("Уже активна.")
    if old and now < old[1] + 3 * DAY:
        raise ValueError(f"Смена доступна <t:{int(old[1] + 3 * DAY)}:R>.")
    if await row(db, "SELECT 1 FROM work_choices WHERE uid=?", uid):
        raise ValueError("Закончите смену.")
    owned = await row(db, "SELECT 1 FROM careers WHERE uid=? AND kind=?", uid, k)
    if k == "curse" and (owned or now + 30 * DAY > cutoff(now)):
        raise ValueError(
            "Испытание доступно один раз за сезон и требует 30 полных дней до вайпа."
        )
    price = 0 if owned else CAT[k][1]
    if price != expected:
        raise ValueError("Обновите меню.")
    if (
        price
        and not (
            await db.execute(
                "UPDATE users SET balance=balance-?,eco_source='shop' WHERE user_id=? AND balance>=?",
                (price, uid, price),
            )
        ).rowcount
    ):
        raise ValueError("Недостаточно монет в кошельке.")
    await db.execute("INSERT OR IGNORE INTO careers(uid,kind) VALUES(?,?)", (uid, k))
    await db.execute(
        "INSERT INTO specs(uid,kind,changed) VALUES(?,?,?) ON CONFLICT(uid) DO UPDATE SET kind=excluded.kind,changed=excluded.changed,extra=0",
        (uid, k, now),
    )
    if k == "curse":
        await db.execute(
            "INSERT INTO curses VALUES(?,?,1,?,0,0)",
            (uid, now + DAY, random.randrange(len(TASKS))),
        )


async def stat(db, uid, k, n=0, amount=0):
    await db.execute(
        "UPDATE careers SET n=n+?,total=total+?,peak=max(peak,?) WHERE uid=? AND kind=?",
        (n, amount, amount, uid, k),
    )


async def progress(db, uid, now, inc):
    rec = await row(
        db,
        "SELECT due,day,task,progress,wins FROM curses WHERE uid=? AND due IS NOT NULL",
        uid,
    )
    if not rec:
        return
    due, d, t, p, w = rec
    delta = 0
    while now >= due:
        if p < TASKS[t][1]:
            delta -= 8000
        if d == 30:
            delta += (
                75000
                if w == 30
                else 40000
                if w >= 28
                else 25000
                if w >= 25
                else 10000
                if w >= 20
                else 0
            )
            due = None
            await db.execute(
                "UPDATE specs SET kind=NULL WHERE uid=? AND kind='curse'", (uid,)
            )
            break
        d += 1
        due += DAY
        p = 0
        t = (t + random.randrange(1, len(TASKS))) % len(TASKS)
    key, target, _ = TASKS[t]
    if due and p < target:
        p = min(target, p + max(0, inc.get(key, 0)))
        if p == target:
            w += 1
            delta += 5000
    if (due, d, t, p, w) != rec:
        await db.execute(
            "UPDATE curses SET due=?,day=?,task=?,progress=?,wins=? WHERE uid=?",
            (due, d, t, p, w, uid),
        )
        if delta:
            await db.execute(
                "UPDATE users SET balance=balance+?,eco_source='curse' WHERE user_id=?",
                (delta, uid),
            )
            await stat(db, uid, "curse", int(delta == 5000), delta)


async def expire(db, now):
    for (uid,) in await db.execute_fetchall(
        "SELECT uid FROM curses WHERE due<=? ORDER BY due LIMIT 50", (now,)
    ):
        await progress(db, uid, now, {})


def roll(k, r, gold):
    if k == "risk":
        return next(
            (name, f)
            for ceiling, name, f in [
                (3000, "fail", 0),
                (5000, "half", 0.5),
                (7500, "normal", 1),
                (9000, "gold", 3),
                (9800, "big", 5),
                (10000, "fortune", 10),
            ]
            if r <= ceiling
        )
    return next(
        (name, None)
        for ceiling, name in [
            (300, "fail"),
            (400, "diamond"),
            (1900, "story"),
            (3300, "rare"),
            (3300 + 100 * (gold + 4), "gold"),
            (10000, "normal"),
        ]
        if r <= ceiling
    )


async def stock(db, uid, now, last):
    start, extra, day, used = await row(
        db, "SELECT changed,extra,day,used FROM specs WHERE uid=?", uid
    )
    today = datetime.fromtimestamp(now).date().isoformat()
    used = used if day == today else 0
    spare = min(
        3, 6 - used, extra + max(0, int((now - max(start, last or 0)) // 3600) - 1)
    )
    return spare, used, today


async def reserve(db, uid, now, admin, k):
    (last,) = await row(
        db, "SELECT coalesce(last_work,0) FROM users WHERE user_id=?", uid
    )
    if await row(db, "SELECT 1 FROM work_choices WHERE uid=?", uid):
        return None
    ready = now - last >= 3600 or admin
    if k == "clock":
        extra, used, day = await stock(db, uid, now, last)
        if not ready:
            if not extra:
                return None
            extra -= 1
            used += 1
            await stat(db, uid, k, 1)
        await db.execute(
            "UPDATE specs SET extra=?,used=?,day=? WHERE uid=?", (extra, used, day, uid)
        )
    elif not ready:
        return None
    if ready:
        await db.execute("UPDATE users SET last_work=? WHERE user_id=?", (now, uid))
    return (now if ready else last), extra if k == "clock" else 0


async def summary(db, uid, now):
    k = await active(db, uid)
    cur = await row(
        db, "SELECT due,day,task,progress,wins FROM curses WHERE uid=?", uid
    )
    badge = bool(cur and cur[0] is None and cur[-1] == 30)
    if not k:
        return "", badge
    n, peak, total = await row(
        db, "SELECT n,peak,total FROM careers WHERE uid=? AND kind=?", uid, k
    )
    if k == "curse":
        due, d, t, p, w = cur
        info = f"День {d}/30 · Успехов {w}\n{TASKS[t][2]} · {p}/{TASKS[t][1]} · до <t:{int(due)}:R>"
    elif k == "clock":
        (last,) = await row(db, "SELECT last_work FROM users WHERE user_id=?", uid)
        extra, used, _ = await stock(db, uid, now, last)
        info = f"Доступно смен {extra + int(now - (last or 0) >= 3600)}/4 · Дополнительных сегодня {used}/6 · Всего {n}"
    elif k == "risk":
        info = f"Лучшая смена {peak:,} монет"
    else:
        info = f"Редких, золотых и бриллиантовых смен {n}"
    return f"{globals().get('ICONS', {}).get(k, '✨')} **{CAT[k][0]}** · {info}", badge
