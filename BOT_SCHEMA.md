# ECOTHEA — схема бота (для быстрого ориентира)

> Оптимизировано для чтения LLM. Только факты: ког → зачем → команды. Без кода.
> Все команды — **slash-only** (`/cmd`), подкоманд-групп нет, всё плоское.

## Архитектура
- `run.py` — точка входа, `commands.Bot(command_prefix="!", intents=discord.Intents.all())`. Глобальный хендлер `tree.on_error` → эфемерная заглушка «Попробуйте ещё раз позже». **Глобальной синхронизации нет**: в `setup_hook` хардкод `GUILD_IDS = [1389288529095426109 (тест), 1268643259844919326 (Алатея)]`, команды реплицируются через `copy_global_to` + `tree.sync(guild=...)`.
- `core/config.py` — env-конфиг. `core/db.py` — доступ к БД.
- `ui/` — **мёртвая директория**: `ui/settings_view.py` и `ui/__init__.py` имеют 0 байт и нигде не импортируются. Все 21 View-класс определены локально внутри когов (`quest_builder` — 4, `case_admin` — 3, `blackjack_pvp`/`games_pvp`/`season_admin` — по 2, остальные 8 файлов — по 1).
- Ког грузится через `load_extension("cogs.<name>")`; в каждом есть `async def setup(bot)`.
- БД: SQLite `data/economy.db` (+ `-wal`/`-shm` рядом; в `data/` лежит ещё `oldeco.db` — старая копия). **Сетевых/пуловых коннектов нет: коги открывают своё соединение сами** — 130 вызовов `aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT)` в 21 коге; каждый из них импортирует только `from core.config import DB_PATH, DB_TIMEOUT` и `core.db` не использует. `core/db.py` нужен `run.py` ровно ради `init_db()`. Живой `journal_mode=wal`, `foreign_keys=0`: единственный `PRAGMA` в проекте (`journal_mode=WAL`, `synchronous=NORMAL`, `core/db.py:12-13`) выполняется один раз на старте, а режим WAL записан в заголовке файла и дальше наследуется всеми остальными коннектами — принудительно его никто не выставляет. Таймаут = `DB_TIMEOUT` из env, **по умолчанию 30.0** (не 15).
- Команды ограничены `@app_commands.default_permissions(administrator=True)` ровно у 11 команд: `econf`, `addmoney`, `removemult`, `checkmult` (`admin.py`), `backup` (`backup.py`), `case_admin` (`case_admin.py`), `gameconf` (`game_admin.py`), `quest_builder`, `resetquests` (`quest_builder.py`), `seasonconf` (`season_admin.py`), `shop_admin` (`shop.py`). Прочие команды публичны; других декораторов прав (`app_commands.check`) в кодах нет.

## Ког-карта

Всего 22 кога + `__init__.py`, 34 slash-команды. Имена ниже — фактические (проверено по декораторам `@app_commands.command(name=...)`).

| Файл | Зачем | Slash-команда(ы) | ADMIN |
|---|---|---|---|
| `economy.py` | Ядро: доход, донат, переводы, фонд | `/daily` `/work` `/pay` `/donate` `/top_donate` `/fund` `/reset_donate_cd` (7) | нет |
| `profile.py` | Профиль/баланс пользователя | `/balance` (1) | нет |
| `leaderboard.py` | Топ сервера (View-переключатель) | `/top` (1) | нет |
| `inventory.py` | Инвентарь и использование предметов | `/inventory` `/use` (2) | нет |
| `shop.py` | Магазин + админка товаров | `/shop` `/shop_admin` (2) | `shop_admin` |
| `bank.py` | Банковские операции | `/bank` (1) | нет |
| `cases.py` | Кейсы, джекпот | `/cases` (1) | нет |
| `case_admin.py` | CRUD кейсов и наград | `/case_admin` (1) | да |
| `casino.py` | Блэкджек vs бот | `/blackjack` (1) | нет |
| `roulette.py` | Рулетка | `/roulette` (1) | нет |
| `coinflip.py` | Орёл/решка | `/coinflip` (1) | нет |
| `crimes.py` | Преступление/взлом (View-подтверждение) | `/rob` (1) | нет |
| `games.py` | Крестики-нолики vs бот | `/tictactoe` (1) | нет |
| `games_pvp.py` | PvP крестики-нолики + челленджи | `/tictactoe_pvp` (1) | нет |
| `blackjack_pvp.py` | PvP блэкджек + челленджи | `/blackjack_pvp` (1) | нет |
| `quests.py` | Просмотр/забор наград квестов | `/quests` (1) | нет |
| `quest_builder.py` | Конструктор квестов (View) + сброс | `/quest_builder` `/resetquests` (2) | оба |
| `game_admin.py` | Балансировка наград игр | `/gameconf` (1) | да |
| `season_admin.py` | Настройка сезона + история | `/seasonconf` `/season_history` (2) | `seasonconf` |
| `admin.py` | Экономика сервера: настройки, множители ролей | `/econf` `/addmoney` `/removemult` `/checkmult` (4) | все 4 |
| `backup.py` | Бэкап БД, `@tasks.loop(hours=24)` | `/backup` (1) | да |
| `chat_quests.py` | **Только листенер** `on_message`: прогресс `chat`-квестов | — (0) | n/a |

