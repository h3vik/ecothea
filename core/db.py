import aiosqlite
import logging
from core.config import DB_PATH, DB_TIMEOUT

log = logging.getLogger("ecothea.db")

async def init_db():
    from core import economy3
    log.info("Инициализация базы данных...")
    
    async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
        await economy3.backup(db, DB_PATH)
        # 🚀 ОПТИМИЗАЦИЯ: WAL-режим для предотвращения блокировок при 400+ людях
        await db.execute("PRAGMA journal_mode=WAL;")
        await db.execute("PRAGMA synchronous=NORMAL;")
        
        # --- СОЗДАНИЕ ТАБЛИЦ ---
        await db.execute("""
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                balance INTEGER DEFAULT 0,
                bank_balance INTEGER DEFAULT 0,
                last_daily REAL DEFAULT 0,
                last_work REAL DEFAULT 0,
                last_rob REAL DEFAULT 0,
                last_chat_reward REAL DEFAULT 0,
                donated INTEGER DEFAULT 0,
                donate_boost_until REAL DEFAULT 0,
                last_donate REAL DEFAULT 0,
                tickets INTEGER DEFAULT 0,
                bj_plays_today INTEGER DEFAULT 0,
                last_bj_date TEXT DEFAULT '',
                ttt_wins_today INTEGER DEFAULT 0,
                last_ttt_date TEXT DEFAULT '',
                notify_quests INTEGER DEFAULT 0,
                roulette_plays_today INTEGER DEFAULT 0,
                last_roulette_date TEXT DEFAULT ''
            )
        """)
        
        await db.execute("""
            CREATE TABLE IF NOT EXISTS settings (
                id INTEGER PRIMARY KEY DEFAULT 1,
                currency_name TEXT DEFAULT 'Ала-коины',
                currency_symbol TEXT DEFAULT '🪙',
                daily_reward INTEGER DEFAULT 500,
                work_reward INTEGER DEFAULT 150,
                rob_cooldown INTEGER DEFAULT 1814400,
                work_min_percent INTEGER DEFAULT 80,
                work_max_percent INTEGER DEFAULT 120,
                work_lucky_chance INTEGER DEFAULT 5,
                work_lucky_multiplier INTEGER DEFAULT 3,
                chat_min_reward INTEGER DEFAULT 250,
                chat_max_reward INTEGER DEFAULT 350,
                chat_cooldown INTEGER DEFAULT 60,
                chat_case_chance REAL DEFAULT 2.0,
                chat_case_id INTEGER,
                boost_multiplier INTEGER DEFAULT 200,
                boost_mult_min INTEGER DEFAULT 150,
                boost_duration INTEGER DEFAULT 24,
                donate_min_amount INTEGER DEFAULT 1000,
                donate_max_amount INTEGER DEFAULT 100000,
                jackpot_chance INTEGER DEFAULT 1,
                jackpot_min INTEGER DEFAULT 1000,
                jackpot_role_id INTEGER,
                bj_min_bet INTEGER DEFAULT 100,
                bj_max_bet INTEGER DEFAULT 50000,
                bj_daily_limit INTEGER DEFAULT 10,
                ttt_daily_limit INTEGER DEFAULT 5,
                ttt_min_bet INTEGER DEFAULT 100,
                ttt_max_bet INTEGER DEFAULT 10000
            )
        """)
        
        await db.execute("""
            CREATE TABLE IF NOT EXISTS shop_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT UNIQUE,
                price INTEGER,
                role_id INTEGER,
                add_balance INTEGER,
                message TEXT,
                is_key INTEGER DEFAULT 0,
                image_url TEXT,
                is_protected INTEGER DEFAULT 0
            )
        """)

        await db.execute("""
            CREATE TABLE IF NOT EXISTS inventory (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER,
                item_id INTEGER,
                FOREIGN KEY(item_id) REFERENCES shop_items(id)
            )
        """)

        await db.execute("""
            CREATE TABLE IF NOT EXISTS role_multipliers (
                role_id INTEGER PRIMARY KEY,
                multiplier INTEGER DEFAULT 100
            )
        """)

        await db.execute("""
            CREATE TABLE IF NOT EXISTS cases (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT UNIQUE,
                price INTEGER,
                image_url TEXT,
                req_key_id INTEGER DEFAULT NULL,
                category TEXT DEFAULT 'base',
                description TEXT DEFAULT ''
            )
        """)

        await db.execute("""
            CREATE TABLE IF NOT EXISTS case_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                case_id INTEGER,
                item_type TEXT,
                amount_min INTEGER DEFAULT 0,
                amount_max INTEGER DEFAULT 0,
                role_id INTEGER,
                item_id INTEGER,
                weight INTEGER,
                FOREIGN KEY(case_id) REFERENCES cases(id)
            )
        """)

        await db.execute("""
            CREATE TABLE IF NOT EXISTS jackpot (
                id INTEGER PRIMARY KEY DEFAULT 1,
                amount INTEGER DEFAULT 1000
            )
        """)

        # 🚀 ОБЩИЙ ФОНД СЕРВЕРА (раньше создавалась только в cogs/economy.py,
        # поэтому на чистой установке /admin падал в дефолты, пока ког не отработает)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS server_fund (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                current_amount INTEGER DEFAULT 0,
                goal_amount INTEGER DEFAULT 100000,
                bonus_mult INTEGER DEFAULT 150,
                duration_hours INTEGER DEFAULT 6,
                mult_label TEXT DEFAULT '1.5x',
                buff_until REAL DEFAULT 0
            )
        """)

        await db.execute("""
            CREATE TABLE IF NOT EXISTS user_quests (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER,
                quest_type TEXT,
                progress INTEGER DEFAULT 0,
                target INTEGER,
                reward INTEGER DEFAULT 0,
                reward_role_id INTEGER DEFAULT NULL,
                period TEXT DEFAULT 'daily',
                is_completed INTEGER DEFAULT 0,
                last_reset TEXT DEFAULT ''
            )
        """)

        await db.execute("""
            CREATE TABLE IF NOT EXISTS quest_templates (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                quest_type TEXT,
                title TEXT,
                description TEXT,
                min_target INTEGER,
                max_target INTEGER,
                reward_min INTEGER,
                reward_max INTEGER,
                reward_role_id INTEGER DEFAULT NULL,
                period TEXT DEFAULT 'daily'
            )
        """)

        # 🚀 Таблица истории сезонов
        await db.execute("""
            CREATE TABLE IF NOT EXISTS season_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                season_id TEXT,
                user_id INTEGER,
                username TEXT,
                balance INTEGER,
                date TEXT
            )
        """)
        
        # --- ДЕФОЛТНЫЕ ЗНАЧЕНИЯ ---
        async with db.execute("SELECT COUNT(*) FROM settings") as cursor:
            count = (await cursor.fetchone())[0]
            if count == 0:
                await db.execute("INSERT INTO settings (id) VALUES (1)")
                
        async with db.execute("SELECT COUNT(*) FROM jackpot") as cursor:
            count = (await cursor.fetchone())[0]
            if count == 0:
                await db.execute("INSERT INTO jackpot (id, amount) VALUES (1, 1000)")

        # --- МИГРАЦИИ ---
        async with db.execute("PRAGMA table_info(users)") as cursor:
            columns = [col[1] for col in await cursor.fetchall()]
            if "donate_boost_until" not in columns: await db.execute("ALTER TABLE users ADD COLUMN donate_boost_until REAL DEFAULT 0")
            if "last_donate" not in columns: await db.execute("ALTER TABLE users ADD COLUMN last_donate REAL DEFAULT 0")
            if "bank_balance" not in columns: await db.execute("ALTER TABLE users ADD COLUMN bank_balance INTEGER DEFAULT 0")
            if "tickets" not in columns: await db.execute("ALTER TABLE users ADD COLUMN tickets INTEGER DEFAULT 0")
            if "bj_plays_today" not in columns: await db.execute("ALTER TABLE users ADD COLUMN bj_plays_today INTEGER DEFAULT 0")
            if "last_bj_date" not in columns: await db.execute("ALTER TABLE users ADD COLUMN last_bj_date TEXT DEFAULT ''")
            if "ttt_wins_today" not in columns: await db.execute("ALTER TABLE users ADD COLUMN ttt_wins_today INTEGER DEFAULT 0")
            if "last_ttt_date" not in columns: await db.execute("ALTER TABLE users ADD COLUMN last_ttt_date TEXT DEFAULT ''")
            if "notify_quests" not in columns: await db.execute("ALTER TABLE users ADD COLUMN notify_quests INTEGER DEFAULT 0")
            if "donate_boost_mult" not in columns: await db.execute("ALTER TABLE users ADD COLUMN donate_boost_mult INTEGER DEFAULT 0")    
            # НАШИ ДОБАВЛЕНИЯ
            if "is_invisible" not in columns: await db.execute("ALTER TABLE users ADD COLUMN is_invisible INTEGER DEFAULT 0")
            if "has_paid_debt" not in columns: await db.execute("ALTER TABLE users ADD COLUMN has_paid_debt INTEGER DEFAULT 0")
            # 🚀 МЕХАНИКА СИМБИОЗА
            if "parasite_earned" not in columns: await db.execute("ALTER TABLE users ADD COLUMN parasite_earned INTEGER DEFAULT 0")
            if "has_parasite_role_ever" not in columns: await db.execute("ALTER TABLE users ADD COLUMN has_parasite_role_ever INTEGER DEFAULT 0")
            # 🚀 МОНЕТКА (СТАТИСТИКА)
            if "coinflip_plays_today" not in columns: await db.execute("ALTER TABLE users ADD COLUMN coinflip_plays_today INTEGER DEFAULT 0")
            if "last_coinflip_date" not in columns: await db.execute("ALTER TABLE users ADD COLUMN last_coinflip_date TEXT DEFAULT ''")
            # 🚀 РУЛЕТКА (ОТДЕЛЬНЫЙ ДНЕВНОЙ ЛИМИТ)
            if "roulette_plays_today" not in columns: await db.execute("ALTER TABLE users ADD COLUMN roulette_plays_today INTEGER DEFAULT 0")
            if "last_roulette_date" not in columns: await db.execute("ALTER TABLE users ADD COLUMN last_roulette_date TEXT DEFAULT ''")
            # 🚀 ОБЩАЯ СТАТИСТИКА ИГР (ЕСЛИ НУЖНО)
            if "total_bj_played" not in columns: await db.execute("ALTER TABLE users ADD COLUMN total_bj_played INTEGER DEFAULT 0")
            if "total_ttt_played" not in columns: await db.execute("ALTER TABLE users ADD COLUMN total_ttt_played INTEGER DEFAULT 0")
            if "total_pvp_played" not in columns: await db.execute("ALTER TABLE users ADD COLUMN total_pvp_played INTEGER DEFAULT 0")
            # 🚀 СТАТИСТИКА, КОТОРУЮ ЧИТАЮТ /balance И /cases
            # (раньше не создавалась нигде: колонка жила только в ручной БД)
            if "cases_opened" not in columns: await db.execute("ALTER TABLE users ADD COLUMN cases_opened INTEGER DEFAULT 0")
            if "jackpots_won" not in columns: await db.execute("ALTER TABLE users ADD COLUMN jackpots_won INTEGER DEFAULT 0")
            # 🚀 ЗОЛОТОЙ БОУСТ БЕГЛЯКА (читается в /balance, писался только ког'ом)
            if "beggar_golden_boost_until" not in columns: await db.execute("ALTER TABLE users ADD COLUMN beggar_golden_boost_until REAL DEFAULT 0")

        async with db.execute("PRAGMA table_info(settings)") as cursor:
            columns = [col[1] for col in await cursor.fetchall()]
            if "boost_multiplier" not in columns: await db.execute("ALTER TABLE settings ADD COLUMN boost_multiplier INTEGER DEFAULT 200")
            if "boost_mult_min" not in columns: await db.execute("ALTER TABLE settings ADD COLUMN boost_mult_min INTEGER DEFAULT 150")
            if "boost_duration" not in columns: await db.execute("ALTER TABLE settings ADD COLUMN boost_duration INTEGER DEFAULT 24")
            if "donate_min_amount" not in columns: await db.execute("ALTER TABLE settings ADD COLUMN donate_min_amount INTEGER DEFAULT 1000")
            if "donate_max_amount" not in columns: await db.execute("ALTER TABLE settings ADD COLUMN donate_max_amount INTEGER DEFAULT 100000")
            if "jackpot_chance" not in columns: await db.execute("ALTER TABLE settings ADD COLUMN jackpot_chance INTEGER DEFAULT 1")
            if "jackpot_min" not in columns: await db.execute("ALTER TABLE settings ADD COLUMN jackpot_min INTEGER DEFAULT 1000")
            if "jackpot_role_id" not in columns: await db.execute("ALTER TABLE settings ADD COLUMN jackpot_role_id INTEGER")
            if "chat_case_chance" not in columns: await db.execute("ALTER TABLE settings ADD COLUMN chat_case_chance REAL DEFAULT 2.0")
            if "chat_case_id" not in columns: await db.execute("ALTER TABLE settings ADD COLUMN chat_case_id INTEGER")
            if "bj_min_bet" not in columns: await db.execute("ALTER TABLE settings ADD COLUMN bj_min_bet INTEGER DEFAULT 100")
            if "bj_max_bet" not in columns: await db.execute("ALTER TABLE settings ADD COLUMN bj_max_bet INTEGER DEFAULT 50000")
            if "bj_daily_limit" not in columns: await db.execute("ALTER TABLE settings ADD COLUMN bj_daily_limit INTEGER DEFAULT 10")
            if "ttt_daily_limit" not in columns: await db.execute("ALTER TABLE settings ADD COLUMN ttt_daily_limit INTEGER DEFAULT 5")
            if "ttt_min_bet" not in columns: await db.execute("ALTER TABLE settings ADD COLUMN ttt_min_bet INTEGER DEFAULT 100")
            if "ttt_max_bet" not in columns: await db.execute("ALTER TABLE settings ADD COLUMN ttt_max_bet INTEGER DEFAULT 10000")
            
            # 🚀 НОВЫЕ МИГРАЦИИ ДЛЯ PVP И РУЛЕТКИ
            if "bj_pvp_min_bet" not in columns: await db.execute("ALTER TABLE settings ADD COLUMN bj_pvp_min_bet INTEGER DEFAULT 100")
            if "bj_pvp_max_bet" not in columns: await db.execute("ALTER TABLE settings ADD COLUMN bj_pvp_max_bet INTEGER DEFAULT 50000")
            if "bj_pvp_daily_limit" not in columns: await db.execute("ALTER TABLE settings ADD COLUMN bj_pvp_daily_limit INTEGER DEFAULT 10")
            
            if "ttt_pvp_min_bet" not in columns: await db.execute("ALTER TABLE settings ADD COLUMN ttt_pvp_min_bet INTEGER DEFAULT 100")
            if "ttt_pvp_max_bet" not in columns: await db.execute("ALTER TABLE settings ADD COLUMN ttt_pvp_max_bet INTEGER DEFAULT 50000")
            if "ttt_pvp_daily_limit" not in columns: await db.execute("ALTER TABLE settings ADD COLUMN ttt_pvp_daily_limit INTEGER DEFAULT 5")
            
            if "roulette_min_bet" not in columns: await db.execute("ALTER TABLE settings ADD COLUMN roulette_min_bet INTEGER DEFAULT 100")
            if "roulette_max_bet" not in columns: await db.execute("ALTER TABLE settings ADD COLUMN roulette_max_bet INTEGER DEFAULT 50000")
            if "roulette_daily_limit" not in columns: await db.execute("ALTER TABLE settings ADD COLUMN roulette_daily_limit INTEGER DEFAULT 20")

            # 🚀 МОНЕТКА (НАСТРОЙКИ)
            if "coinflip_min_bet" not in columns: await db.execute("ALTER TABLE settings ADD COLUMN coinflip_min_bet INTEGER DEFAULT 100")
            if "coinflip_max_bet" not in columns: await db.execute("ALTER TABLE settings ADD COLUMN coinflip_max_bet INTEGER DEFAULT 50000")
            if "coinflip_daily_limit" not in columns: await db.execute("ALTER TABLE settings ADD COLUMN coinflip_daily_limit INTEGER DEFAULT 20")

            # 🚀 ДЛЯ КЕЙСОВ ЗА АКТИВНОСТЬ (ЕСЛИ НУЖНО)
            if "chat_case_chance" not in columns: await db.execute("ALTER TABLE settings ADD COLUMN chat_case_chance REAL DEFAULT 2.0")
            if "chat_case_id" not in columns: await db.execute("ALTER TABLE settings ADD COLUMN chat_case_id INTEGER")
            
            # 🚀 ГОЛОСОВОЙ РЕЙД (НАСТРОЙКИ ХРАНЯТ В SETTINGS)
            # читается voice-когом; на чистой установке колонки не было нигде
            if "voice_reward_amount" not in columns: await db.execute("ALTER TABLE settings ADD COLUMN voice_reward_amount INTEGER DEFAULT 300")
            if "voice_reward_interval" not in columns: await db.execute("ALTER TABLE settings ADD COLUMN voice_reward_interval INTEGER DEFAULT 600")
                
        async with db.execute("PRAGMA table_info(user_quests)") as cursor:
            columns = [col[1] for col in await cursor.fetchall()]
            if "reward" not in columns: await db.execute("ALTER TABLE user_quests ADD COLUMN reward INTEGER DEFAULT 0")
            if "period" not in columns: await db.execute("ALTER TABLE user_quests ADD COLUMN period TEXT DEFAULT 'daily'")
            if "reward_role_id" not in columns: await db.execute("ALTER TABLE user_quests ADD COLUMN reward_role_id INTEGER DEFAULT NULL")
            if "template_id" not in columns: await db.execute("ALTER TABLE user_quests ADD COLUMN template_id INTEGER DEFAULT NULL")
            if "channel_id" not in columns: await db.execute("ALTER TABLE user_quests ADD COLUMN channel_id INTEGER DEFAULT NULL")
            if "is_golden" not in columns: await db.execute("ALTER TABLE user_quests ADD COLUMN is_golden INTEGER DEFAULT 0")

        async with db.execute("PRAGMA table_info(quest_templates)") as cursor:
            columns = [col[1] for col in await cursor.fetchall()]
            if "reward_role_id" not in columns: await db.execute("ALTER TABLE quest_templates ADD COLUMN reward_role_id INTEGER DEFAULT NULL")
            if "channel_id" not in columns: await db.execute("ALTER TABLE quest_templates ADD COLUMN channel_id INTEGER DEFAULT NULL")

        async with db.execute("PRAGMA table_info(case_items)") as cursor:
            columns = [col[1] for col in await cursor.fetchall()]
            if "amount_min" not in columns: await db.execute("ALTER TABLE case_items ADD COLUMN amount_min INTEGER DEFAULT 0")
            if "amount_max" not in columns: await db.execute("ALTER TABLE case_items ADD COLUMN amount_max INTEGER DEFAULT 0")
            if "item_id" not in columns: await db.execute("ALTER TABLE case_items ADD COLUMN item_id INTEGER")

        # 🚀 МИГРАЦИЯ ДЛЯ КАТЕГОРИЙ КЕЙСОВ
        async with db.execute("PRAGMA table_info(cases)") as cursor:
            columns = [col[1] for col in await cursor.fetchall()]
            if "req_key_id" not in columns: await db.execute("ALTER TABLE cases ADD COLUMN req_key_id INTEGER DEFAULT NULL")
            if "category" not in columns: await db.execute("ALTER TABLE cases ADD COLUMN category TEXT DEFAULT 'base'")
            # 🚀 ОПИСАНИЕ КЕЙСА (читалось в cogs/cases.py, но в схеме не было)
            if "description" not in columns: await db.execute("ALTER TABLE cases ADD COLUMN description TEXT DEFAULT ''")

        async with db.execute("PRAGMA table_info(shop_items)") as cursor:
            columns = [col[1] for col in await cursor.fetchall()]
            if "is_key" not in columns: await db.execute("ALTER TABLE shop_items ADD COLUMN is_key INTEGER DEFAULT 0")
            if "image_url" not in columns: await db.execute("ALTER TABLE shop_items ADD COLUMN image_url TEXT")
            if "is_protected" not in columns: await db.execute("ALTER TABLE shop_items ADD COLUMN is_protected INTEGER DEFAULT 0")
            if "stock" not in columns: await db.execute("ALTER TABLE shop_items ADD COLUMN stock INTEGER DEFAULT NULL")
            if "expires_at" not in columns: await db.execute("ALTER TABLE shop_items ADD COLUMN expires_at REAL DEFAULT NULL")

        await db.commit()
        # PvP and solo have independently configured daily limits.
        fields = {r[1] for r in await db.execute_fetchall("PRAGMA table_info(users)")}
        for game in ("bj", "ttt"):
            if f"{game}_pvp_plays_today" not in fields:
                await db.execute(f"ALTER TABLE users ADD COLUMN {game}_pvp_plays_today INTEGER DEFAULT 0")
            if f"last_{game}_pvp_date" not in fields:
                await db.execute(f"ALTER TABLE users ADD COLUMN last_{game}_pvp_date TEXT DEFAULT ''")

        await db.execute("CREATE TABLE IF NOT EXISTS case_boosts(user_id INTEGER,mult INTEGER,expires REAL)")
        await db.execute("CREATE INDEX IF NOT EXISTS idx_case_boosts ON case_boosts(user_id,expires)")
        await db.execute("CREATE INDEX IF NOT EXISTS idx_case_expiry ON case_boosts(expires)")
        # Current claims are counted directly. Archive them exactly once upon removal.
        await db.execute("CREATE TABLE IF NOT EXISTS quest_history(user_id INTEGER PRIMARY KEY,total INTEGER NOT NULL)")
        await db.execute("""CREATE TRIGGER IF NOT EXISTS archive_quest_claim
            AFTER DELETE ON user_quests WHEN OLD.is_completed=2
            BEGIN
                INSERT INTO quest_history(user_id,total) VALUES(OLD.user_id,1)
                ON CONFLICT(user_id) DO UPDATE SET total=total+1;
            END""")
        await db.execute("CREATE INDEX IF NOT EXISTS idx_quests_user_period ON user_quests(user_id,period,quest_type)")
        await db.execute("CREATE INDEX IF NOT EXISTS idx_templates_period ON quest_templates(period)")
        await db.commit()
        from core.quest_schema import migrate
        default_templates = [
            ("casino", "🎰 Азартный", "Сыграйте {target} раз в казино", 3, 5, 2400, 4000, "daily"),
            ("work", "💼 Работяга", "Сделайте {target} раз `/work`", 2, 5, 2000, 5000, "daily"),
            ("earn", "💰 Экономист", "Заработайте {target} монет", 3000, 5000, 1800, 3000, "daily"),
            ("case", "📦 Коллекционер", "Откройте {target} шт. кейсов", 1, 3, 3000, 9000, "daily"),
            ("donate", "❤️ Меценат", "Пожертвуйте {target} монет", 3000, 5000, 1800, 3000, "daily"),
            ("bank", "🏦 Богач", "Положите {target} монет в банк", 5000, 10000, 3000, 6000, "daily"),
            ("daily", "🎁 Ежедневный", "Получите ежедневную награду `/daily`", 1, 1, 1500, 1500, "daily")
        ]
        await migrate(db, default_templates)
        await db.commit()
        await economy3.migrate(db)
        await db.commit()
        from core.season import migrate as seasonal_update
        await seasonal_update(db)
        await db.commit()
        from core.exchange import migrate as exchange_update
        await exchange_update(db)
        from core import specs
        await specs.init(db)
        from core import pirate
        await pirate.init(db)
        await db.execute("""CREATE TABLE IF NOT EXISTS profile_counts(
            uid INTEGER, season INTEGER, shifts INTEGER DEFAULT 0, contracts INTEGER DEFAULT 0,
            PRIMARY KEY(uid,season)) WITHOUT ROWID""")
        await db.execute("""CREATE TABLE IF NOT EXISTS profile_style(
            guild INTEGER, uid INTEGER, settings TEXT NOT NULL, PRIMARY KEY(guild,uid))""")
        # Only store hours with changes; a transfer within the wallet is neutral.
        await db.execute("""CREATE TABLE IF NOT EXISTS profile_hours(
            uid INTEGER, hour INTEGER, total INTEGER NOT NULL,
            PRIMARY KEY(uid,hour)) WITHOUT ROWID""")
        await db.execute("""CREATE TRIGGER IF NOT EXISTS profile_hourly
            AFTER UPDATE OF balance,bank_balance ON users
            WHEN NEW.eco_source IS NOT 'wipe' AND
              NEW.balance+coalesce(NEW.bank_balance,0) != OLD.balance+coalesce(OLD.bank_balance,0)
            BEGIN
              INSERT INTO profile_hours VALUES(NEW.user_id,CAST(strftime('%s','now') AS INTEGER)/3600,
                  NEW.balance+coalesce(NEW.bank_balance,0))
              ON CONFLICT(uid,hour) DO UPDATE SET total=excluded.total;
            END""")
        await db.execute("""CREATE TRIGGER IF NOT EXISTS profile_prune
            AFTER INSERT ON profile_hours BEGIN
              DELETE FROM profile_hours WHERE uid=NEW.uid AND hour<NEW.hour-23;
            END""")
        await db.execute("""CREATE TRIGGER IF NOT EXISTS profile_clear_hours
            AFTER DELETE ON users BEGIN DELETE FROM profile_hours WHERE uid=OLD.user_id; END""")
        await db.execute("""CREATE TRIGGER IF NOT EXISTS profile_wipe_hours
            AFTER UPDATE OF balance,bank_balance ON users WHEN NEW.eco_source='wipe'
            BEGIN DELETE FROM profile_hours WHERE uid=NEW.user_id; END""")
        from core.profile_history import recover
        await recover(db)
        await db.execute("CREATE INDEX IF NOT EXISTS profile_flows ON eco_flows(uid,day)")
        log.info("Таблицы пиратских жетонов проверены в %s", DB_PATH)
        await db.commit()
    log.info("База данных готова к работе.")
