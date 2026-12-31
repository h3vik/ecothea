"""Daily calendar, consumables, and one-time 3.1 data upgrade."""

from datetime import datetime
from random import Random
from functools import lru_cache

from core.config import DEFAULT_CURRENCY_SYMBOL as COIN

MAID = 743045383764049962
VIP = 1376672366746402863
GOODS = {
    "energy": ("⚡ Энергетик", 4000, "5 зарядов. Один заряд сразу снимает ожидание /work."),
    "coupon": ("🎟️ Купон замены", 2000, "После /use ближайшая платная замена в /quests будет бесплатной."),
    "freeze": ("🧊 Заморозка серии", 5000, "После /use сохранит серию /daily при пропуске одного дня."),
    "order": (
        "📜 Дополнительный контракт",
        7500,
        f"Через /use возьмите заказ на 5 дней параллельно с обычным контрактом. Нужно отработать 20 смен, получить 80 выплат за чат и заработать 30 000 {COIN}. Награда 22 000 {COIN}. При просрочке заказ сгорит. Залог не нужен.",
    ),
}
ORDER = ("Большой заказ", 120, 22000, {"work": 20, "chat_paid": 80, "earn": 30000})
EVENTS = {
    "work": (
        "Ударная смена",
        "+20%",
        "Больше монет за обычную работу",
        "Используйте /work. Бонус действует на все оплаченные смены, кроме смен Нищего.",
        0x609CFF,
    ),
    "chat": (
        "Живой разговор",
        "+20%",
        "Больше монет за сообщения",
        "Общайтесь в чате. Бонус применяется только к оплаченным сообщениям, время ожидания прежнее.",
        0x38CFB2,
    ),
    "voice": (
        "Вместе в эфире",
        "+25%",
        "Больше монет в голосовых каналах",
        "Проведите полный интервал в голосовом канале с собеседником. Бонус за компанию тоже действует.",
        0xAF8AFF,
    ),
    "parasite": (
        "Симбиоз",
        "+15%",
        "Паразит приносит больше",
        "Проверьте цели в /items. Бонус действует на доход от чата и голоса до применения дневных ограничений.",
        0x6BDA78,
    ),
    "daily": (
        "День подарков",
        "+300",
        "Доплата к первой награде дня",
        "Заберите /daily. К сумме после всех множителей добавятся 300 монет. Повторный сброс бонус не даёт.",
        0xFFA847,
    ),
    "gold": (
        "Золотая лихорадка",
        "+3 п.п.",
        "Чаще выпадает золотая смена",
        "Используйте /work. Шанс золотой смены выше на 3 процентных пункта. Например, вместо 7% - 10%. Для Нищего правила прежние.",
        0xFFD05E,
    ),
    "active": (
        "Счастливый чат",
        "×2",
        "Двойной шанс получить Актикейс",
        "Пишите сообщения, за которые начисляются монеты. Выпавший кейс появится в /inventory. Ключ продаётся в /shop.",
        0x49C3FF,
    ),
    "box": (
        "Тяжёлые сундуки",
        "+10%",
        "Больше монет в кейсах",
        "Откройте кейс через /cases. Бонус действует на денежные призы, кроме джекпота. Шансы выпадения не меняются.",
        0xFD9862,
    ),
    "fund": (
        "День щедрости",
        "+20%",
        "Взнос быстрее заполняет копилку",
        "Внесите 1 000 через /donate, и фонд получит 1 200. Личное усиление и прогресс зависят от вашего взноса.",
        0xEF789D,
    ),
    "luck": (
        "Двойная удача",
        "×2",
        "700 монет за «Удачу дня»",
        "Откройте правила в /quests и выполните любое условие «Удачи дня». Выплата автоматическая, один раз в день.",
        0x66D5A2,
    ),
    "deal": (
        "Выгодный заказ",
        "+15%",
        "Повышенная оплата контрактов",
        "Подпишите обычный контракт в /quests сегодня. Сумма сохранится до выплаты. Залог останется прежним.",
        0xB899FE,
    ),
    "pity": (
        "Вторая попытка",
        "2 + 1",
        "После двух пустых кейсов - приз",
        "Открывайте обычные, редкие или эпические кейсы. После двух пустых подряд третий того же вида даст приз.",
        0xF388C7,
    ),
}


