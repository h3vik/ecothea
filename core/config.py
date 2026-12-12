import os
from pathlib import Path
from dotenv import load_dotenv

# Загружаем .env (локально). На Bothost он просто не найдётся, и это нормально.
load_dotenv()

# --- ИНФОРМАЦИЯ О БОТЕ ---
BOT_NAME = "Ecothea"
SERVER_NAME = "Alathea"

# --- ТОКЕН ---
TOKEN = os.getenv("ECOTHEA_TOKEN")

# --- ПУТИ И БАЗЫ ДАННЫХ ---
# Если DATA_DIR не задан, используем папку ./data (для локальной разработки)
_data_dir_env = os.getenv("DATA_DIR")
if _data_dir_env:
    DATA_DIR = Path(_data_dir_env)
else:
    DATA_DIR = Path(__file__).parent.parent / "data"

# Создаем папку, если её нет
DATA_DIR.mkdir(parents=True, exist_ok=True)

# Пути к базам
DB_PATH = DATA_DIR / "economy.db"
STREAKS_DB_PATH = DATA_DIR / "streaks.db"  # БД стрик-бота (пока не используем, но путь фиксируем)

# 🚀 Сколько секунд SQLite ждёт освобождения блокировки перед DatabaseError.
# По умолчанию у sqlite3 timeout=5.0, из-за чего под нагрузкой (400+ юзеров)
# команда падала раньше 3-секундного окна Discord на interaction.
DB_TIMEOUT = float(os.getenv("DB_TIMEOUT", 30.0))

# --- КОНСТАНТЫ ЭКОНОМИКИ (базовые) ---
DEFAULT_CURRENCY_NAME = "Ала-коины"
DEFAULT_CURRENCY_SYMBOL = "<:coin:1437035174507581552>"
DEFAULT_DAILY_REWARD = 2500
DEFAULT_WORK_REWARD = 100