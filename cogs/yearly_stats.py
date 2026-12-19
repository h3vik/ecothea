import asyncio
import logging
from datetime import datetime, timedelta, timezone

import aiosqlite
import discord
from discord import app_commands
from discord.ext import commands

from core.config import DATA_DIR, DB_TIMEOUT

log = logging.getLogger("ecothea.wrapped")

YEAR = 2026
YEAR_START = int(datetime(YEAR, 1, 1, tzinfo=timezone.utc).timestamp())
YEAR_END = int(datetime(YEAR + 1, 1, 1, tzinfo=timezone.utc).timestamp())
DB_PATH = DATA_DIR / "wrapped_stats.db"
BATCH_SIZE = 500


class YearlyStats(commands.Cog):
    """Отдельный сборщик статистики Wrapped. Не использует экономическую БД."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._backfill_task: asyncio.Task | None = None
        self._backfill_lock = asyncio.Lock()
        self._backfill_status = {
            "running": False, "channel": "—", "channel_index": 0,
            "channel_total": 0, "scanned": 0, "inserted": 0,
            "channel_scanned": 0, "started_at": None, "last_progress": None,
        }

    async def cog_load(self):
        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            await db.execute("PRAGMA journal_mode=WAL")
            await db.execute("PRAGMA synchronous=NORMAL")
            await db.execute("""
                CREATE TABLE IF NOT EXISTS message_events (
                    message_id INTEGER PRIMARY KEY,
                    guild_id INTEGER NOT NULL,
                    channel_id INTEGER NOT NULL,
                    user_id INTEGER NOT NULL,
                    created_at INTEGER NOT NULL
                )
            """)
            await db.execute("""
                CREATE INDEX IF NOT EXISTS idx_wrapped_messages_year
                ON message_events(guild_id, created_at)
            """)
            await db.execute("""
                CREATE INDEX IF NOT EXISTS idx_wrapped_messages_user
                ON message_events(guild_id, user_id, created_at)
            """)
            await db.execute("""
                CREATE INDEX IF NOT EXISTS idx_wrapped_messages_channel
                ON message_events(guild_id, channel_id, created_at)
            """)
            await db.execute("""
                CREATE TABLE IF NOT EXISTS member_joins (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    guild_id INTEGER NOT NULL,
                    user_id INTEGER NOT NULL,
                    joined_at INTEGER NOT NULL,
                    UNIQUE(guild_id, user_id, joined_at)
                )
            """)
            await db.execute("""
                CREATE TABLE IF NOT EXISTS voice_sessions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    guild_id INTEGER NOT NULL,
                    user_id INTEGER NOT NULL,
                    channel_id INTEGER NOT NULL,
                    started_at INTEGER NOT NULL,
                    ended_at INTEGER
                )
            """)
            await db.execute("""
                CREATE INDEX IF NOT EXISTS idx_wrapped_voice_year
                ON voice_sessions(guild_id, started_at, ended_at)
            """)
            await db.commit()

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.guild is None or message.author.bot:
            return

        created_at = int(message.created_at.replace(tzinfo=timezone.utc).timestamp())
        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            await db.execute(
                """
                INSERT OR IGNORE INTO message_events
                (message_id, guild_id, channel_id, user_id, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (message.id, message.guild.id, message.channel.id, message.author.id, created_at),
            )
            await db.commit()

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member):
        if member.bot:
            return
        joined_at = member.joined_at
        if joined_at is None:
            joined_timestamp = int(datetime.now(timezone.utc).timestamp())
        else:
            joined_timestamp = int(joined_at.timestamp())

        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            await db.execute(
                """
                INSERT OR IGNORE INTO member_joins (guild_id, user_id, joined_at)
                VALUES (?, ?, ?)
                """,
                (member.guild.id, member.id, joined_timestamp),
            )
            await db.commit()

    async def _open_voice_session(self, member: discord.Member, channel_id: int, now: int):
        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            async with db.execute(
                """
                SELECT id FROM voice_sessions
                WHERE guild_id = ? AND user_id = ? AND ended_at IS NULL
                LIMIT 1
                """,
                (member.guild.id, member.id),
            ) as cursor:
                active = await cursor.fetchone()

            if active is None:
                await db.execute(
                    """
                    INSERT INTO voice_sessions
                    (guild_id, user_id, channel_id, started_at, ended_at)
                    VALUES (?, ?, ?, ?, NULL)
                    """,
                    (member.guild.id, member.id, channel_id, now),
                )
                await db.commit()

    async def _close_voice_session(self, member: discord.Member, now: int):
        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            await db.execute(
                """
                UPDATE voice_sessions
                SET ended_at = ?
                WHERE id = (
                    SELECT id FROM voice_sessions
                    WHERE guild_id = ? AND user_id = ? AND ended_at IS NULL
                    ORDER BY started_at DESC LIMIT 1
                )
                """,
                (now, member.guild.id, member.id),
            )
            await db.commit()

    @commands.Cog.listener()
    async def on_voice_state_update(
        self,
        member: discord.Member,
        before: discord.VoiceState,
        after: discord.VoiceState,
    ):
        if member.bot or before.channel == after.channel:
            return

        now = int(datetime.now(timezone.utc).timestamp())
        if before.channel is not None:
            await self._close_voice_session(member, now)
        if after.channel is not None:
            await self._open_voice_session(member, after.channel.id, now)

    @commands.Cog.listener()
    async def on_ready(self):
        # После перезапуска нельзя засчитывать время, когда бот был выключен.
        # Закрываем старые открытые сессии и начинаем новые для тех, кто сейчас в войсе.
        now = int(datetime.now(timezone.utc).timestamp())
        try:
            async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
                await db.execute(
                    """
                    UPDATE voice_sessions SET ended_at = ?
                    WHERE ended_at IS NULL
                    """,
                    (now,),
                )
                await db.commit()

            for guild in self.bot.guilds:
                for member in guild.members:
                    if not member.bot and member.voice and member.voice.channel:
                        await self._open_voice_session(member, member.voice.channel.id, now)
            log.info("Wrapped: голосовые сессии синхронизированы после запуска.")
        except Exception:
            log.exception("Не удалось синхронизировать голосовые сессии Wrapped")

    async def _backfill_guild(self, guild: discord.Guild):
        """Идемпотентный архивный импорт: повторный запуск не создаёт дубликаты."""
        after = datetime(YEAR, 1, 1, tzinfo=timezone.utc) - timedelta(seconds=1)
        before = datetime(YEAR + 1, 1, 1, tzinfo=timezone.utc)
        scanned = 0
        inserted = 0
        batch = []

        channels = list(guild.text_channels)
        started_at = datetime.now(timezone.utc)
        self._backfill_status.update({
            "running": True, "channel": "подготовка", "channel_index": 0,
            "channel_total": len(channels), "scanned": 0, "inserted": 0,
            "channel_scanned": 0, "started_at": started_at, "last_progress": started_at,
        })
        log.info("Wrapped: начинаю сбор по серверу %s. Текстовых каналов: %s.", guild.name, len(channels))

        for channel_index, channel in enumerate(channels, start=1):
            channel_scanned_before = scanned
            channel_inserted_before = inserted
            self._backfill_status.update({
                "channel": f"#{channel.name}", "channel_index": channel_index,
                "scanned": scanned, "inserted": inserted, "channel_scanned": 0,
                "last_progress": datetime.now(timezone.utc),
            })
            log.info(
                "Wrapped: канал %s/%s — #%s (%s), начинаю чтение истории.",
                channel_index, len(channels), channel.name, channel.id
            )
            try:
                async for message in channel.history(
                    limit=None,
                    after=after,
                    before=before,
                    oldest_first=True,
                ):
                    if message.author.bot:
                        continue
                    batch.append((
                        message.id,
                        guild.id,
                        channel.id,
                        message.author.id,
                        int(message.created_at.timestamp()),
                    ))
                    scanned += 1
                    self._backfill_status.update({
                        "scanned": scanned,
                        "inserted": inserted,
                        "channel_scanned": scanned - channel_scanned_before,
                    })

                    if scanned % 500 == 0:
                        self._backfill_status["last_progress"] = datetime.now(timezone.utc)
                        log.info(
                            "Wrapped: прогресс #%s — канал %s/%s, просмотрено в канале %s, всего %s, новых записей %s.",
                            channel.name, channel_index, len(channels),
                            scanned - channel_scanned_before, scanned, inserted
                        )

                    if len(batch) >= BATCH_SIZE:
                        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
                            before_changes = db.total_changes
                            await db.executemany(
                                """
                                INSERT OR IGNORE INTO message_events
                                (message_id, guild_id, channel_id, user_id, created_at)
                                VALUES (?, ?, ?, ?, ?)
                                """,
                                batch,
                            )
                            inserted += db.total_changes - before_changes
                            await db.commit()
                        batch.clear()
                        if scanned % 5000 < BATCH_SIZE:
                            log.info(
                                "Wrapped: #%s — просмотрено %s сообщений всего, добавлено %s новых.",
                                channel.name, scanned, inserted
                            )

                log.info(
                    "Wrapped: канал %s/%s завершён — #%s: просмотрено %s, добавлено %s. Итого просмотрено %s, добавлено %s.",
                    channel_index, len(channels), channel.name,
                    scanned - channel_scanned_before,
                    inserted - channel_inserted_before,
                    scanned, inserted
                )
            except (discord.Forbidden, discord.HTTPException):
                log.exception(
                    "Wrapped: не удалось прочитать историю канала %s (%s)",
                    channel.name,
                    channel.id,
                )
            except Exception:
                log.exception("Wrapped: ошибка при архивном сборе канала %s", channel.id)

        if batch:
            async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
                before_changes = db.total_changes
                await db.executemany(
                    """
                    INSERT OR IGNORE INTO message_events
                    (message_id, guild_id, channel_id, user_id, created_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    batch,
                )
                inserted += db.total_changes - before_changes
                await db.commit()

        # Даты вступления можно восстановить только для участников, которые сейчас на сервере.
        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            join_rows = [
                (guild.id, member.id, int(member.joined_at.timestamp()))
                for member in guild.members
                if not member.bot and member.joined_at is not None
            ]
            if join_rows:
                await db.executemany(
                    """
                    INSERT OR IGNORE INTO member_joins (guild_id, user_id, joined_at)
                    VALUES (?, ?, ?)
                    """,
                    join_rows,
                )
            await db.commit()

        elapsed = (datetime.now(timezone.utc) - started_at).total_seconds()
        self._backfill_status.update({
            "running": False, "channel": "завершён",
            "scanned": scanned, "inserted": inserted,
            "channel_scanned": 0, "last_progress": datetime.now(timezone.utc),
        })
        log.info(
            "Wrapped backfill завершён для %s: просмотрено %s сообщений, добавлено %s новых записей за %.1f сек.",
            guild.name, scanned, inserted, elapsed,
        )
        return scanned, inserted

    @app_commands.command(
        name="wrapped_backfill",
        description="Собрать доступную историю сообщений за 2026 год",
    )
    @app_commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    async def wrapped_backfill(self, interaction: discord.Interaction):
        if interaction.guild is None:
            return

        if self._backfill_task and not self._backfill_task.done():
            await interaction.response.send_message(
                "⏳ Архивный сбор уже выполняется. Повторно запускать его не нужно.",
                ephemeral=True,
            )
            return

        # Сразу подтверждаем interaction: Discord требует первичный ответ в течение ~3 секунд.
        await interaction.response.defer(ephemeral=True, thinking=True)
        await interaction.followup.send(
            "🔎 Архивный сбор запущен в фоновом режиме. Он пройдёт по доступной истории текстовых каналов за 2026 год. "
            "Можно продолжать пользоваться сервером. Прогресс и ошибки будут записаны в лог бота. "
            "Если процесс прервётся, команду можно безопасно запустить повторно.",
            ephemeral=True,
        )

        async def runner():
            async with self._backfill_lock:
                try:
                    await self._backfill_guild(interaction.guild)
                except Exception:
                    self._backfill_status["running"] = False
                    self._backfill_status["channel"] = "ошибка"
                    log.exception("Wrapped: архивный сбор завершился с ошибкой")

        self._backfill_task = asyncio.create_task(runner())

    @app_commands.command(
        name="wrapped_status",
        description="Показать прогресс архивного сбора Wrapped",
    )
    @app_commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    async def wrapped_status(self, interaction: discord.Interaction):
        if interaction.guild is None:
            return

        status = self._backfill_status
        task_running = self._backfill_task is not None and not self._backfill_task.done()
        if not task_running and not status["running"]:
            await interaction.response.send_message(
                "Архивный сбор сейчас не выполняется. Последний статус: "
                f"{status['channel']}. Просмотрено: {status['scanned']:,}, "
                f"добавлено новых: {status['inserted']:,}.",
                ephemeral=True,
            )
            return

        started = status["started_at"]
        elapsed = int((datetime.now(timezone.utc) - started).total_seconds()) if started else 0
        last = status["last_progress"]
        idle = int((datetime.now(timezone.utc) - last).total_seconds()) if last else 0
        await interaction.response.send_message(
            f"🔎 **Архивный сбор выполняется**\n"
            f"Канал: **{status['channel']}** ({status['channel_index']}/{status['channel_total']})\n"
            f"Просмотрено: **{status['scanned']:,}** сообщений\n"
            f"В текущем канале: **{status['channel_scanned']:,}**\n"
            f"Добавлено новых записей: **{status['inserted']:,}**\n"
            f"Время работы: **{elapsed // 60} мин. {elapsed % 60} сек.**\n"
            f"Последний прогресс: **{idle} сек. назад**",
            ephemeral=True,
        )

    @app_commands.command(
        name="wrapped_stats",
        description="Показать текущую статистику Ecothea Wrapped за 2026 год",
    )
    @app_commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    async def wrapped_stats(self, interaction: discord.Interaction):
        if interaction.guild is None:
            return

        await interaction.response.defer(ephemeral=True, thinking=True)
        now = int(datetime.now(timezone.utc).timestamp())

        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            async with db.execute(
                """
                SELECT COUNT(*),
                       COUNT(DISTINCT user_id),
                       COUNT(DISTINCT channel_id)
                FROM message_events
                WHERE guild_id = ? AND created_at >= ? AND created_at < ?
                """,
                (interaction.guild.id, YEAR_START, YEAR_END),
            ) as cursor:
                total_messages, active_users, active_channels = await cursor.fetchone()

            async with db.execute(
                """
                SELECT strftime('%Y-%m', created_at, 'unixepoch') AS period, COUNT(*)
                FROM message_events
                WHERE guild_id = ? AND created_at >= ? AND created_at < ?
                GROUP BY period ORDER BY COUNT(*) DESC LIMIT 1
                """,
                (interaction.guild.id, YEAR_START, YEAR_END),
            ) as cursor:
                active_month = await cursor.fetchone()

            async with db.execute(
                """
                SELECT date(created_at, 'unixepoch') AS period, COUNT(*)
                FROM message_events
                WHERE guild_id = ? AND created_at >= ? AND created_at < ?
                GROUP BY period ORDER BY COUNT(*) DESC LIMIT 1
                """,
                (interaction.guild.id, YEAR_START, YEAR_END),
            ) as cursor:
                active_day = await cursor.fetchone()

            async with db.execute(
                """
                SELECT channel_id, COUNT(*) AS amount
                FROM message_events
                WHERE guild_id = ? AND created_at >= ? AND created_at < ?
                GROUP BY channel_id ORDER BY amount DESC LIMIT 1
                """,
                (interaction.guild.id, YEAR_START, YEAR_END),
            ) as cursor:
                top_channel = await cursor.fetchone()

            async with db.execute(
                """
                SELECT user_id, COUNT(*) AS amount
                FROM message_events
                WHERE guild_id = ? AND created_at >= ? AND created_at < ?
                GROUP BY user_id ORDER BY amount DESC LIMIT 1
                """,
                (interaction.guild.id, YEAR_START, YEAR_END),
            ) as cursor:
                top_member = await cursor.fetchone()

            async with db.execute(
                """
                SELECT COUNT(*)
                FROM member_joins
                WHERE guild_id = ? AND joined_at >= ? AND joined_at < ?
                """,
                (interaction.guild.id, YEAR_START, YEAR_END),
            ) as cursor:
                join_count = (await cursor.fetchone())[0]

            async with db.execute(
                """
                SELECT user_id,
                       SUM(MAX(0, MIN(COALESCE(ended_at, ?), ?) - MAX(started_at, ?))) AS seconds
                FROM voice_sessions
                WHERE guild_id = ?
                  AND started_at < ?
                  AND COALESCE(ended_at, ?) > ?
                GROUP BY user_id
                ORDER BY seconds DESC LIMIT 1
                """,
                (now, YEAR_END, YEAR_START, interaction.guild.id, YEAR_END, now, YEAR_START),
            ) as cursor:
                top_voice = await cursor.fetchone()

            async with db.execute(
                """
                SELECT SUM(MAX(0, MIN(COALESCE(ended_at, ?), ?) - MAX(started_at, ?)))
                FROM voice_sessions
                WHERE guild_id = ?
                  AND started_at < ?
                  AND COALESCE(ended_at, ?) > ?
                """,
                (now, YEAR_END, YEAR_START, interaction.guild.id, YEAR_END, now, YEAR_START),
            ) as cursor:
                total_voice_seconds = (await cursor.fetchone())[0] or 0

        month_names = {
            "01": "Январь", "02": "Февраль", "03": "Март", "04": "Апрель",
            "05": "Май", "06": "Июнь", "07": "Июль", "08": "Август",
            "09": "Сентябрь", "10": "Октябрь", "11": "Ноябрь", "12": "Декабрь",
        }
        month_text = "Пока нет данных"
        if active_month:
            month_name = month_names.get(active_month[0][-2:], active_month[0])
            month_text = f"{month_name} — {active_month[1]:,} сообщений"

        day_text = (
            f"{active_day[0]} — {active_day[1]:,} сообщений"
            if active_day else "Пока нет данных"
        )
        channel_text = f"<#{top_channel[0]}> — {top_channel[1]:,}" if top_channel else "Пока нет данных"
        member_text = f"<@{top_member[0]}> — {top_member[1]:,}" if top_member else "Пока нет данных"
        voice_text = (
            f"<@{top_voice[0]}> — {top_voice[1] // 3600:,} ч."
            if top_voice else "Пока нет данных"
        )

        embed = discord.Embed(
            title=f"📊 Ecothea Wrapped {YEAR}",
            description="Текущие собранные данные. Архивный сбор может ещё выполняться.",
            color=discord.Color.blurple(),
        )
        embed.add_field(name="Сообщений", value=f"**{total_messages:,}**", inline=True)
        embed.add_field(name="Активных авторов", value=f"**{active_users:,}**", inline=True)
        embed.add_field(name="Активных каналов", value=f"**{active_channels:,}**", inline=True)
        embed.add_field(name="Новых вступлений", value=f"**{join_count:,}**", inline=True)
        embed.add_field(name="Всего часов в войсе", value=f"**{total_voice_seconds // 3600:,} ч.**", inline=True)
        embed.add_field(name="Самый активный месяц", value=month_text, inline=True)
        embed.add_field(name="Самый активный день", value=day_text, inline=True)
        embed.add_field(name="Популярный канал", value=channel_text, inline=True)
        embed.add_field(name="Лидер по сообщениям", value=member_text, inline=True)
        embed.add_field(name="Лидер по войсу", value=voice_text, inline=True)
        embed.set_footer(text="Время и календарные даты считаются по UTC.")
        await interaction.followup.send(embed=embed, ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(YearlyStats(bot))
