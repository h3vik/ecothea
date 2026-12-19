import json
import logging
import os
from pathlib import Path

import discord
from discord import app_commands
from discord.ext import commands

from core.config import DATA_DIR


log = logging.getLogger("ecothea.tribune")

# Обычный голосовой канал, в котором работает трибуна.
TRIBUNE_CHANNEL_ID = 1583801336137515180
STATE_FILE = DATA_DIR / "tribune_state.json"



# Организаторы, которых нужно уведомлять о поднятой руке.
TRIBUNE_ORGANIZER_IDS = {
    743045383764049962,
    533690155932844032,
}

# Эти пользователи никогда не должны получать автоматический мут на трибуне.
TRIBUNE_EXEMPT_USER_IDS = TRIBUNE_ORGANIZER_IDS | {
    1015986488212717629,  # Не пинговать, но не применять автоматический мут
    411916947773587456,   # Музыкальный бот
}


class RaiseHandModal(discord.ui.Modal, title="✋ Поднять руку"):
    """Модальное окно с ограничением времени на заполнение."""

    reason = discord.ui.TextInput(
        label="О чём хотите спросить?",
        placeholder="Кратко опишите вопрос или причину...",
        style=discord.TextStyle.paragraph,
        max_length=500,
        required=True,
    )

    def __init__(self, cog: "VoiceTribune", voice_channel: discord.VoiceChannel):
        super().__init__(timeout=300)
        self.cog = cog
        self.voice_channel = voice_channel

    async def on_submit(self, interaction: discord.Interaction):
        # Подтверждаем отправку формы сразу, чтобы не упереться в 3-секундный лимит.
        await interaction.response.defer(ephemeral=True, thinking=True)

        member = interaction.guild.get_member(interaction.user.id) if interaction.guild else None
        if member is None or member.voice is None or member.voice.channel is None or member.voice.channel.id != TRIBUNE_CHANNEL_ID:
            await interaction.followup.send(
                "Ты уже не находишься в голосовом канале трибуны. Заявка не отправлена.",
                ephemeral=True,
            )
            return

        organizer_mentions = " ".join(f"<@{user_id}>" for user_id in TRIBUNE_ORGANIZER_IDS)
        embed = discord.Embed(
            title="✋ Участник поднял руку",
            description=(
                f"**Участник:** {member.mention}\n"
                f"**Вопрос:** {self.reason.value}\n\n"
                "Организаторы могут выдать участнику слово кнопкой ниже. "
                "Заявка автоматически истечёт через 5 минут."
            ),
            color=discord.Color.gold(),
        )
        embed.set_footer(text="ECOTHEA • Трибуна")

        view = RaiseHandView(self.cog, member.id)
        try:
            message = await self.voice_channel.send(
                content=organizer_mentions,
                embed=embed,
                view=view,
                allowed_mentions=discord.AllowedMentions(
                    users=[discord.Object(id=user_id) for user_id in TRIBUNE_ORGANIZER_IDS]
                ),
            )
        except discord.Forbidden:
            await interaction.followup.send(
                "Не удалось отправить заявку в чат голосового канала. "
                "Проверь право отправки сообщений в чате голосового канала.",
                ephemeral=True,
            )
            return
        except discord.HTTPException:
            log.exception("Не удалось отправить заявку на трибуну")
            await interaction.followup.send(
                "Discord не позволил отправить заявку. Попробуй ещё раз.",
                ephemeral=True,
            )
            return

        view.message = message
        await interaction.followup.send(
            "✋ Заявка отправлена организаторам в чат голосового канала.",
            ephemeral=True,
        )


