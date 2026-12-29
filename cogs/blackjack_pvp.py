from core.quest_service import advance, pvp_result
import discord
from core.season import COIN
from discord.ext import commands
from discord import app_commands
import aiosqlite
import random
import io
import logging
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont
from datetime import datetime
from core.config import DB_PATH, DB_TIMEOUT

LUDIK_ROLE_ID = 1575241609019265186

log = logging.getLogger(__name__)

W, H = 1536, 1024
BASE = Path(__file__).resolve().parent.parent
ASSETS_DIR = BASE / "assets"


def font(size, bold=False):
    font_name = "arialbd.ttf" if bold else "arial.ttf"
    candidates = [
        str(ASSETS_DIR / font_name),
        str(BASE / font_name),
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "C:/Windows/Fonts/arialbd.ttf" if bold else "C:/Windows/Fonts/arial.ttf",
        font_name,
        "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
    ]
    for p in candidates:
        try:
            return ImageFont.truetype(p, size)
        except OSError:
            pass
    return ImageFont.load_default()


def rounded(draw, xy, radius, fill, outline=None, width=1):
    draw.rounded_rectangle(xy, radius=radius, fill=fill, outline=outline, width=width)


def fit_avatar_from_bytes(raw_bytes: bytes | None, size=(327, 286)) -> Image.Image:
    try:
        if not raw_bytes:
            raise ValueError("Empty avatar bytes")
        im = Image.open(io.BytesIO(raw_bytes)).convert("RGB")
    except Exception:
        im = Image.new("RGB", (300, 300), "#303947")

    target_ratio = size[0] / size[1]
    ratio = im.width / im.height
    if ratio > target_ratio:
        nw = int(im.height * target_ratio)
        x = (im.width - nw) // 2
        im = im.crop((x, 0, x + nw, im.height))
    else:
        nh = int(im.width / target_ratio)
        y = (im.height - nh) // 2
        im = im.crop((0, y, im.width, y + nh))
    return im.resize(size, Image.Resampling.LANCZOS)


def paste_rounded(base, avatar, xy, radius=18):
    x, y = xy
    mask = Image.new("L", avatar.size, 0)
    md = ImageDraw.Draw(mask)
    md.rounded_rectangle((0, 0, avatar.width - 1, avatar.height - 1), radius, fill=255)
    base.paste(avatar, (x, y), mask)


def draw_card(draw, x, y, rank, suit="♠", scale=1.0):
    cw, ch = int(82 * scale), int(100 * scale)
    rounded(draw, (x, y, x + cw, y + ch), 10, "#f7f5fb", outline="#ddd8e9", width=1)
    red = suit in ("♥", "♦")
    col = "#c84b59" if red else "#171625"

    draw.text((x + 8, y + 2), str(rank), font=font(int(26 * scale), True), fill=col)
    draw.text((x + cw / 2, y + ch / 2 + 8), suit, font=font(int(35 * scale), True), fill=col, anchor="mm")
    return cw


def calculate_score(hand):
    score = 0
    aces = 0
    for card in hand:
        rank = card[0]
        value = card[2]
        if rank == "A":
            aces += 1
            score += 11
        else:
            score += value

    while score > 21 and aces > 0:
        score -= 10
        aces -= 1

    return score


async def fetch_avatar_bytes(user: discord.abc.User) -> bytes | None:
    try:
        buf = io.BytesIO()
        await user.display_avatar.replace(size=256).save(buf)
        return buf.getvalue()
    except Exception:
        return None


