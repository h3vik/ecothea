import discord
from discord.ext import commands
from discord import app_commands
import aiosqlite
import random
import logging
import io
import os
from datetime import datetime
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont
from core.config import DB_PATH, DB_TIMEOUT

LUDIK_ROLE_ID = 1575241609019265186

W, H = 1536, 1024
BASE = Path(__file__).resolve().parent.parent
ASSETS_DIR = BASE / "assets"


def _has_beggar_role(member: discord.abc.User | None) -> bool:
    if isinstance(member, discord.Member):
        return any("Нищий" in r.name for r in member.roles)
    return False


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


def fit_avatar(path, size=(327, 286)):
    try:
        im = Image.open(path).convert("RGB")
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


def draw_card(draw, x, y, rank, suit="♠", face_down=False, scale=1.0):
    cw, ch = int(82 * scale), int(100 * scale)
    if face_down:
        rounded(draw, (x, y, x + cw, y + ch), 12, "#503b8e", outline="#9a7bea", width=4)
        rounded(draw, (x + 7, y + 7, x + cw - 7, y + ch - 7), 8, "#59439b", outline="#9d87e8", width=2)
        draw.text((x + cw / 2, y + ch / 2), "♠", font=font(int(43 * scale), True), fill="#a993ed", anchor="mm")
        return cw

    rounded(draw, (x, y, x + cw, y + ch), 12, "#f7f5fb", outline="#ddd8e9", width=1)
    red = suit in ("♥", "♦")
    col = "#c84b59" if red else "#171625"

    draw.text((x + 10, y + 3), str(rank), font=font(int(32 * scale), True), fill=col)
    draw.text((x + cw / 2, y + ch / 2 + 10), suit, font=font(int(43 * scale), True), fill=col, anchor="mm")
    return cw


