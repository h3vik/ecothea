import asyncio
import aiosqlite
import discord
from discord.ext import commands

from core.config import DB_PATH, DB_TIMEOUT
from core.quest_service import record_message


class ChatQuests(commands.Cog):
    """One serialized writer for messages, without a new thread per message."""

    def __init__(self, bot):
        self.bot = bot
        self.lock = asyncio.Lock()
        self.db = None

    async def cog_load(self):
        self.db = await aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT)
        await self.db.execute("PRAGMA synchronous=NORMAL")

    async def cog_unload(self):
        async with self.lock:
            if self.db:
                await self.db.close()
                self.db = None

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if not message.guild or message.author.bot or not message.content.strip():
            return
        async with self.lock:
            if not self.db:
                return
            try:
                notify = await record_message(self.db, message.author.id, message.channel.id, message.author)
                await self.db.commit()
            except BaseException:
                await self.db.rollback()
                raise
        if notify:
            await message.channel.send(
                f"🎉 {message.author.mention}, задание выполнено! Заберите награду в /quests.",
                delete_after=10,
            )


async def setup(bot):
    await bot.add_cog(ChatQuests(bot))