Неочевидное: `/pay` и `/donate` — разные механики (перевод vs донат-множитель); `/resetquests` в `quest_builder.py`, а не в `quests.py`; `/balance` живёт в `profile.py`, а не в `bank.py`; у `casino.py` единственная команда — `/blackjack` (слотов как отдельной команды нет).

## Типы квестов (`quest_type` в `user_quests`)
Конструктор (`quest_builder.py`) выдаёт **8** типов: `chat` (→ `chat_quests.py`), `work`, `earn`, `daily`, `bank`, `donate`, `case`, `casino` (→ `casino.py`, `coinflip.py`, `games.py`, `roulette.py`).
Периоды: `daily` / `weekly` / `monthly`. Статус `is_completed`: 0 — нет, 1 — выполнен но не забран, 2 — забран.
В `data/economy.db` сейчас встречаются только `bank`, `casino`, `earn`, `work` в `user_quests` и `bank`, `case`, `casino`, `daily`, `donate`, `earn`, `work` в `quest_templates` — типы `chat` и часть других ещё не заведены живыми данными, хотя код их поддерживает.

## Ключевые таблицы
`users` (26 колонок: balance, bank_balance, notify_quests, last_daily, last_work, last_rob, last_chat_reward, donated, **donate_boost_until**, last_donate, tickets, bj_plays_today/last_bj_date, ttt_wins_today/last_ttt_date, cases_opened, is_invisible, has_paid_debt, parasite_earned, has_parasite_role_ever, coinflip_plays_today/last_coinflip_date, total_bj_played, total_ttt_played, total_pvp_played) · `settings` (**не key/value, а 43 именованные колонки-настройки**: currency_name, currency_symbol, daily_reward, work_reward, rob_cooldown, work_min/max_percent, work_lucky_chance/multiplier, chat_min/max_reward, chat_cooldown, chat_case_chance/chat_case_id, boost_multiplier/boost_mult_min/boost_duration, donate_min/max_amount, jackpot_chance/min/role_id, bj_min/max_bet, bj_daily_limit, ttt_daily_limit, ttt_min/max_bet, voice_reward_amount/interval, bj_pvp_*, ttt_pvp_*, roulette_*, coinflip_min/max_bet, coinflip_daily_limit) · `user_quests` (13 колонок: + channel_id, template_id, is_golden) · `quest_templates` (11) · `shop_items` (11) · `inventory` (3) · `cases` (7), `case_items` (8) · `jackpot` (2) · `role_multipliers` (2) · `season_history` (6, `CREATE TABLE IF NOT EXISTS` продублировано в `core/db.py:167` и `cogs/season_admin.py:108`) · `server_fund` (создаётся лениво в `economy.py`, в `data/economy.db` пока отсутствует). **Таблицы `daily_rewards` не существует** — дневной клим хранится в колонке `users.last_daily`. `PRAGMA foreign_keys` нигде не включается (= 0), связь `user_quests.template_id → quest_templates.id` держится только логикой кода.

## Инварианты, которые нельзя ломать
1. **Все** `aiosqlite.connect` идут с `timeout=DB_TIMEOUT` — не добавлять литералы `timeout=15`.
2. `/rob` (`crimes.py`) требует явного подтверждения в View (команд `/crime` и `/hack` в коде нет).
3. `[ADMIN]`-коги должны сохранять `default_permissions(administrator=True)` на каждой команде.
4. Новый тип квеста → обработчик в соответствующем коге + запись в `quest_templates`.

## Известные дефекты (найдено при сверке этого файла с кодом, НЕ исправлены)
- **Дубликат DDL `season_history`**: `CREATE TABLE IF NOT EXISTS` продублирован в `core/db.py:167` и `cogs/season_admin.py:108`. При расхождении колонок победит тот, что выполнится первым (`init_db()` → затем ког), и молча.
- **`PRAGMA foreign_keys` не включён нигде** (= 0 по умолчанию в SQLite), FK-ограничений фактически нет — только в объявлении схемы. Ссылки `user_quests.template_id → quest_templates.id`, `inventory.item_id → shop_items.id` держатся исключительно на коде.
- **Бэкап без учёта WAL**: `backup.py` делает `shutil.copy2(DB_PATH, …)` (авто — раз в 24 ч в `data/backups/`, ротация до 3 файлов; ручной `/backup` → временный `temp_send.db` → файл в чат). При активном WAL свежие коммиты могут лежать в `economy.db-wal`, а копируется только главный файл → бэкап потенциально несогласован/на несколько транзакций позади. Корректно — `VACUUM INTO` или чекпоинт перед копированием.
- **`backup.py` импортирует `aiosqlite`, но не использует** — единственный ког из 22, где БД не открывается вообще.
- **`ui/settings_view.py` и `ui/__init__.py` — 0 байт**, нигде не импортируются (см. раздел «Архитектура»).