import sys
import asyncio
import logging
from discord.ext import commands
from discord import app_commands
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

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s"
)
log = logging.getLogger("ecothea")


class EcotheaBot(commands.Bot):
    def __init__(self):
        super().__init__(command_prefix="!", intents=discord.Intents.all())
        self.tree.on_error = self.on_app_command_error

    async def on_app_command_error(self, interaction: discord.Interaction, error: app_commands.AppCommandError):
        original_error = getattr(error, "original", error)
        log.error(
            "Ошибка slash-команды (пользователь %s, команда %s): %s",
            getattr(interaction.user, "id", "unknown"),
            getattr(getattr(interaction, "command", None), "qualified_name", "unknown"),
            original_error,
            exc_info=(type(original_error), original_error, original_error.__traceback__)
        )

        # Истёкший interaction (10062) уже нельзя подтвердить повторно.
        # Не пытаемся отправлять второй initial response: это вызывает 40060.
        if isinstance(original_error, discord.NotFound) and getattr(original_error, "code", None) == 10062:
            log.warning("Interaction истёк до ответа Discord; повторное уведомление отправить нельзя.")
            return

        message = "❌ При выполнении команды произошла ошибка. Попробуйте ещё раз позже."
        try:
            if interaction.response.is_done():
                await interaction.followup.send(message, ephemeral=True)
            else:
                await interaction.response.send_message(message, ephemeral=True)
        except discord.NotFound:
            log.warning("Не удалось уведомить пользователя: interaction уже истёк.")
        except discord.HTTPException:
            log.exception("Не удалось отправить пользователю сообщение об ошибке команды")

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
            "cogs.coinflip",
            "cogs.special_items",
            "cogs.special_items_admin",
            "cogs.yearly_stats",  # Статистика Ecothea Wrapped
            "cogs.tribune"  # Голосовая трибуна
        ]
        
        failed_cogs = []
        for cog in cogs_to_load:
            try:
                await self.load_extension(cog)
                log.info("Cog загружен: %s", cog)
            except Exception as e:
                if "already loaded" in str(e).lower():
                    log.info("Cog уже загружен, пропускаем: %s", cog)
                else:
                    failed_cogs.append(cog)
                    log.exception("Не удалось загрузить cog: %s", cog)

        if failed_cogs:
            log.error("Бот запущен не со всеми модулями. Ошибки загрузки: %s", ", ".join(failed_cogs))
        else:
            log.info("Все cog-модули успешно загружены.")

        # 3. Синхронизация команд для НЕСКОЛЬКИХ серверов (мгновенно)
        GUILD_IDS = [
            1389288529095426109,  # Твой тестовый сервер
            1268643259844919326,  # Алатея
        ]
        
        # Guild sync removes obsolete guild commands. Reconcile only the two
        # named global slash commands, leaving other integrations untouched.
        self.tree.remove_command("ping")
        try:
            for cmd in await self.tree.fetch_commands():
                if cmd.type != discord.AppCommandType.chat_input:
                    continue
                if cmd.name == "ping":
                    await cmd.delete()
                elif cmd.name == "reset_donate_cd" and (
                    cmd.default_member_permissions != discord.Permissions(administrator=True)
                    or cmd.dm_permission
                ):
                    await cmd.edit(default_member_permissions=discord.Permissions(administrator=True),
                                   dm_permission=False)
        except discord.HTTPException:
            log.exception("Не удалось обновить глобальные команды")

        print("Отправляю команды на синхронизацию в фон...")
        for guild_id in GUILD_IDS:
            guild = discord.Object(id=guild_id)
            self.tree.copy_global_to(guild=guild)
            self.tree.remove_command("ping", guild=guild)
            try:
                await self.tree.sync(guild=guild)
                print(f"  [+] Команды синхронизированы для сервера {guild_id}")
            except Exception:
                log.exception("Ошибка синхронизации команд для сервера %s", guild_id)

    async def on_ready(self):
        log.info("Бот %s в сети!", self.user)

async def main():
    bot = EcotheaBot()
    async with bot:
        await bot.start(TOKEN)

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nБот выключен.")