@lru_cache(maxsize=4)
def cycle(index):
    sequence = list(EVENTS)
    Random(31337 + index).shuffle(sequence)
    # Adjacent cycles have different opening and closing groups.
    if sequence[0] not in tuple(EVENTS)[:6]:
        i = next(i for i, k in enumerate(sequence) if k in tuple(EVENTS)[:6])
        sequence[i], sequence[0] = sequence[0], sequence[i]
    if sequence[-1] in tuple(EVENTS)[:6]:
        i = next(i for i, k in enumerate(sequence) if k not in tuple(EVENTS)[:6])
        sequence[i], sequence[-1] = sequence[-1], sequence[i]
    return tuple(sequence)


def event(now=None):
    n, i = divmod((now or datetime.now()).date().toordinal(), len(EVENTS))
    return cycle(n)[i]


def bonus(key, amount, now=None):
    if event(now) != key:
        return amount
    rate = {
        "work": 120,
        "chat": 120,
        "voice": 125,
        "parasite": 115,
        "box": 110,
        "fund": 120,
        "deal": 115,
        "luck": 200,
    }
    return amount * rate[key] // 100


# Nominal targets before difficulty, rarity and remaining time limits.
TARGETS = {
    "daily": (5, 22),
    "work": (32, 125),
    "work_success": (26, 104),
    "earn": (45000, 175000),
    "work_income": (14500, 58000),
    "chat": (250, 1100),
    "chat_income": (12500, 57000),
    "chat_paid": (220, 900),
    "donate": (14000, 52000),
    "case": (9, 36),
    "casino": (22, 95),
    "work_days": (5, 20),
    "work_streak": (4, 12),
    "activity_days": (6, 23),
    "daily_streak": (5, 14),
    "chat_days": (5, 20),
    "voice_minutes": (300, 1260),
    "voice_group": (150, 650),
    "voice_income": (8000, 34000),
    "voice_days": (4, 16),
    "bank_days": (5, 20),
    "donate_days": (4, 16),
    "shop_spend": (15000, 60000),
    "item_use": (6, 22),
    "key_use": (3, 10),
    "parasite_income": (18000, 75000),
    "pvp_finish": (10, 38),
    "pvp_unique": (5, 12),
    "quest_complete": (19, 70),
}
LONG_RATES = (100, 108, 118, 135, 155)
DAILY_OLD = {"case": (750, 1050), "casino": (600, 800), "work": (700, 900), "chat": (600, 800)}