def render_pvp_blackjack_image(
    p1, p2, p1_cards, p2_cards, bet, status, current_turn_id,
    p1_avatar_bytes: bytes | None = None, p2_avatar_bytes: bytes | None = None
):
    im = Image.new("RGB", (W, H), "#242334")
    d = ImageDraw.Draw(im)

    rounded(d, (24, 18, 1512, 978), 22, "#191925", outline="#29283d", width=2)
    d.text((768, 68), "♠  Блэкджек Дуэль  ♠", font=font(62, True), fill="#c8b8f3", anchor="mm")
    d.line((67, 115, 487, 115), fill="#37344e", width=4)
    d.line((1049, 115, 1470, 115), fill="#37344e", width=4)
    d.text((768, 136), f"Банк: {bet * 2:,}".replace(",", " "), font=font(36, True), fill="#c8b8f3", anchor="mm")

    d.text((222, 151), p1.display_name, font=font(38, True), fill="#c8b8f3", anchor="mm")
    avp1 = fit_avatar_from_bytes(p1_avatar_bytes)
    paste_rounded(im, avp1, (58, 184), 18)

    d.text((1324, 151), p2.display_name, font=font(38, True), fill="#c8b8f3", anchor="mm")
    avp2 = fit_avatar_from_bytes(p2_avatar_bytes)
    paste_rounded(im, avp2, (1159, 184), 18)

    d = ImageDraw.Draw(im)
    rounded(d, (410, 177, 1129, 723), 24, "#172a2d", outline="#303947", width=8)
    rounded(d, (434, 201, 1105, 697), 30, "#1b3437", outline="#203d40", width=3)
    d.ellipse((470, 220, 1070, 655), fill="#1b3437", outline="#244447", width=5)
    d.text((770, 420), "♠", font=font(180, True), fill="#294347", anchor="mm")

    p1_active = (current_turn_id == p1.id)
    p1_outline = "#5368df" if p1_active else "#302d45"
    p1_width = 4 if p1_active else 2
    rounded(d, (50, 492, 394, 723), 20, "#171724", outline=p1_outline, width=p1_width)
    d.text((222, 524), "Карты:", font=font(28, True), fill="#bba9eb", anchor="mm")

    if len(p1_cards) > 0:
        card_spacing = min(100, 300 // len(p1_cards))
        total_width = card_spacing * (len(p1_cards) - 1) + 82
        start_x = 222 - total_width // 2
        for i, (rank, suit, _) in enumerate(p1_cards):
            draw_card(d, start_x + i * card_spacing, 555, rank, suit)

    p1_score = calculate_score(p1_cards)
    d.text((222, 690), f"Счёт: {p1_score}", font=font(42, True), fill="#ffffff", anchor="mm")

    p2_active = (current_turn_id == p2.id)
    p2_outline = "#5368df" if p2_active else "#302d45"
    p2_width = 4 if p2_active else 2
    rounded(d, (1152, 492, 1490, 723), 20, "#171724", outline=p2_outline, width=p2_width)
    d.text((1321, 524), "Карты:", font=font(28, True), fill="#bba9eb", anchor="mm")

    if len(p2_cards) > 0:
        card_spacing = min(100, 300 // len(p2_cards))
        total_width = card_spacing * (len(p2_cards) - 1) + 82
        start_x = 1321 - total_width // 2
        for i, (rank, suit, _) in enumerate(p2_cards):
            draw_card(d, start_x + i * card_spacing, 555, rank, suit)

    p2_score = calculate_score(p2_cards)
    d.text((1321, 690), f"Счёт: {p2_score}", font=font(42, True), fill="#ffffff", anchor="mm")

    rounded(d, (50, 876, 1488, 964), 18, "#191925", outline="#5368df", width=3)
    d.text((768, 920), status, font=font(36, True), fill="#bba9eb", anchor="mm")

    buffer = io.BytesIO()
    im.save(buffer, format="PNG", compress_level=1)
    buffer.seek(0)

    return discord.File(buffer, filename="blackjack_pvp.png")


class BlackjackPvPView(discord.ui.View):
    def __init__(
        self, bot, bet, p1, p2, p1_hand, p2_hand, deck, guild,
        p1_avatar_bytes: bytes | None = None, p2_avatar_bytes: bytes | None = None
    ):
        # Даём игрокам больше времени на ход; при бездействии ставки возвращаются.
        super().__init__(timeout=600.0)
        self.bot = bot
        self.bet = bet
        self.p1 = p1
        self.p2 = p2
        self.p1_hand = p1_hand
        self.p2_hand = p2_hand
        self.deck = deck
        self.guild = guild
        self.p1_avatar_bytes = p1_avatar_bytes
        self.p2_avatar_bytes = p2_avatar_bytes
        self.current_turn = p1.id
        self.p1_done = False
        self.p2_done = False
        self.message = None
        self.busy = False
        self.finished = False

    def _build_file(self, status: str, turn_id: int | None) -> discord.File:
        return render_pvp_blackjack_image(
            self.p1,
            self.p2,
            self.p1_hand,
            self.p2_hand,
            self.bet,
            status,
            turn_id,
            p1_avatar_bytes=self.p1_avatar_bytes,
            p2_avatar_bytes=self.p2_avatar_bytes,
        )

    async def _apply_board_update(self, interaction, embed, file):
        if interaction is not None and interaction.response.is_done():
            try:
                await interaction.edit_original_response(embed=embed, attachments=[file], view=self)
                return
            except discord.HTTPException:
                pass

        target_msg = self.message or (interaction.message if interaction else None)
        if target_msg:
            await target_msg.edit(embed=embed, attachments=[file], view=self)

    async def update_board(self, interaction):
        turn_name = self.p1.display_name if self.current_turn == self.p1.id else self.p2.display_name
        file = self._build_file(f"Ход: {turn_name}", self.current_turn)

        embed = discord.Embed(description=f"Ход: {turn_name}", color=discord.Color.blue())
        embed.set_image(url="attachment://blackjack_pvp.png")
        await self._apply_board_update(interaction, embed, file)

    async def end_game(self, interaction=None, message=None):
        # Защита от повторного завершения и двойной выплаты.
        if self.finished:
            return
        self.finished = True

        if message and not self.message:
            self.message = message

        p1_score = calculate_score(self.p1_hand)
        p2_score = calculate_score(self.p2_hand)

        if p1_score > 21 and p2_score > 21:
            async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
                await db.execute("UPDATE users SET eco_source='pvp',balance = balance + ? WHERE user_id = ?", (self.bet, self.p1.id))
                await db.execute("UPDATE users SET eco_source='pvp',balance = balance + ? WHERE user_id = ?", (self.bet, self.p2.id))
                await pvp_result(db, self.p1, self.p2, None)
                await db.commit()
            text = "У обоих перебор! Ничья."
            color = discord.Color.light_grey()

        elif p1_score > 21:
            async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
                await db.execute("UPDATE users SET eco_source='pvp',balance = balance + ? WHERE user_id = ?", (self.bet * 2, self.p2.id))
                await pvp_result(db, self.p1, self.p2, self.p2.id)
                await db.commit()
            text = f"{self.p2.display_name} забирает банк!"
            color = discord.Color.green()

        elif p2_score > 21:
            async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
                await db.execute("UPDATE users SET eco_source='pvp',balance = balance + ? WHERE user_id = ?", (self.bet * 2, self.p1.id))
                await pvp_result(db, self.p1, self.p2, self.p1.id)
                await db.commit()
            text = f"{self.p1.display_name} забирает банк!"
            color = discord.Color.green()

        elif p1_score == 21 and p2_score == 21:
            async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
                await db.execute("UPDATE users SET eco_source='pvp',balance = balance + ? WHERE user_id = ?", (self.bet, self.p1.id))
                await db.execute("UPDATE users SET eco_source='pvp',balance = balance + ? WHERE user_id = ?", (self.bet, self.p2.id))
                await pvp_result(db, self.p1, self.p2, None)
                await db.commit()
            text = "У обоих Блэкджек! Ничья."
            color = discord.Color.light_grey()

        elif p1_score == 21:
            async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
                await db.execute("UPDATE users SET eco_source='pvp',balance = balance + ? WHERE user_id = ?", (self.bet * 2, self.p1.id))
                await pvp_result(db, self.p1, self.p2, self.p1.id)
                await db.commit()
            text = f"{self.p1.display_name} собрал Блэкджек и забирает банк!"
            color = discord.Color.green()

        elif p2_score == 21:
            async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
                await db.execute("UPDATE users SET eco_source='pvp',balance = balance + ? WHERE user_id = ?", (self.bet * 2, self.p2.id))
                await pvp_result(db, self.p1, self.p2, self.p2.id)
                await db.commit()
            text = f"{self.p2.display_name} собрал Блэкджек и забирает банк!"
            color = discord.Color.green()

        elif p1_score > p2_score:
            async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
                await db.execute("UPDATE users SET eco_source='pvp',balance = balance + ? WHERE user_id = ?", (self.bet * 2, self.p1.id))
                await pvp_result(db, self.p1, self.p2, self.p1.id)
                await db.commit()
            text = f"{self.p1.display_name} побеждает! ({p1_score} против {p2_score})"
            color = discord.Color.green()

        elif p2_score > p1_score:
            async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
                await db.execute("UPDATE users SET eco_source='pvp',balance = balance + ? WHERE user_id = ?", (self.bet * 2, self.p2.id))
                await pvp_result(db, self.p1, self.p2, self.p2.id)
                await db.commit()
            text = f"{self.p2.display_name} побеждает! ({p2_score} против {p1_score})"
            color = discord.Color.green()

        else:
            async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
                await db.execute("UPDATE users SET eco_source='pvp',balance = balance + ? WHERE user_id = ?", (self.bet, self.p1.id))
                await db.execute("UPDATE users SET eco_source='pvp',balance = balance + ? WHERE user_id = ?", (self.bet, self.p2.id))
                await pvp_result(db, self.p1, self.p2, None)
                await db.commit()
            text = f"Ничья! У обоих {p1_score} очков."
            color = discord.Color.light_grey()

        file = self._build_file(text, None)

        embed = discord.Embed(description=text, color=color)
        embed.set_image(url="attachment://blackjack_pvp.png")

        for child in self.children:
            child.disabled = True

        await self._apply_board_update(interaction, embed, file)
        self.stop()

    async def handle_action(self, interaction, action):
        if self.finished:
            await interaction.response.send_message("⌛ Эта партия уже завершена.", ephemeral=True)
            return

        if interaction.user.id not in (self.p1.id, self.p2.id):
            await interaction.response.send_message("❌ Вы не участвуете в этой дуэли!", ephemeral=True)
            return

        if interaction.user.id != self.current_turn:
            await interaction.response.send_message("❌ Сейчас не ваш ход!", ephemeral=True)
            return

        if self.busy:
            await interaction.response.defer()
            return

        self.busy = True
        try:
            await interaction.response.defer()

            is_p1 = (interaction.user.id == self.p1.id)
            hand = self.p1_hand if is_p1 else self.p2_hand

            if action == "hit":
                if self.deck:
                    hand.append(self.deck.pop())
                score = calculate_score(hand)

                if score > 21:
                    if is_p1:
                        self.p1_done = True
                    else:
                        self.p2_done = True
                    await self.end_game(interaction)
                    return

                if score == 21:
                    if is_p1:
                        self.p1_done = True
                        if not self.p2_done:
                            self.current_turn = self.p2.id
                            await self.update_board(interaction)
                            return
                    else:
                        self.p2_done = True
                        if not self.p1_done:
                            self.current_turn = self.p1.id
                            await self.update_board(interaction)
                            return
                    await self.end_game(interaction)
                    return

                await self.update_board(interaction)

            elif action == "stand":
                if is_p1:
                    self.p1_done = True
                else:
                    self.p2_done = True

                if self.p1_done and self.p2_done:
                    await self.end_game(interaction)
                else:
                    self.current_turn = self.p2.id if (is_p1 and not self.p2_done) else self.p1.id
                    await self.update_board(interaction)
        finally:
            self.busy = False

    async def on_timeout(self):
        # Ставки уже списаны при принятии вызова, поэтому при незавершённой
        # партии возвращаем каждому его первоначальную ставку.
        if self.finished:
            return
        self.finished = True

        try:
            async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
                await db.execute(
                    "UPDATE users SET eco_source='pvp',balance = balance + ? WHERE user_id = ?",
                    (self.bet, self.p1.id)
                )
                await db.execute(
                    "UPDATE users SET eco_source='pvp',balance = balance + ? WHERE user_id = ?",
                    (self.bet, self.p2.id)
                )
                await db.commit()
        except Exception:
            log.exception("Не удалось вернуть ставки после тайм-аута PvP-блэкджека")
            return

        for child in self.children:
            child.disabled = True

        if self.message:
            try:
                await self.message.edit(
                    content="⌛ Партия отменена из-за бездействия. Обе ставки возвращены игрокам.",
                    view=self
                )
            except discord.HTTPException:
                log.exception("Не удалось обновить сообщение после тайм-аута PvP-блэкджека")

    @discord.ui.button(label="Взять", style=discord.ButtonStyle.success, emoji="🃏")
    async def hit(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.handle_action(interaction, "hit")

    @discord.ui.button(label="Хватит", style=discord.ButtonStyle.danger, emoji="🛑")
    async def stand(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.handle_action(interaction, "stand")


class ChangeBetModal(discord.ui.Modal, title="Изменить ставку"):
    def __init__(self, original_bet, challenger, opponent, expected_user, parent_view=None):
        super().__init__()
        self.challenger = challenger
        self.opponent = opponent
        self.expected_user = expected_user
        self.parent_view = parent_view
        self.bet_input = discord.ui.TextInput(
            label="Новая ставка",
            placeholder=f"Текущая: {original_bet}",
            max_length=10,
            required=True
        )
        self.add_item(self.bet_input)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            new_bet = int(self.bet_input.value.strip())
            if new_bet <= 0:
                raise ValueError
        except ValueError:
            await interaction.response.send_message("❌ Ставка должна быть положительным числом!", ephemeral=True)
            return

        if self.parent_view and not self.parent_view.resolved:
            self.parent_view.resolved = True
            self.parent_view.stop()
            for child in self.parent_view.children:
                child.disabled = True
            if self.parent_view.message:
                try:
                    await self.parent_view.message.edit(view=self.parent_view)
                except discord.HTTPException:
                    pass

        new_expected_user = self.challenger if interaction.user.id == self.opponent.id else self.opponent
        view = ChallengeView(self.challenger, self.opponent, new_bet, expected_user=new_expected_user)

        embed = discord.Embed(
            title="⚔️ Встречное предложение!",
            description=f"{interaction.user.mention} предлагает сыграть в Блэкджек на **{new_bet:,}** {COIN}.\n\n{new_expected_user.mention}, вы согласны?",
            color=discord.Color.orange()
        )

        await interaction.response.send_message(content=new_expected_user.mention, embed=embed, view=view)
        view.message = await interaction.original_response()


class ChallengeView(discord.ui.View):
    def __init__(self, challenger, opponent, bet, expected_user):
        super().__init__(timeout=120)
        self.challenger = challenger
        self.opponent = opponent
        self.bet = bet
        self.expected_user = expected_user
        self.message = None
        self.resolved = False

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if self.resolved:
            await interaction.response.send_message("❌ Этот вызов уже завершён.", ephemeral=True)
            return False
        if interaction.user.id != self.expected_user.id:
            await interaction.response.send_message("❌ Это предложение не для вас.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Принять", style=discord.ButtonStyle.success, emoji="🎮")
    async def accept(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer()
        p1, p2 = self.challenger, self.opponent

        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            today_str = datetime.now().strftime("%Y-%m-%d")

            async with db.execute(
                "SELECT currency_symbol, bj_pvp_min_bet, bj_pvp_max_bet, bj_pvp_daily_limit FROM settings WHERE id = 1"
            ) as cursor:
                row = await cursor.fetchone()
                if not row:
                    await interaction.followup.send("❌ Не найдены настройки PvP Блэкджека в базе.", ephemeral=True)
                    return
                symbol, min_bet, max_bet, daily_limit = row

            if self.bet < min_bet or self.bet > max_bet:
                await interaction.followup.send(f"❌ Ставка должна быть от {min_bet:,} до {max_bet:,} {COIN}.", ephemeral=True)
                return

            await db.execute("BEGIN IMMEDIATE")
            player_updates = []
            for player in [p1, p2]:
                has_ludik_role = any(r.id == LUDIK_ROLE_ID for r in player.roles)
                actual_limit = daily_limit * 2 if has_ludik_role else daily_limit

                async with db.execute(
                    "SELECT last_bj_pvp_date, bj_pvp_plays_today, balance FROM users WHERE user_id = ?",
                    (player.id,)
                ) as cursor:
                    row = await cursor.fetchone()
                    if row:
                        last_date, plays_today, bal = row
                    else:
                        last_date, plays_today, bal = "", 0, 0

                if last_date != today_str:
                    plays_today = 0

                if plays_today >= actual_limit:
                    await db.rollback()
                    await interaction.followup.send(
                        f"❌ {player.mention} достиг дневного лимита в **{actual_limit}** игр PvP Блэкджек!",
                        ephemeral=True
                    )
                    return

                if bal < self.bet:
                    await db.rollback()
                    await interaction.followup.send(
                        f"❌ У {player.mention} недостаточно средств для ставки **{self.bet:,}** {COIN}!",
                        ephemeral=True
                    )
                    return

                player_updates.append((player.id, today_str, plays_today + 1, self.bet))

            for uid, d_str, new_plays, bet_amount in player_updates:
                await db.execute(
                    """
                    INSERT INTO users (user_id, balance, last_bj_pvp_date, bj_pvp_plays_today)
                    VALUES (?, 0, ?, ?)
                    ON CONFLICT(user_id) DO UPDATE SET
                        eco_source='pvp',balance = balance - ?,
                        last_bj_pvp_date = ?,
                        bj_pvp_plays_today = ?
                    """,
                    (uid, d_str, new_plays, bet_amount, d_str, new_plays)
                )
                await advance(db, uid, "casino", member=p1 if uid==p1.id else p2,
                              unique={"game_modes":"bj_pvp"})

            await db.commit()

        self.resolved = True
        self.stop()

        cog = interaction.client.get_cog("BlackjackPvP")
        target_message = self.message or interaction.message
        if cog:
            await cog.start_game(p1, p2, self.bet, interaction.guild, target_message)
        else:
            await interaction.followup.send("❌ Ког BlackjackPvP не найден.", ephemeral=True)

    @discord.ui.button(label="Изменить ставку", style=discord.ButtonStyle.primary, emoji="✏️")
    async def change_bet(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(
            ChangeBetModal(self.bet, self.challenger, self.opponent, self.expected_user, parent_view=self)
        )

    @discord.ui.button(label="Отклонить", style=discord.ButtonStyle.secondary, emoji="✖️")
    async def decline(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.resolved = True
        self.stop()
        for child in self.children:
            child.disabled = True
        await interaction.response.edit_message(content="❌ Вызов отклонен.", view=self)

    async def on_timeout(self):
        if self.resolved:
            return
        self.resolved = True
        for child in self.children:
            child.disabled = True
        if self.message:
            try:
                await self.message.edit(content="⌛ Время принятия вызова истекло.", view=self)
            except discord.HTTPException:
                pass


class BlackjackPvP(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    async def start_game(self, p1, p2, bet, guild, message):
        suits = ["♠", "♥", "♦", "♣"]
        ranks = [
            ("2", 2), ("3", 3), ("4", 4), ("5", 5), ("6", 6), ("7", 7),
            ("8", 8), ("9", 9), ("10", 10), ("J", 10), ("Q", 10), ("K", 10), ("A", 11)
        ]
        deck = [(r, s, v) for s in suits for r, v in ranks]
        random.shuffle(deck)

        p1_hand = [deck.pop(), deck.pop()]
        p2_hand = [deck.pop(), deck.pop()]

        p1_avatar_bytes = await fetch_avatar_bytes(p1)
        p2_avatar_bytes = await fetch_avatar_bytes(p2)

        view = BlackjackPvPView(
            self.bot, bet, p1, p2, p1_hand, p2_hand, deck, guild,
            p1_avatar_bytes=p1_avatar_bytes, p2_avatar_bytes=p2_avatar_bytes
        )

        if calculate_score(p1_hand) == 21 or calculate_score(p2_hand) == 21:
            await view.end_game(None, message)
            return

        file = render_pvp_blackjack_image(
            p1, p2, p1_hand, p2_hand, bet, f"Ход: {p1.display_name}", p1.id,
            p1_avatar_bytes=p1_avatar_bytes, p2_avatar_bytes=p2_avatar_bytes
        )

        embed = discord.Embed(description=f"Ход: {p1.display_name}", color=discord.Color.blue())
        embed.set_image(url="attachment://blackjack_pvp.png")

        target_msg = message or view.message
        if target_msg:
            await target_msg.edit(content="🎮 Игра началась!", embed=embed, attachments=[file], view=view)
            view.message = target_msg

    @app_commands.command(name="blackjack_pvp", description="Вызвать игрока на дуэль в Блэкджек")
    async def blackjack_pvp(self, interaction: discord.Interaction, opponent: discord.Member, bet: int):
        if opponent.bot or opponent.id == interaction.user.id:
            await interaction.response.send_message("❌ Выбери реального противника!", ephemeral=True)
            return

        if bet <= 0:
            await interaction.response.send_message("❌ Ставка должна быть больше нуля!", ephemeral=True)
            return

        view = ChallengeView(interaction.user, opponent, bet, expected_user=opponent)

        embed = discord.Embed(
            title="⚔️ Вызов на дуэль!",
            description=f"{interaction.user.mention} вызывает {opponent.mention} на игру в Блэкджек.\n\n"
                        f"Ставка: **{bet:,}** {COIN}.\n\n"
                        f"{opponent.mention}, ты принимаешь вызов?",
            color=discord.Color.blurple()
        )

        await interaction.response.send_message(content=opponent.mention, embed=embed, view=view)
        view.message = await interaction.original_response()


async def setup(bot):
    await bot.add_cog(BlackjackPvP(bot))
