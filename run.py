import sys
import asyncio
import logging
from discord.ext import commands
import discord

try:
    from core.config import TOKEN
    from core.db import init_db
except ImportError as e:
    print(f"Ошибка импорта: {e}")
    sys.exit(1)

if not TOKEN:
    print("Ошибка: Токен не найден.")
    sys.exit(1)

logging.basicConfig(level=logging.INFO)

class EcotheaBot(commands.Bot):
    def __init__(self):
        super().__init__(command_prefix="!", intents=discord.Intents.all())

    async def setup_hook(self):
        # 1. Инициализация БД
        await init_db()

        # 2. Умная загрузка когов
        print("Загрузка когов...")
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
                print(f"  [+] {cog} загружен")
            except Exception as e:
                if "already loaded" in str(e).lower():
                    print(f"  [~] {cog} уже загружен, пропускаем")
                else:
                    print(f"  [!] ОШИБКА в {cog}: {e}")
                    
        print("Все модули обработаны.")

        # 3. Синхронизация команд для НЕСКОЛЬКИХ серверов (мгновенно)
        GUILD_IDS = [
            1389288529095426109,  # Твой тестовый сервер
            1268643259844919326,  # Алатея
        ]
        
        print("Отправляю команды на синхронизацию в фон...")
        for guild_id in GUILD_IDS:
            guild = discord.Object(id=guild_id)
            self.tree.copy_global_to(guild=guild)
            try:
                await self.tree.sync(guild=guild)
                print(f"  [+] Команды синхронизированы для сервера {guild_id}")
            except Exception as e:
                print(f"  [!] Ошибка синхронизации для {guild_id}: {e}")

    async def on_ready(self):
        print(f"\n✅ Бот {self.user} в сети!")

async def main():
    bot = EcotheaBot()
    async with bot:
        await bot.start(TOKEN)

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nБот выключен.")
