import discord
from discord.ext import commands, tasks
from discord import app_commands
import aiosqlite
import os
import shutil
import io
import datetime
from pathlib import Path
from core.config import DB_PATH, DB_TIMEOUT

class Backup(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        
        # Папка для бэкапов (создается рядом с базой)
        self.backup_dir = DB_PATH.parent / "backups"
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        
        # Запускаем фоновую задачу
        self.daily_backup.start()

    def cog_unload(self):
        self.daily_backup.cancel()

    # --- ФОНОВАЯ ЗАДАЧА (КАЖДЫЙ ДЕНЬ) ---
    @tasks.loop(hours=24)
    async def daily_backup(self):
        # Ждем до 3:00 ночи (чтобы не нагружать бота днем)
        now = datetime.datetime.now()
        target_time = now.replace(hour=3, minute=0, second=0, microsecond=0)
        if now > target_time:
            target_time += datetime.timedelta(days=1)
        
        wait_seconds = (target_time - now).total_seconds()
        await discord.utils.sleep_until(target_time)

        # Делаем бэкап
        await self.create_backup_file()
        print(f"[BACKUP] Автоматический бэкап за {datetime.datetime.now().strftime('%Y-%m-%d')} создан.")

    # --- ЛОГИКА СОЗДАНИЯ И РОТАЦИИ ---
    async def create_backup_file(self):
        if not DB_PATH.exists():
            print("[BACKUP] Ошибка: Файл базы данных не найден!")
            return False

        # Имя файла: backup_2026-11-10.db
        today_str = datetime.datetime.now().strftime("%Y-%m-%d")
        backup_path = self.backup_dir / f"backup_{today_str}.db"

        try:
            # Копируем базу
            shutil.copy2(DB_PATH, backup_path)
            
            # Ротация: оставляем только 3 самых новых файла
            files = sorted(self.backup_dir.glob("backup_*.db"), key=os.path.getmtime)
            
            while len(files) > 3:
                oldest_file = files.pop(0)
                os.remove(oldest_file)
                print(f"[BACKUP] Удален старый бэкап: {oldest_file.name}")
                
            return True
        except Exception as e:
            print(f"[BACKUP] Ошибка при создании бэкапа: {e}")
            return False

    # --- РУЧНОЙ БЭКАП (АДМИН) ---
    @app_commands.command(name="backup", description="Создать бэкап базы данных вручную и скачать его (Админ)")
    @app_commands.default_permissions(administrator=True)
    async def manual_backup(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        
        if not DB_PATH.exists():
            await interaction.followup.send("❌ Файл базы данных не найден!", ephemeral=True)
            return

        try:
            # Копируем во временный файл для отправки
            temp_path = self.backup_dir / "temp_send.db"
            shutil.copy2(DB_PATH, temp_path)
            
            with open(temp_path, "rb") as f:
                file = discord.File(io.BytesIO(f.read()), filename=f"economy_backup_{datetime.datetime.now().strftime('%Y-%m-%d_%H-%M')}.db")
            
            await interaction.followup.send("✅ Ручной бэкап готов! Сохраните его себе.", file=file, ephemeral=True)
            
            # Удаляем временный файл
            os.remove(temp_path)
        except Exception as e:
            await interaction.followup.send(f"❌ Ошибка: {e}", ephemeral=True)

async def setup(bot):
    await bot.add_cog(Backup(bot))