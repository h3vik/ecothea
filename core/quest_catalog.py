"""Quest definitions. Numbers are unboosted targets, before calendar limits."""

from datetime import timedelta

LIMITS = {"daily": 5, "weekly": 4, "monthly": 3}
NAMES = {"daily": "День", "weekly": "Неделя", "monthly": "Месяц"}
RARITY = ("⚪ Обычный", "🟢 Необычный", "🔵 Редкий", "🟣 Эпический", "🟡 Легендарный")
WEIGHTS = (60, 25, 10, 4, 1)
RATES = (100, 125, 150, 200, 300)
EFFORT = (100, 110, 125, 140, 160)
PRICES = (0, 2500, 5000)
BASE = {"daily": 740, "weekly": 9500, "monthly": 36500}

# Group, name, instructions, targets (zero disables automatic generation for that period).
CATALOG = {
    "daily": ("Доход", "Ежедневный", "Ежедневные награды /daily - {target}", 1, 3, 10),
    "work": ("Работа", "Смена", "Смены через /work - {target}", 2, 7, 24),
    "earn": (
        "Доход",
        "Экономист",
        "Заработайте {target} монет",
        1800,
        9000,
        35000,
    ),
    "bank": ("Банк", "Копилка", "Внесите в банк {target} монет за один или несколько раз", 800, 5000, 20000),
    "donate": ("Банк", "Меценат", "Пожертвуйте в копилку {target} монет", 1500, 5000, 18000),
    "chat": ("Общение", "Разговор", "Количество сообщений {channel} - {target}", 12, 70, 260),
    "case": ("Предметы", "Коллекционер", "Откройте кейсы · {target}", 1, 2, 5),
    "casino": ("Игры", "Игровой зал", "Начните партии в любом режиме · {target}", 2, 5, 12),
    "work_success": ("Работа", "Профессионал", "Успешных смен - {target}", 1, 5, 18),
    "work_income": ("Работа", "Зарплата", "Заработайте через /work {target}", 200, 1100, 3600),
    "work_boost": ("Работа", "Продуктивность", "Успешные смены с усилением · {target}", 1, 2, 4),
    "work_lucky": ("Работа", "Счастливчик", "Золотые смены · {target}", 0, 0, 0),
    "work_return": ("Работа", "Второе дыхание", "Успешные смены сразу после неудачи · {target}", 0, 0, 0),
    "work_days": ("Работа", "Стабильность", "Дни с /work · {target}", 0, 3, 10),
    "work_streak": ("Работа", "Профсоюз", "Работайте несколько дней подряд · {target}", 0, 2, 4),
    "activity_days": (
        "Общение",
        "Завсегдатай",
        "Дней с активностью · {target}",
        0,
        4,
        12,
    ),
    "daily_streak": ("Доход", "Ритм", "Дней подряд с /daily · {target}", 0, 2, 4),
    "earn_unique_sources": (
        "Доход",
        "Разные пути",
        "Разные источники дохода из /work, /daily, чата, голоса и Паразита · {target}",
        2,
        3,
        3,
    ),
    "chat_income": ("Общение", "Голос чата", "Заработайте за текстовые сообщения {target}", 800, 4000, 16000),
    "chat_paid": ("Общение", "На связи", "Выплаты за сообщения в чате - {target}", 4, 20, 80),
    "chat_channels": ("Общение", "Везде свой", "Напишите в разных текстовых каналах · {target}", 2, 2, 3),
    "chat_days": ("Общение", "Постоянный гость", "Дни с сообщениями · {target}", 0, 3, 12),
    "voice_minutes": (
        "Общение",
        "Собеседник",
        "Минут в голосовых каналах - {target} (учитываются полные интервалы)",
        20,
        80,
        260,
    ),
    "voice_group": (
        "Общение",
        "Душа компании",
        "Активные минуты в голосе с четырьмя участниками, включая вас · {target}",
        0,
        20,
        60,
    ),
    "voice_income": ("Доход", "В эфире", "Получите за голосовую активность {target}", 300, 1800, 6000),
    "voice_days": ("Общение", "Клуб встреч", "Дни с голосовой наградой · {target}", 0, 2, 6),
    "social_mix": (
        "Общение",
        "Два формата",
        "Напишите в чат и получите награду за голосовое общение",
        2,
        2,
        2,
    ),
    "pay_unique": ("Банк", "Щедрая душа", "Разные получатели переводов от 100 монет · {target}", 0, 2, 4),
    "bank_days": ("Банк", "Финансовая привычка", "Дни со взносом от 100 монет в банк · {target}", 0, 2, 6),
    "donate_days": ("Банк", "На общее дело", "Дни с пожертвованиями · {target}", 0, 2, 5),
    "fund_finish": ("Банк", "Последний вклад", "Закройте цель фонда своим взносом · {target}", 0, 0, 0),
    "shop_spend": ("Предметы", "Покупатель", "Потратьте в магазине {target}", 1000, 3000, 8000),
    "shop_unique_buy": ("Предметы", "Новый ассортимент", "Купите разные товары · {target}", 0, 2, 3),
    "item_use": ("Предметы", "Экспериментатор", "Используйте предметы из инвентаря · {target}", 1, 2, 4),
    "key_use": ("Предметы", "Ключник", "Откройте кейсы ключами · {target}", 1, 2, 3),
    "case_unique": ("Предметы", "Исследователь", "Откройте разные виды кейсов · {target}", 0, 2, 3),
    "case_item": ("Предметы", "Сюрприз", "Получите предметы из кейсов · {target}", 0, 0, 0),
    "parasite_income": ("Доход", "Симбиоз", "Получите через Паразита {target}", 300, 1500, 6000),
    "game_modes": ("Игры", "Универсал", "Сыграйте в разных режимах · {target}", 2, 3, 4),
    "pvp_finish": ("Игры", "Дуэлянт", "Завершите PvP-партии · {target}", 0, 2, 5),
    "pvp_unique": ("Игры", "Новые соперники", "Завершите матчи против разных людей · {target}", 0, 2, 3),
    "pvp_win": ("Игры", "Чемпион", "Победы в PvP · {target}", 0, 0, 0),
    "pvp_draw": ("Игры", "Равные силы", "Ничьи в PvP · {target}", 0, 0, 0),
    "bj_21": ("Игры", "Двадцать одно", "Соберите 21 в соло-блэкджеке · {target}", 0, 0, 0),
    "ttt_win": ("Игры", "Стратег", "Победите в соло-крестиках · {target}", 0, 0, 0),
    "coin_sides": ("Игры", "Две стороны", "Выиграйте в монетку за обе стороны", 0, 0, 0),
    "roulette_win": ("Игры", "Точный расчёт", "Победы в рулетке · {target}", 0, 0, 0),
    "quest_complete": ("Доход", "Довести до конца", "Заберите награды других заданий · {target}", 2, 8, 24),
}

