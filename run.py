import sys
import asyncio
import discord
from discord.ext import commands

from core.logger import setup_logging

log = setup_logging()
log.info("Запуск процесса бота...")

try:
    from core.config import TOKEN
    from core.db import init_db
except ImportError as e:
    log.critical(f"Ошибка импорта: {e}")
    sys.exit(1)

if not TOKEN:
    log.critical("Ошибка: Токен не найден.")
    sys.exit(1)


class EcotheaBot(commands.Bot):
    def __init__(self):
        super().__init__(command_prefix="!", intents=discord.Intents.all())

    async def setup_hook(self):
        # 1. Инициализация БД
        log.info("Инициализация базы данных...")
        await init_db()

        # 2. Умная загрузка когов
        log.info("Загрузка когов...")
        cogs_to_load = [
            "cogs.economy",
            "cogs.admin",
            "cogs.shop",
            "cogs.crimes",
            "cogs.leaderboard",
            "cogs.bank",
            "cogs.cases",
            "cogs.case_admin",
            "cogs.inventory",
            "cogs.casino",
            "cogs.roulette",
            "cogs.game_admin",
            "cogs.quests",
            "cogs.quest_builder",
            "cogs.profile",
            "cogs.chat_quests",
            "cogs.season_admin",
            "cogs.blackjack_pvp",
            "cogs.games",           # Соло крестики-нолики
            "cogs.games_pvp",    # PvP крестики-нолики (если у тебя есть этот файл)
            "cogs.backup",
            "cogs.admin_lock",
            "cogs.coinflip"
        ]

        for cog in cogs_to_load:
            try:
                await self.load_extension(cog)
                log.info(f"  [+] {cog} загружен")
            except Exception as e:
                if "already loaded" in str(e).lower():
                    log.warning(f"  [~] {cog} уже загружен, пропускаем")
                else:
                    log.exception(f"  [!] ОШИБКА в {cog}: {e}")

        log.info("Все модули обработаны.")

        # 3. Синхронизация команд для НЕСКОЛЬКИХ серверов (мгновенно)
        GUILD_IDS = [
            1389288529095426109,  # Твой тестовый сервер
            1268643259844919326,  # Алатея
        ]

        log.info("Отправляю команды на синхронизацию в фон...")
        for guild_id in GUILD_IDS:
            guild = discord.Object(id=guild_id)
            self.tree.copy_global_to(guild=guild)
            try:
                await self.tree.sync(guild=guild)
                log.info(f"  [+] Команды синхронизированы для сервера {guild_id}")
            except Exception as e:
                log.exception(f"  [!] Ошибка синхронизации для {guild_id}: {e}")

    async def on_ready(self):
        log.info(f"✅ Бот {self.user} в сети!")


async def main():
    bot = EcotheaBot()
    async with bot:
        await bot.start(TOKEN)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        log.info("Бот выключен.")
```[cite: 4]

### Что сделать дальше
* **Сохрани оба файла** — положи `core/logger.py` в папку `core/` и замени содержимое `run.py` на код выше[cite: 4].
* **Включи буферизацию вывода** — добавь `ENV PYTHONUNBUFFERED=1` в `Dockerfile` или запускай через `python -u run.py`, чтобы строки сразу уходили в файл и консоль[cite: 4].
* **Пересобери и обнови контейнер** — после сборки обязательно нажми **«Обновить»** на хостинге, иначе останется старый контейнер[cite: 4].

Скинешь свежие строки из `bot.log`, как только запустишь обновлённый контейнер и проверишь команды?
