import discord
from discord.ext import commands
import aiosqlite
from datetime import datetime
from core.config import DB_PATH, DB_TIMEOUT

class ChatQuests(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        # Игнорируем ботов
        if message.author.bot:
            return
            
        if len(message.content.strip()) < 1:
            return

        user_id = message.author.id
        today = datetime.now().strftime("%Y-%m-%d")

        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            # --- АВТОМИГРАЦИЯ (Добавляем колонку channel_id, если её нет) ---
            async with db.execute("PRAGMA table_info(user_quests)") as cursor:
                columns = [col[1] for col in await cursor.fetchall()]
                if "channel_id" not in columns:
                    await db.execute("ALTER TABLE user_quests ADD COLUMN channel_id INTEGER DEFAULT NULL")
                    await db.commit()
            # ------------------------------------------------------------------

            # Ищем ЛЮБОЙ активный квест на сообщения (не только на сегодня)
            async with db.execute("SELECT id, progress, target, is_completed, channel_id, period, last_reset FROM user_quests WHERE user_id = ? AND quest_type = 'chat' AND is_completed != 2", (user_id,)) as cursor:
                quests = await cursor.fetchall()
            
            if not quests:
                return

            for quest in quests:
                q_id, progress, target, is_completed, ch_id, period, last_reset = quest
                
                now = datetime.now()
                if period == "daily":
                    current_period = now.strftime("%Y-%m-%d")
                elif period == "weekly":
                    current_period = now.strftime("%Y-W%W")
                elif period == "monthly":
                    current_period = now.strftime("%Y-%m")
                else:
                    continue

                # Если квест просрочен, пропускаем его
                if last_reset != current_period:
                    continue
                
                # ПРОВЕРКА КАНАЛА
                if ch_id and message.channel.id != ch_id:
                    continue
                    
                if is_completed == 1: # Уже выполнен, но не забран
                    continue
                    
                progress += 1
                
                if progress >= target:
                    progress = target
                    is_completed = 1
                    await db.execute("UPDATE user_quests SET progress = ?, is_completed = ? WHERE id = ?", (progress, is_completed, q_id))
                    
                    # Уведомление
                    async with db.execute("SELECT notify_quests FROM users WHERE user_id = ?", (user_id,)) as u_cursor:
                        u_row = await u_cursor.fetchone()
                        if u_row and u_row[0] == 1:
                            try:
                                await message.channel.send(
                                    f"🎉 {message.author.mention}, вы выполнили квест! Зайдите в `/quests`, чтобы забрать награду.", 
                                    delete_after=10
                                )
                            except Exception:
                                pass
                else:
                    await db.execute("UPDATE user_quests SET progress = ? WHERE id = ?", (progress, q_id))
                
                await db.commit()

async def setup(bot):
    await bot.add_cog(ChatQuests(bot))