class RaiseHandView(discord.ui.View):
    """Кнопка выдачи слова организатором; заявка активна пять минут."""

    def __init__(self, cog: "VoiceTribune", requester_id: int):
        super().__init__(timeout=300)
        self.cog = cog
        self.requester_id = requester_id
        self.message: discord.Message | None = None
        self.resolved = False

    async def on_timeout(self):
        if self.message is None or self.resolved:
            return
        try:
            embed = self.message.embeds[0] if self.message.embeds else discord.Embed()
            embed.color = discord.Color.dark_grey()
            embed.add_field(name="Статус", value="⌛ Время ожидания истекло (5 минут).", inline=False)
            await self.message.edit(embed=embed, view=None)
        except discord.HTTPException:
            log.debug("Не удалось обновить истёкшую заявку на поднятие руки.", exc_info=True)

    @discord.ui.button(label="Выдать слово", style=discord.ButtonStyle.success, emoji="🎤")
    async def give_floor(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id not in TRIBUNE_ORGANIZER_IDS:
            await interaction.response.send_message(
                "Эта кнопка доступна только организаторам трибуны.",
                ephemeral=True,
            )
            return

        guild = interaction.guild
        member = guild.get_member(self.requester_id) if guild else None
        if member is None or member.voice is None or member.voice.channel is None or member.voice.channel.id != TRIBUNE_CHANNEL_ID:
            await interaction.response.send_message(
                "Участник уже покинул трибуну — выдать слово невозможно.",
                ephemeral=True,
            )
            return

        if not self.cog._contains("auto_muted", guild.id, member.id):
            await interaction.response.send_message(
                "У участника нет автоматического мута трибуны. Возможно, его мут поставлен модератором вручную.",
                ephemeral=True,
            )
            return

        # Сначала помечаем участника как допущенного к речи и убираем
        # автоматический мут из отслеживания. Иначе on_voice_state_update
        # может сработать сразу после unmute и тут же замьютить его повторно.
        self.cog._remove("auto_muted", guild.id, member.id)
        self.cog._add("speakers", guild.id, member.id)

        try:
            if member.voice.mute:
                await member.edit(mute=False, reason="ECOTHEA: организатор выдал слово по поднятой руке")
        except discord.Forbidden:
            self.cog._remove("speakers", guild.id, member.id)
            self.cog._add("auto_muted", guild.id, member.id)
            await interaction.response.send_message(
                "Не удалось размьютить участника. Проверь право Mute Members и иерархию ролей.",
                ephemeral=True,
            )
            return
        except discord.HTTPException:
            self.cog._remove("speakers", guild.id, member.id)
            self.cog._add("auto_muted", guild.id, member.id)
            log.exception("Не удалось выдать слово участнику %s", member.id)
            await interaction.response.send_message(
                "Discord не позволил выдать участнику слово.",
                ephemeral=True,
            )
            return
        self.resolved = True
        self.stop()

        if self.message is not None:
            try:
                embed = self.message.embeds[0] if self.message.embeds else discord.Embed()
                embed.color = discord.Color.green()
                embed.add_field(
                    name="Статус",
                    value=f"🎤 {member.mention} получил(а) слово от {interaction.user.mention}.",
                    inline=False,
                )
                await self.message.edit(embed=embed, view=None)
            except discord.HTTPException:
                log.exception("Не удалось обновить сообщение поднятой руки")

        await interaction.response.send_message(
            f"🎤 {member.mention} получил(а) слово. Автоматический мут вернётся после выхода и повторного входа на трибуну.",
            ephemeral=True,
        )

class VoiceTribune(commands.Cog):
    """Автоматическая трибуна на обычном голосовом канале."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.state = self._load_state()

    # ------------------------------------------------------------------
    # Хранение состояния
    # ------------------------------------------------------------------

    @staticmethod
    def _load_state() -> dict:
        try:
            with STATE_FILE.open("r", encoding="utf-8") as file:
                data = json.load(file)
            if isinstance(data, dict):
                data.setdefault("enabled", {})
                data.setdefault("auto_muted", {})
                data.setdefault("speakers", {})
                return data
        except (FileNotFoundError, json.JSONDecodeError, OSError):
            log.exception("Не удалось прочитать состояние трибуны; создаётся новое.")
        return {"enabled": {}, "auto_muted": {}, "speakers": {}}

    def _save_state(self) -> None:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        temp_file = STATE_FILE.with_suffix(".tmp")
        with temp_file.open("w", encoding="utf-8") as file:
            json.dump(self.state, file, ensure_ascii=False, indent=2)
        os.replace(temp_file, STATE_FILE)

    def _guild_values(self, key: str, guild_id: int) -> list:
        return self.state[key].setdefault(str(guild_id), [])

    def _contains(self, key: str, guild_id: int, member_id: int) -> bool:
        return str(member_id) in self._guild_values(key, guild_id)

    def _add(self, key: str, guild_id: int, member_id: int) -> None:
        values = self._guild_values(key, guild_id)
        member_id = str(member_id)
        if member_id not in values:
            values.append(member_id)
            self._save_state()

    def _remove(self, key: str, guild_id: int, member_id: int) -> None:
        values = self._guild_values(key, guild_id)
        member_id = str(member_id)
        if member_id in values:
            values.remove(member_id)
            self._save_state()

    def _enabled(self, guild_id: int) -> bool:
        # По умолчанию трибуна включена.
        return self.state["enabled"].get(str(guild_id), True)

    async def _mute_for_tribune(self, member: discord.Member) -> bool:
        """Ставит мут и запоминает только муты, выставленные самим ботом."""
        if (
            member.bot
            or member.id in TRIBUNE_EXEMPT_USER_IDS
            or self._contains("speakers", member.guild.id, member.id)
        ):
            return False

        if member.voice is None or member.voice.mute:
            # Не присваиваем себе чужой/модераторский мут.
            return False

        try:
            await member.edit(mute=True, reason="ECOTHEA: участник вошёл на трибуну")
        except discord.Forbidden:
            log.warning("Нет права Mute Members или недостаточна роль для мута %s", member.id)
            return False
        except discord.HTTPException:
            log.exception("Discord не позволил замьютить участника %s", member.id)
            return False

        self._add("auto_muted", member.guild.id, member.id)
        return True

    async def _release_member(self, member: discord.Member, reason: str) -> bool:
        """Снимает только мут, который ранее поставила трибуна ECOTHEA."""
        if not self._contains("auto_muted", member.guild.id, member.id):
            return False

        try:
            if member.voice is not None and member.voice.mute:
                await member.edit(mute=False, reason=reason)
        except discord.Forbidden:
            log.warning("Нет права снять мут с участника %s", member.id)
            return False
        except discord.HTTPException:
            log.exception("Не удалось снять мут с участника %s", member.id)
            return False

        self._remove("auto_muted", member.guild.id, member.id)
        return True

    # ------------------------------------------------------------------
    # События голосового канала
    # ------------------------------------------------------------------

    @commands.Cog.listener()
    async def on_voice_state_update(
        self,
        member: discord.Member,
        before: discord.VoiceState,
        after: discord.VoiceState,
    ):
        if member.bot:
            return

        guild_id = member.guild.id
        was_inside = before.channel is not None and before.channel.id == TRIBUNE_CHANNEL_ID
        is_inside = after.channel is not None and after.channel.id == TRIBUNE_CHANNEL_ID

        if not was_inside and is_inside:
            if self._enabled(guild_id):
                await self._mute_for_tribune(member)
            return

        if was_inside and not is_inside:
            await self._release_member(
                member,
                "ECOTHEA: участник покинул трибуну",
            )
            self._remove("speakers", guild_id, member.id)
            return

        # Если модератор случайно снял автоматический мут, пока участник
        # остаётся на трибуне, система снова ограничит микрофон.
        if is_inside and before.mute and not after.mute:
            if self._enabled(guild_id) and self._contains("auto_muted", guild_id, member.id):
                await self._mute_for_tribune(member)

    @commands.Cog.listener()
    async def on_ready(self):
        # Сверяем сохранённые муты после перезапуска/переподключения.
        for guild in self.bot.guilds:
            guild_id = guild.id
            tracked_ids = list(self._guild_values("auto_muted", guild_id))
            speaker_ids = list(self._guild_values("speakers", guild_id))

            for raw_id in tracked_ids:
                member = guild.get_member(int(raw_id))
                if member is None:
                    self._remove("auto_muted", guild_id, int(raw_id))
                    continue

                # Если пользователь теперь входит в список исключений,
                # снимаем ранее поставленный трибуной мут и больше его не трогаем.
                if member.id in TRIBUNE_EXEMPT_USER_IDS:
                    await self._release_member(
                        member,
                        "ECOTHEA: пользователь добавлен в исключения трибуны",
                    )
                    continue

                if member.voice is None or member.voice.channel is None or member.voice.channel.id != TRIBUNE_CHANNEL_ID:
                    await self._release_member(
                        member,
                        "ECOTHEA: восстановление состояния трибуны после перезапуска",
                    )
                elif self._enabled(guild_id) and not self._contains("speakers", guild_id, member.id):
                    await self._mute_for_tribune(member)

            for raw_id in speaker_ids:
                member = guild.get_member(int(raw_id))
                if member is None or member.voice is None or member.voice.channel is None or member.voice.channel.id != TRIBUNE_CHANNEL_ID:
                    self._remove("speakers", guild_id, int(raw_id))

    # ------------------------------------------------------------------
    # Slash-команды управления (как принято в ECOTHEA)
    # ------------------------------------------------------------------


    @app_commands.command(name="raise_hand", description="Поднять руку и позвать организаторов трибуны")
    async def raise_hand(self, interaction: discord.Interaction):
        if interaction.guild is None:
            await interaction.response.send_message(
                "Команда доступна только на сервере.",
                ephemeral=True,
            )
            return

        member = interaction.guild.get_member(interaction.user.id)
        if member is None or member.voice is None or member.voice.channel is None or member.voice.channel.id != TRIBUNE_CHANNEL_ID:
            await interaction.response.send_message(
                "Чтобы поднять руку, сначала зайди в голосовой канал трибуны.",
                ephemeral=True,
            )
            return

        channel = interaction.guild.get_channel(TRIBUNE_CHANNEL_ID)
        if not isinstance(channel, discord.VoiceChannel):
            await interaction.response.send_message(
                "Не удалось найти голосовой канал трибуны.",
                ephemeral=True,
            )
            return

        # Discord требует открыть модалку как первоначальный ответ на interaction.
        await interaction.response.send_modal(RaiseHandModal(self, channel))

    @app_commands.command(name="tribune_on", description="Включить автоматическую трибуну")
    @app_commands.default_permissions(administrator=True)
    @app_commands.checks.has_permissions(administrator=True)
    async def tribune_on(self, interaction: discord.Interaction):
        if interaction.guild is None:
            await interaction.response.send_message("Команда доступна только на сервере.", ephemeral=True)
            return

        channel = interaction.guild.get_channel(TRIBUNE_CHANNEL_ID)
        if not isinstance(channel, discord.VoiceChannel):
            await interaction.response.send_message(
                f"Не найден обычный голосовой канал с ID `{TRIBUNE_CHANNEL_ID}`.",
                ephemeral=True,
            )
            return

        self.state["enabled"][str(interaction.guild.id)] = True
        self._save_state()

        muted = 0
        failed = 0
        for member in list(channel.members):
            if member.bot or self._contains("speakers", interaction.guild.id, member.id):
                continue
            if member.voice and member.voice.mute:
                continue
            if await self._mute_for_tribune(member):
                muted += 1
            elif member.voice and not member.voice.mute:
                failed += 1

        embed = discord.Embed(
            title="🎙️ Трибуна включена",
            description=f"Автоматический мут активен в {channel.mention}.",
            color=discord.Color.green(),
        )
        embed.add_field(name="Замьючено сейчас", value=str(muted))
        if failed:
            embed.add_field(name="Не удалось замьютить", value=str(failed))
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="tribune_off", description="Выключить автоматическую трибуну")
    @app_commands.default_permissions(administrator=True)
    @app_commands.checks.has_permissions(administrator=True)
    async def tribune_off(self, interaction: discord.Interaction):
        if interaction.guild is None:
            await interaction.response.send_message("Команда доступна только на сервере.", ephemeral=True)
            return

        guild_id = interaction.guild.id
        self.state["enabled"][str(guild_id)] = False
        self._save_state()

        released = 0
        failed = 0
        for raw_id in list(self._guild_values("auto_muted", guild_id)):
            member = interaction.guild.get_member(int(raw_id))
            if member is None:
                self._remove("auto_muted", guild_id, int(raw_id))
                continue
            if await self._release_member(member, "ECOTHEA: трибуна отключена"):
                released += 1
            elif self._contains("auto_muted", guild_id, member.id):
                failed += 1

        self.state["speakers"][str(guild_id)] = []
        self._save_state()

        embed = discord.Embed(
            title="🔇 Трибуна выключена",
            description="Новые участники больше не будут автоматически замьючиваться.",
            color=discord.Color.orange(),
        )
        embed.add_field(name="Снято автоматических мутов", value=str(released))
        if failed:
            embed.add_field(name="Не удалось снять мут", value=str(failed))
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="tribune_mute", description="Снова выдать участнику автоматический мут трибуны")
    @app_commands.describe(member="Участник, которому нужно вернуть автоматический мут")
    @app_commands.default_permissions(administrator=True)
    @app_commands.checks.has_permissions(administrator=True)
    async def tribune_mute(self, interaction: discord.Interaction, member: discord.Member):
        if interaction.guild is None:
            await interaction.response.send_message("Команда доступна только на сервере.", ephemeral=True)
            return

        guild_id = interaction.guild.id
        if member.voice is None or member.voice.channel is None or member.voice.channel.id != TRIBUNE_CHANNEL_ID:
            await interaction.response.send_message(
                "Участник должен находиться в голосовом канале трибуны.",
                ephemeral=True,
            )
            return

        if member.bot or member.id in TRIBUNE_EXEMPT_USER_IDS:
            await interaction.response.send_message(
                "Этого пользователя нельзя автоматически мутить: он находится в списке исключений.",
                ephemeral=True,
            )
            return

        # Сначала убираем временный допуск к речи, затем ставим и
        # регистрируем мут, чтобы событие изменения voice state не создало гонку.
        self._remove("speakers", guild_id, member.id)

        if member.voice.mute:
            self._add("auto_muted", guild_id, member.id)
        else:
            try:
                await member.edit(mute=True, reason="ECOTHEA: администратор вернул автоматический мут трибуны")
            except discord.Forbidden:
                self._add("speakers", guild_id, member.id)
                await interaction.response.send_message(
                    "Не удалось замьютить участника. Проверь право Mute Members и иерархию ролей.",
                    ephemeral=True,
                )
                return
            except discord.HTTPException:
                self._add("speakers", guild_id, member.id)
                log.exception("Не удалось вернуть автоматический мут участнику %s", member.id)
                await interaction.response.send_message(
                    "Discord не позволил замьютить участника.",
                    ephemeral=True,
                )
                return
            self._add("auto_muted", guild_id, member.id)

        await interaction.response.send_message(
            f"🔇 Для {member.mention} снова включён автоматический мут трибуны. "
            "При следующем выходе из канала бот снимет только этот автоматический мут.",
            ephemeral=True,
        )

    @app_commands.command(name="tribune_status", description="Показать состояние трибуны")
    @app_commands.default_permissions(administrator=True)
    @app_commands.checks.has_permissions(administrator=True)
    async def tribune_status(self, interaction: discord.Interaction):
        if interaction.guild is None:
            await interaction.response.send_message("Команда доступна только на сервере.", ephemeral=True)
            return

        guild_id = interaction.guild.id
        channel = interaction.guild.get_channel(TRIBUNE_CHANNEL_ID)
        auto_muted = self._guild_values("auto_muted", guild_id)
        speakers = self._guild_values("speakers", guild_id)

        embed = discord.Embed(
            title="🎙️ Состояние трибуны ECOTHEA",
            color=discord.Color.blurple(),
        )
        embed.add_field(
            name="Статус",
            value="🟢 Включена" if self._enabled(guild_id) else "🔴 Выключена",
            inline=True,
        )
        embed.add_field(
            name="Канал",
            value=channel.mention if isinstance(channel, discord.VoiceChannel) else f"`{TRIBUNE_CHANNEL_ID}` (не найден)",
            inline=True,
        )
        embed.add_field(name="Под автоматическим мутом", value=str(len(auto_muted)), inline=True)
        embed.add_field(name="Временно допущены к речи", value=str(len(speakers)), inline=True)
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="tribune_give", description="Временно разрешить участнику говорить на трибуне")
    @app_commands.describe(member="Участник, которому нужно разрешить говорить")
    @app_commands.default_permissions(administrator=True)
    @app_commands.checks.has_permissions(administrator=True)
    async def tribune_give(self, interaction: discord.Interaction, member: discord.Member):
        if interaction.guild is None:
            await interaction.response.send_message("Команда доступна только на сервере.", ephemeral=True)
            return

        if member.voice is None or member.voice.channel is None or member.voice.channel.id != TRIBUNE_CHANNEL_ID:
            await interaction.response.send_message(
                "Участник должен находиться в голосовом канале трибуны.",
                ephemeral=True,
            )
            return

        try:
            if member.voice.mute:
                await member.edit(mute=False, reason="ECOTHEA: модератор выдал слово на трибуне")
        except discord.Forbidden:
            await interaction.response.send_message(
                "Не удалось размьютить участника. Проверь право Mute Members и иерархию ролей.",
                ephemeral=True,
            )
            return
        except discord.HTTPException:
            log.exception("Не удалось выдать слово участнику %s", member.id)
            await interaction.response.send_message("Discord не позволил изменить мут участника.", ephemeral=True)
            return

        guild_id = interaction.guild.id
        self._remove("auto_muted", guild_id, member.id)
        self._add("speakers", guild_id, member.id)

        await interaction.response.send_message(
            f"🎤 {member.mention} получил(а) слово. Разрешение действует до выхода из трибуны.",
            ephemeral=True,
        )


async def setup(bot: commands.Bot):
    await bot.add_cog(VoiceTribune(bot))