# Optional milestones never block a complete set. One bonus per player per day.
LUCK = {k for k, v in CATALOG.items() if not any(v[3:])}
UNIQUE = {
    "work_days",
    "activity_days",
    "earn_unique_sources",
    "chat_channels",
    "chat_days",
    "voice_days",
    "social_mix",
    "pay_unique",
    "bank_days",
    "donate_days",
    "shop_unique_buy",
    "case_unique",
    "game_modes",
    "pvp_unique",
    "coin_sides",
}
# name, hours, coins, goals
CONTRACTS = {
    "shift": ("Рабочая смена", 48, 6500, {"work_success": 9, "earn": 7000, "bank": 2500}),
    "club": ("Общественный деятель", 72, 7800, {"chat_paid": 40, "voice_minutes": 100, "donate": 2500}),
    "start": ("Первые шаги", 36, 3000, {"work": 3, "chat_paid": 10, "earn": 2400}),
    "capital": ("Финансовый план", 72, 9000, {"earn": 16000, "bank": 8000, "work": 12}),
}


def periods(now):
    monday = now - timedelta(days=now.weekday())
    return {
        "daily": now.strftime("%Y-%m-%d"),
        "weekly": monday.strftime("%Y-W%W"),
        "monthly": now.strftime("%Y-%m"),
    }


def deadlines(now):
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    return {
        "daily": start + timedelta(days=1),
        "weekly": start + timedelta(days=7 - now.weekday()),
        "monthly": (start.replace(day=1) + timedelta(days=32)).replace(day=1),
    }


def describe(kind, target, channel=None, custom=None):
    text = (custom or CATALOG[kind][2]).replace("в {channel}", "{channel}")
    return text.replace("{target}", f"{target:,}".replace(",", " ")).replace(
        "{channel}", f"в <#{channel}>" if channel else "на сервере"
    )