async def render_blackjack_image(player, dealer, player_cards, dealer_cards, bet, symbol, status, hide_dealer=True):
    p_avatar_path = f"temp_{player.id}.png"

    ASSETS_DIR.mkdir(parents=True, exist_ok=True)
    d_avatar_path = ASSETS_DIR / "dealer_avatar.png"

    try:
        await player.display_avatar.replace(size=256).save(p_avatar_path)
        if not d_avatar_path.exists():
            await dealer.display_avatar.replace(size=256).save(d_avatar_path)
    except Exception:
        pass

    im = Image.new("RGB", (W, H), "#242334")
    d = ImageDraw.Draw(im)

    rounded(d, (24, 18, 1512, 978), 22, "#191925", outline="#29283d", width=2)

    d.text((768, 68), "♠  Блэкджек  ♠", font=font(62, True), fill="#c8b8f3", anchor="mm")
    d.line((67, 115, 487, 115), fill="#37344e", width=4)
    d.line((1049, 115, 1470, 115), fill="#37344e", width=4)

    d.text((768, 136), f"Ставка: {bet:,}".replace(",", " "), font=font(36, True), fill="#c8b8f3", anchor="mm")

    d.text((222, 151), player.display_name, font=font(38, True), fill="#c8b8f3", anchor="mm")
    d.text((1324, 151), "Дилер", font=font(38, True), fill="#c8b8f3", anchor="mm")

    avp = fit_avatar(p_avatar_path)
    avd = fit_avatar(str(d_avatar_path))
    paste_rounded(im, avp, (58, 184), 18)
    paste_rounded(im, avd, (1159, 184), 18)
    d = ImageDraw.Draw(im)

    rounded(d, (410, 177, 1129, 723), 24, "#172a2d", outline="#303947", width=8)
    rounded(d, (434, 201, 1105, 697), 30, "#1b3437", outline="#203d40", width=3)
    d.ellipse((470, 220, 1070, 655), fill="#1b3437", outline="#244447", width=5)
    d.text((770, 420), "♠", font=font(180, True), fill="#294347", anchor="mm")

    max_width = 344 - 40
    rounded(d, (50, 492, 394, 723), 20, "#171724", outline="#302d45", width=2)
    d.text((222, 524), "Ваши карты:", font=font(28, True), fill="#bba9eb", anchor="mm")

    if len(player_cards) > 0:
        card_spacing = min(100, max_width // len(player_cards))
        total_width = card_spacing * (len(player_cards) - 1) + 82
        start_x = 222 - total_width // 2
        for i, (rank, suit, _) in enumerate(player_cards):
            draw_card(d, start_x + i * card_spacing, 555, rank, suit)

    p_score = calculate_score(player_cards)
    d.text((222, 690), f"Счёт: {p_score}", font=font(42, True), fill="#ffffff", anchor="mm")

    rounded(d, (1152, 492, 1490, 723), 20, "#171724", outline="#302d45", width=2)
    d.text((1321, 524), "Карты дилера:", font=font(28, True), fill="#bba9eb", anchor="mm")

    if len(dealer_cards) > 0:
        card_spacing = min(100, max_width // len(dealer_cards))
        total_width = card_spacing * (len(dealer_cards) - 1) + 82
        start_x = 1321 - total_width // 2
        for i, (rank, suit, val) in enumerate(dealer_cards):
            down = hide_dealer and i == 1
            draw_card(d, start_x + i * card_spacing, 555, rank, suit, face_down=down)

    if hide_dealer and len(dealer_cards) > 1:
        d_score = dealer_cards[0][2]
    else:
        d_score = calculate_score(dealer_cards)

    d.text((1321, 690), f"Счёт: {d_score if not hide_dealer else '?'}", font=font(42, True), fill="#ffffff", anchor="mm")

    rounded(d, (50, 876, 1488, 964), 18, "#191925", outline="#5368df", width=3)
    d.text((768, 920), status, font=font(36, True), fill="#bba9eb", anchor="mm")

    buffer = io.BytesIO()
    im.save(buffer, format="PNG", compress_level=1)
    buffer.seek(0)

    try:
        os.remove(p_avatar_path)
    except Exception:
        pass

    return discord.File(buffer, filename="blackjack.png")


def calculate_score(hand):
    score = sum(card[2] for card in hand)
    aces = sum(1 for card in hand if card[0] == "A")
    while score > 21 and aces > 0:
        score -= 10
        aces -= 1
    return score


async def advance_casino_quest(db, user_id: int):
    now = datetime.now()
    today = now.strftime("%Y-%m-%d")
    current_week = now.strftime("%Y-W%W")
    current_month = now.strftime("%Y-%m")

    async with db.execute(
        "SELECT id, progress, target, is_completed, period, last_reset FROM user_quests WHERE user_id = ? AND quest_type = 'casino' AND is_completed = 0",
        (user_id,)
    ) as q_cursor:
        quests = await q_cursor.fetchall()

    for q in quests:
        q_id, progress, target, is_completed, period, last_reset = q
        is_valid = (
            (period == "daily" and last_reset == today)
            or (period == "weekly" and last_reset == current_week)
            or (period == "monthly" and last_reset == current_month)
        )
        if is_valid:
            new_progress = progress + 1
            if new_progress >= target:
                await db.execute("UPDATE user_quests SET progress = ?, is_completed = 1 WHERE id = ?", (target, q_id))
            else:
                await db.execute("UPDATE user_quests SET progress = ? WHERE id = ?", (new_progress, q_id))


class BlackjackVisualView(discord.ui.View):
    def __init__(self, bot, bet, symbol, player_hand, dealer_hand, deck, user_id, guild):
        # 10 минут на ход; при бездействии возвращаем текущую ставку, включая удвоение.
        super().__init__(timeout=600.0)
        self.bot = bot
        self.bet = bet
        self.symbol = symbol
        self.player_hand = player_hand
        self.dealer_hand = dealer_hand
        self.deck = deck
        self.user_id = user_id
        self.guild = guild
        self.message = None
        self.finished = False

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("❌ Это не ваша игра!", ephemeral=True)
            return False
        return True

    async def update_board(self, interaction, status, hide_dealer=True):
        player = self.guild.get_member(self.user_id) or await self.bot.fetch_user(self.user_id)
        dealer = self.bot.user

        file = await render_blackjack_image(player, dealer, self.player_hand, self.dealer_hand, self.bet, self.symbol, status, hide_dealer)

        embed = discord.Embed(description="Выберите действие", color=discord.Color.blue())
        embed.set_image(url="attachment://blackjack.png")

        if interaction.response.is_done():
            await interaction.edit_original_response(embed=embed, attachments=[file], view=self)
        else:
            await interaction.response.edit_message(embed=embed, attachments=[file], view=self)

    async def end_game(self, interaction, result, current_bet=None):
        if self.finished:
            return
        self.finished = True

        if current_bet is None:
            current_bet = self.bet

        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            async with db.execute("SELECT balance FROM users WHERE user_id = ?", (self.user_id,)) as cursor:
                row = await cursor.fetchone()
                balance = row[0] if row else 0

            if result == "blackjack":
                win_amount = int(current_bet * 2.5)
                new_balance = balance + win_amount
                text = f"БЛЭКДЖЕК! Выигрыш: +{win_amount - current_bet:,}"
                embed_color = discord.Color.gold()
            elif result == "win":
                win_amount = current_bet * 2
                new_balance = balance + win_amount
                text = f"Победа! Выигрыш: +{win_amount - current_bet:,}"
                embed_color = discord.Color.green()
            elif result == "draw":
                new_balance = balance + current_bet
                text = "Ничья. Ставка возвращена."
                embed_color = discord.Color.light_grey()
            else:
                new_balance = balance
                text = "Вы проиграли."
                embed_color = discord.Color.red()

            await db.execute("UPDATE users SET balance = ? WHERE user_id = ?", (new_balance, self.user_id))
            await db.commit()

        player = self.guild.get_member(self.user_id) or await self.bot.fetch_user(self.user_id)
        dealer = self.bot.user

        file = await render_blackjack_image(player, dealer, self.player_hand, self.dealer_hand, current_bet, self.symbol, text, hide_dealer=False)

        embed = discord.Embed(description=text, color=embed_color)
        embed.set_image(url="attachment://blackjack.png")
        embed.set_footer(text=f"Ваш баланс: {new_balance:,}")

        for child in self.children:
            child.disabled = True

        if interaction.response.is_done():
            await interaction.edit_original_response(embed=embed, attachments=[file], view=self)
        else:
            await interaction.response.edit_message(embed=embed, attachments=[file], view=self)

    async def on_timeout(self):
        # Возвращаем всю текущую ставку: если игрок удвоил её, возвращается и добавленная часть.
        if self.finished:
            return
        self.finished = True

        try:
            async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
                await db.execute(
                    "UPDATE users SET balance = balance + ? WHERE user_id = ?",
                    (self.bet, self.user_id)
                )
                await db.commit()
        except Exception:
            logging.exception("Не удалось вернуть ставку после тайм-аута обычного блэкджека")
            return

        for child in self.children:
            child.disabled = True

        if self.message:
            try:
                await self.message.edit(
                    content=f"⌛ Игра отменена из-за бездействия. Ставка **{self.bet:,}** {self.symbol} возвращена.",
                    view=self
                )
            except discord.HTTPException:
                logging.exception("Не удалось обновить сообщение после тайм-аута обычного блэкджека")

    async def _run_stand(self, interaction: discord.Interaction):
        if not interaction.response.is_done():
            await interaction.response.defer()

        while calculate_score(self.dealer_hand) < 17:
            self.dealer_hand.append(self.deck.pop())

        player_score = calculate_score(self.player_hand)
        dealer_score = calculate_score(self.dealer_hand)

        if dealer_score > 21 or player_score > dealer_score:
            await self.end_game(interaction, "win")
        elif player_score == dealer_score:
            await self.end_game(interaction, "draw")
        else:
            await self.end_game(interaction, "lose")

    @discord.ui.button(label="Взять", style=discord.ButtonStyle.success, emoji="🃏")
    async def hit(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.finished:
            await interaction.response.send_message("⌛ Эта игра уже завершена.", ephemeral=True)
            return
        await interaction.response.defer()
        self.player_hand.append(self.deck.pop())
        score = calculate_score(self.player_hand)

        if score > 21:
            await self.end_game(interaction, "lose")
            return

        if score == 21:
            for child in self.children:
                child.disabled = True
            await self._run_stand(interaction)
            return

        for child in self.children:
            if child.label == "Удвоить":
                child.disabled = True

        await self.update_board(interaction, "Ваш ход", hide_dealer=True)

    @discord.ui.button(label="Хватит", style=discord.ButtonStyle.danger, emoji="🛑")
    async def stand_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.finished:
            await interaction.response.send_message("⌛ Эта игра уже завершена.", ephemeral=True)
            return
        await self._run_stand(interaction)

    @discord.ui.button(label="Удвоить", style=discord.ButtonStyle.primary, emoji="💰")
    async def double_down(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.finished:
            await interaction.response.send_message("⌛ Эта игра уже завершена.", ephemeral=True)
            return
        await interaction.response.defer()

        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            async with db.execute("SELECT balance FROM users WHERE user_id = ?", (self.user_id,)) as cursor:
                row = await cursor.fetchone()
                balance = row[0] if row else 0

            if balance < self.bet:
                await interaction.followup.send("❌ Недостаточно средств для удвоения!", ephemeral=True)
                return

            await db.execute("UPDATE users SET balance = balance - ? WHERE user_id = ?", (self.bet, self.user_id))
            await db.commit()

        self.bet *= 2
        self.player_hand.append(self.deck.pop())

        while calculate_score(self.dealer_hand) < 17:
            self.dealer_hand.append(self.deck.pop())

        player_score = calculate_score(self.player_hand)
        dealer_score = calculate_score(self.dealer_hand)

        if player_score > 21:
            await self.end_game(interaction, "lose")
        elif dealer_score > 21 or player_score > dealer_score:
            await self.end_game(interaction, "win")
        elif player_score == dealer_score:
            await self.end_game(interaction, "draw")
        else:
            await self.end_game(interaction, "lose")


class CasinoVisual(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="blackjack", description="Сыграть в Блэкджек с красивой картинкой")
    async def blackjack_visual(self, interaction: discord.Interaction, bet: int):
        if _has_beggar_role(interaction.user):
            await interaction.response.send_message(
                "❌ Роли **Нищий** запрещено играть в казино — сначала расплатитесь с долгами через `/work`!",
                ephemeral=True
            )
            return

        await interaction.response.defer()

        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            today_str = datetime.now().strftime("%Y-%m-%d")

            async with db.execute("SELECT currency_symbol, bj_min_bet, bj_max_bet, bj_daily_limit FROM settings WHERE id = 1") as cursor:
                row = await cursor.fetchone()
                symbol, min_bet, max_bet, daily_limit = row

            has_ludik_role = any(r.id == LUDIK_ROLE_ID for r in interaction.user.roles)
            actual_limit = daily_limit * 2 if has_ludik_role else daily_limit
            actual_max_bet = max_bet * 2 if has_ludik_role else max_bet

            if bet < min_bet:
                await interaction.followup.send(f"❌ Минимальная ставка — **{min_bet:,}** {symbol}.", ephemeral=True)
                return
            if bet > actual_max_bet:
                await interaction.followup.send(f"❌ Максимальная ставка — **{actual_max_bet:,}** {symbol}.", ephemeral=True)
                return

            async with db.execute("SELECT last_bj_date, bj_plays_today, balance FROM users WHERE user_id = ?", (interaction.user.id,)) as cursor:
                user_row = await cursor.fetchone()
                if not user_row:
                    await db.execute("INSERT INTO users (user_id, balance) VALUES (?, 0)", (interaction.user.id,))
                    await db.commit()
                    last_date, plays_today, balance = "", 0, 0
                else:
                    last_date, plays_today, balance = user_row

            if last_date != today_str:
                await db.execute("UPDATE users SET last_bj_date = ?, bj_plays_today = 0 WHERE user_id = ?", (today_str, interaction.user.id))
                await db.commit()
                plays_today = 0

            if plays_today >= actual_limit:
                await interaction.followup.send(f"❌ Вы достигли дневного лимита в **{actual_limit}** игр в Блэкджек!", ephemeral=True)
                return

            if balance < bet:
                await interaction.followup.send(f"❌ Недостаточно средств! Баланс: {balance:,}", ephemeral=True)
                return

            await db.execute("UPDATE users SET balance = balance - ?, bj_plays_today = bj_plays_today + 1 WHERE user_id = ?", (bet, interaction.user.id))
            await advance_casino_quest(db, interaction.user.id)
            await db.commit()

        suits = ["♠", "♥", "♦", "♣"]
        ranks = [("2", 2), ("3", 3), ("4", 4), ("5", 5), ("6", 6), ("7", 7), ("8", 8), ("9", 9), ("10", 10), ("J", 10), ("Q", 10), ("K", 10), ("A", 11)]
        deck = [(r, s, v) for s in suits for r, v in ranks]
        random.shuffle(deck)

        player_hand = [deck.pop(), deck.pop()]
        dealer_hand = [deck.pop(), deck.pop()]

        player_score = calculate_score(player_hand)

        if player_score == 21:
            async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
                win_amount = int(bet * 2.5)
                await db.execute("UPDATE users SET balance = balance + ? WHERE user_id = ?", (win_amount, interaction.user.id))
                await db.commit()

            player = interaction.user
            dealer = self.bot.user
            file = await render_blackjack_image(player, dealer, player_hand, dealer_hand, bet, symbol, "БЛЭКДЖЕК!", hide_dealer=False)
            embed = discord.Embed(description=f"Вы выиграли **{win_amount - bet:,}**!", color=discord.Color.gold())
            embed.set_image(url="attachment://blackjack.png")
            await interaction.followup.send(embed=embed, file=file)
            return

        view = BlackjackVisualView(self.bot, bet, symbol, player_hand, dealer_hand, deck, interaction.user.id, interaction.guild)

        player = interaction.user
        dealer = self.bot.user
        file = await render_blackjack_image(player, dealer, player_hand, dealer_hand, bet, symbol, "Ваш ход", hide_dealer=True)

        embed = discord.Embed(description="Выберите действие", color=discord.Color.blue())
        embed.set_image(url="attachment://blackjack.png")

        await interaction.followup.send(embed=embed, file=file, view=view)
        view.message = await interaction.original_response()


async def setup(bot):
    await bot.add_cog(CasinoVisual(bot))