async def migrate(db):
    from core.quest_catalog import CATALOG

    await db.execute("BEGIN IMMEDIATE")
    if await db.execute_fetchall("SELECT 1 FROM sqlite_master WHERE name='season_goods'"):
        await db.execute("""UPDATE shop_items SET message=? WHERE id=(SELECT id FROM season_goods WHERE code='order')
                         AND message LIKE 'Через /use возьмите заказ на 5 дней. Нужно отработать 20 смен,%'""",
                         (GOODS["order"][2],))
        return
    if "role_id" not in {row[1] for row in await db.execute_fetchall("PRAGMA table_info(shop_items)")}:
        await db.execute("ALTER TABLE shop_items ADD COLUMN role_id INTEGER")
    await db.execute("CREATE TABLE season_goods(code TEXT PRIMARY KEY,id INTEGER UNIQUE)")
    await db.execute("ALTER TABLE inventory ADD COLUMN charges INTEGER NOT NULL DEFAULT 5")
    await db.execute("ALTER TABLE users ADD COLUMN swap_tokens INTEGER NOT NULL DEFAULT 0")
    await db.execute("CREATE TABLE earned_buff(id INTEGER PRIMARY KEY,mult INTEGER)")
    await db.execute(
        "CREATE TABLE work_choices(uid INTEGER PRIMARY KEY,stamp REAL,base INTEGER,boost INTEGER,expires REAL,guild INTEGER)"
    )
    await db.execute("UPDATE settings SET currency_symbol=? WHERE id=1", (COIN,))
    await db.execute(
        "CREATE INDEX IF NOT EXISTS idx_prize_roles ON shop_items(role_id) WHERE role_id IS NOT NULL"
    )
    await db.execute(
        "UPDATE shop_items SET message='Получайте доход от активности выбранных участников. Настройка целей и режимов в /items.' WHERE role_id=1575191283243425962"
    )
    # Only replace old descriptions. Keep the server's own edited text.
    await db.executemany(
        "UPDATE shop_items SET message=? WHERE id=? AND message LIKE ?",
        [
            (
                f"Роль даёт долг 1 000 000 {COIN}. Смена доступна каждую минуту. Пока есть долг, 65% оплаты идёт на погашение.",
                2,
                "%999999%",
            ),
            (
                "Скрывает ваш баланс в таблице лидеров. Личные ответы с балансом видите только вы.",
                5,
                "%эфемерными%",
            ),
            (
                "На час включает личный множитель ×2 для чата, обычных смен и /daily. Действует более сильное из личных усилений.",
                7,
                "Прибавляет +100% к любым%",
            ),
            ("Выберите эмодзи для огонька в нике через /streakemoji.", 9, "%Бот использовать%"),
            (
                "Удваивает дневной лимит партий в одиночных азартных играх. На PvP не влияет.",
                11,
                "Увеличивает лимиты%",
            ),
            ("С этим ключом можно открыть Актикейс из чата через /cases.", 13, "С помощью этого ключа%"),
            (
                "Душа <@743045383764049962> теперь в вашем распоряжении на целый час!",
                16,
                "Душа %теперь скована,%",
            ),
        ],
    )
    await db.execute("""UPDATE cases SET description='С шансом 1% вам выпадет предмет «Егич на час».'
        WHERE id=8 AND description LIKE 'Вы можете приковать цепями лудомании%'""")
    for code, (name, price, details) in GOODS.items():
        await db.execute(
            "INSERT OR IGNORE INTO shop_items(name,price,message) VALUES (?,?,?)", (name, price, details)
        )
        await db.execute("INSERT INTO season_goods SELECT ?,id FROM shop_items WHERE name=?", (code, name))
    for (
        tid,
        k,
        period,
        builtin,
        title,
    ) in await db.execute_fetchall("""SELECT id,quest_type,period,built_in,title FROM quest_templates
            WHERE enabled=1 AND reward_role_id IS NULL"""):
        if k not in CATALOG or (not builtin and tid not in (4, 8, 10, 11, 12, 13, 14, 15, 16)):
            continue
        name = {
            "📅 7/0": "📅 Без выходных",
            ":gem: Долларовый Миллионер": "💎 Крупный доход",
            ":speech_balloon: Общительный": "💬 Общительный",
        }.get(title, title)
        if period in ("weekly", "monthly"):
            if k not in TARGETS:
                if builtin:
                    await db.execute("UPDATE quest_templates SET enabled=0 WHERE id=?", (tid,))
                continue
            high = TARGETS[k][period == "monthly"]
            low = max(1, round(high * 0.85))
            lo, hi = (8700, 10200) if period == "weekly" else (33000, 40500)
            await db.execute(
                """UPDATE quest_templates SET min_target=?,max_target=?,reward_min=?,reward_max=?,
               title=?,description=? WHERE id=?""",
                (low, high, lo, hi, name, CATALOG[k][2], tid),
            )
        elif not builtin and k in DAILY_OLD:
            lo, hi = DAILY_OLD[k]
            await db.execute(
                "UPDATE quest_templates SET title=?,description=?,reward_min=?,reward_max=? WHERE id=?",
                (name, CATALOG[k][2], lo, hi, tid),
            )
    await db.execute("""UPDATE user_quests SET q_title=(SELECT title FROM quest_templates WHERE id=template_id)
        WHERE template_id IN (14,16) AND q_title IN (':gem: Долларовый Миллионер',':speech_balloon: Общительный')""")
    await db.execute("UPDATE user_quests SET q_title='📅 Без выходных' WHERE q_title='📅 7/0'")
    await db.execute(
        "UPDATE user_quests SET q_description=replace(q_description,'в {channel}','{channel}') WHERE q_description LIKE '%в {channel}%'"
    )
