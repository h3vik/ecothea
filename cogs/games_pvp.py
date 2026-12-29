from core.quest_service import advance, pvp_result
import discord
from core.season import COIN
import logging
from discord.ext import commands
from discord import app_commands
import aiosqlite
import io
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


def paste_rounded(base, avatar, xy, radius=15):
    x, y = xy
    mask = Image.new("L", avatar.size, 0)
    md = ImageDraw.Draw(mask)
    md.rounded_rectangle((0, 0, avatar.width - 1, avatar.height - 1), radius, fill=255)
    base.paste(avatar, (x, y), mask)


def draw_x(draw, x, y, size, color):
    pad = size // 2
    draw.line((x - pad, y - pad, x + pad, y + pad), fill=color, width=15)
    draw.line((x + pad, y - pad, x - pad, y + pad), fill=color, width=15)


def draw_o(draw, x, y, size, color):
    pad = size // 2
    draw.ellipse((x - pad, y - pad, x + pad, y + pad), outline=color, width=15)


async def fetch_avatar_bytes(user: discord.abc.User) -> bytes | None:
    try:
        buf = io.BytesIO()
        await user.display_avatar.replace(size=256).save(buf)
        return buf.getvalue()
    except Exception:
        return None


def render_pvp_ttt_image(
    p1, p2, board, current_turn_id, status, winner_line=None,
    p1_avatar_bytes: bytes | None = None, p2_avatar_bytes: bytes | None = None
):
    im = Image.new("RGB", (W, H), "#1c1c24")
    d = ImageDraw.Draw(im)

    rounded(d, (24, 18, 1512, 978), 30, "#24232e", outline="#3b3850", width=3)

    draw_x(d, 420, 80, 40, "#a185f6")
    d.text((768, 80), "Крестики-нолики", font=font(60, True), fill="#a185f6", anchor="mm")
    draw_x(d, 1116, 80, 40, "#a185f6")

    d.text((768, 140), status, font=font(36, True), fill="#bba9eb", anchor="mm")

    d.text((222, 200), p1.display_name, font=font(38, True), fill="#c8b8f3", anchor="mm")
    avp1 = fit_avatar_from_bytes(p1_avatar_bytes, size=(300, 270))
    paste_rounded(im, avp1, (72, 230), 15)

    d = ImageDraw.Draw(im)
    rounded(d, (50, 520, 394, 750), 20, "#1c1c24", outline="#3b3850", width=2)
    d.text((222, 550), "Символ:", font=font(28, True), fill="#c8b8f3", anchor="mm")
    draw_x(d, 222, 650, 50, "#a185f6")

    d.text((1324, 200), p2.display_name, font=font(38, True), fill="#c8b8f3", anchor="mm")
    avp2 = fit_avatar_from_bytes(p2_avatar_bytes, size=(300, 270))
    paste_rounded(im, avp2, (1164, 230), 15)

    d = ImageDraw.Draw(im)
    rounded(d, (1152, 520, 1490, 750), 20, "#1c1c24", outline="#3b3850", width=2)
    d.text((1321, 550), "Символ:", font=font(28, True), fill="#c8b8f3", anchor="mm")
    draw_o(d, 1321, 650, 50, "#a185f6")

    rounded(d, (434, 190, 1105, 750), 25, "#1c1c24", outline="#3b3850", width=3)

    bx, by = 470, 230
    cell_w = 200
    cell_h = 150

    for row in range(3):
        for col in range(3):
            x1 = bx + col * cell_w
            y1 = by + row * cell_h
            x2 = x1 + cell_w
            y2 = y1 + cell_h
            d.rounded_rectangle((x1 + 10, y1 + 10, x2 - 10, y2 - 10), radius=15, outline="#5a5a7a", width=2)

    for i, cell in enumerate(board):
        row = i // 3
        col = i % 3
        cx = bx + col * cell_w + cell_w // 2
        cy = by + row * cell_h + cell_h // 2

        if winner_line and i in winner_line:
            d.rounded_rectangle((cx - 70, cy - 60, cx + 70, cy + 60), radius=15, fill="#3b3850")

        if cell == "X":
            draw_x(d, cx, cy, 45, "#a185f6")
        elif cell == "O":
            draw_o(d, cx, cy, 45, "#a185f6")

    rounded(d, (50, 820, 1488, 940), 20, "#1c1c24", outline="#3b3850", width=2)
    d.ellipse((72, 855, 112, 895), fill="#5368df")
    d.text((92, 875), "i", font=font(28, True), fill="white", anchor="mm")
    d.text((150, 875), "Побеждает тот, кто первым соберёт 3 символа в ряд!", font=font(28, True), fill="#a69abb", anchor="lm")

    buffer = io.BytesIO()
    im.save(buffer, format="PNG", compress_level=1)
    buffer.seek(0)

    return discord.File(buffer, filename="tictactoe_pvp_final.png")


def check_winner(board):
    lines = [
        (0, 1, 2), (3, 4, 5), (6, 7, 8),
        (0, 3, 6), (1, 4, 7), (2, 5, 8),
        (0, 4, 8), (2, 4, 6)
    ]
    for a, b, c in lines:
        if board[a] != " " and board[a] == board[b] == board[c]:
            return board[a], (a, b, c)
    return None, None


def is_full(board):
    return all(cell != " " for cell in board)


class TicTacToePvPButton(discord.ui.Button):
    def __init__(self, position, game_view):
        super().__init__(style=discord.ButtonStyle.secondary, label="⬜", row=position // 3)
        self.position = position
        self.game_view = game_view

    async def callback(self, interaction: discord.Interaction):
        if interaction.user.id not in (self.game_view.p1.id, self.game_view.p2.id):
            await interaction.response.send_message("❌ Вы не участвуете в этой дуэли!", ephemeral=True)
            return

        if interaction.user.id != self.game_view.current_turn:
            await interaction.response.send_message("❌ Сейчас не ваш ход!", ephemeral=True)
            return

        if self.game_view.finished or self.game_view.board[self.position] != " ":
            await interaction.response.defer()
            return

        if self.game_view.busy:
            await interaction.response.defer()
            return

        self.game_view.busy = True
        try:
            await interaction.response.defer()

            is_p1 = (interaction.user.id == self.game_view.p1.id)
            mark = "X" if is_p1 else "O"
            self.game_view.board[self.position] = mark

            winner, line = check_winner(self.game_view.board)
            if winner:
                await self.game_view.end_game(interaction, winner, line)
                return
            if is_full(self.game_view.board):
                await self.game_view.end_game(interaction, "draw", None)
                return

            self.game_view.current_turn = self.game_view.p2.id if is_p1 else self.game_view.p1.id
            await self.game_view.update_board(interaction)
        finally:
            self.game_view.busy = False


class TicTacToePvPView(discord.ui.View):
    def __init__(
        self, bot, bet, p1, p2, guild,
        p1_avatar_bytes: bytes | None = None, p2_avatar_bytes: bytes | None = None
    ):
        super().__init__(timeout=600.0)
        self.bot = bot
        self.bet = bet
        self.p1 = p1
        self.p2 = p2
        self.guild = guild
        self.p1_avatar_bytes = p1_avatar_bytes
        self.p2_avatar_bytes = p2_avatar_bytes
        self.board = [" " for _ in range(9)]
        self.current_turn = p1.id
        self.finished = False
        self.busy = False
        self.message = None

        for i in range(9):
            self.add_item(TicTacToePvPButton(i, self))

    def _build_file(self, status: str, turn_id: int | None, winner_line=None) -> discord.File:
        return render_pvp_ttt_image(
            self.p1,
            self.p2,
            self.board,
            turn_id,
            status,
            winner_line=winner_line,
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

        embed = discord.Embed(
            title=f"Ход: {turn_name}",
            description=f"💰 **Банк:** {self.bet * 2:,} {COIN}\n"
                        f"🏆 **За победу:** +{self.bet:,} {COIN}",
            color=discord.Color.blurple()
        )
        embed.set_image(url="attachment://tictactoe_pvp_final.png")
        await self._apply_board_update(interaction, embed, file)

    async def end_game(self, interaction, winner, line):
        self.finished = True
        for child in self.children:
            child.disabled = True

        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            if winner == "X":
                await db.execute(
                    """
                    INSERT INTO users (user_id, balance) VALUES (?, ?)
                    ON CONFLICT(user_id) DO UPDATE SET eco_source='pvp',balance = balance + ?
                    """,
                    (self.p1.id, self.bet * 2, self.bet * 2)
                )
                await pvp_result(db, self.p1, self.p2, self.p1.id)
                await db.commit()
                text = f"🏆 {self.p1.display_name} побеждает!\n💰 Получено: **{self.bet * 2:,}** {COIN}"
                color = discord.Color.green()
            elif winner == "O":
                await db.execute(
                    """
                    INSERT INTO users (user_id, balance) VALUES (?, ?)
                    ON CONFLICT(user_id) DO UPDATE SET eco_source='pvp',balance = balance + ?
                    """,
                    (self.p2.id, self.bet * 2, self.bet * 2)
                )
                await pvp_result(db, self.p1, self.p2, self.p2.id)
                await db.commit()
                text = f"🏆 {self.p2.display_name} побеждает!\n💰 Получено: **{self.bet * 2:,}** {COIN}"
                color = discord.Color.green()
            else:
                for uid in (self.p1.id, self.p2.id):
                    await db.execute(
                        """
                        INSERT INTO users (user_id, balance) VALUES (?, ?)
                        ON CONFLICT(user_id) DO UPDATE SET eco_source='pvp',balance = balance + ?
                        """,
                        (uid, self.bet, self.bet)
                    )
                await pvp_result(db, self.p1, self.p2, None)
                await db.commit()
                text = f"🤝 Ничья!\n🔄 Ставки возвращены по **{self.bet:,}** {COIN}"
                color = discord.Color.light_grey()

        file = self._build_file(text, None, winner_line=line)
        embed = discord.Embed(description=text, color=color)
        embed.set_image(url="attachment://tictactoe_pvp_final.png")
        await self._apply_board_update(interaction, embed, file)
        self.stop()

    async def on_timeout(self):
        if self.finished:
            return

        self.finished = True
        for child in self.children:
            child.disabled = True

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
            log.exception("Не удалось вернуть ставки после тайм-аута PvP крестиков-ноликов")
            return

        if self.message:
            try:
                await self.message.edit(
                    content="⌛ PvP-игра отменена из-за бездействия. Обе ставки возвращены.",
                    view=self
                )
            except discord.HTTPException:
                log.exception("Не удалось обновить сообщение после тайм-аута PvP крестиков-ноликов")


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
            target_old_msg = self.parent_view.message or interaction.message
            if target_old_msg:
                try:
                    await target_old_msg.edit(view=self.parent_view)
                except discord.HTTPException:
                    pass

        new_expected_user = self.challenger if interaction.user.id == self.opponent.id else self.opponent
        view = ChallengeView(self.challenger, self.opponent, new_bet, expected_user=new_expected_user)

        embed = discord.Embed(
            title="⚔️ Встречное предложение!",
            description=f"{interaction.user.mention} предлагает сыграть на **{new_bet:,}** {COIN}.\n\n{new_expected_user.mention}, вы согласны?",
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
                "SELECT ttt_pvp_min_bet, ttt_pvp_max_bet, ttt_pvp_daily_limit FROM settings WHERE id = 1"
            ) as cursor:
                row = await cursor.fetchone()
                if not row:
                    await interaction.followup.send("❌ Не найдены настройки PvP Крестиков в базе.", ephemeral=True)
                    return
                min_bet, max_bet, daily_limit = row

            if self.bet < min_bet or self.bet > max_bet:
                await interaction.followup.send(f"❌ Ставка должна быть от {min_bet:,} до {max_bet:,} {COIN}.", ephemeral=True)
                return

            await db.execute("BEGIN IMMEDIATE")
            player_updates = []
            for player in [p1, p2]:
                has_ludik_role = any(r.id == LUDIK_ROLE_ID for r in player.roles)
                actual_limit = daily_limit * 2 if has_ludik_role else daily_limit

                async with db.execute(
                    "SELECT last_ttt_pvp_date, ttt_pvp_plays_today, balance FROM users WHERE user_id = ?",
                    (player.id,)
                ) as cursor:
                    row = await cursor.fetchone()
                    if row:
                        last_date, wins_today, bal = row
                    else:
                        last_date, wins_today, bal = "", 0, 0

                if last_date != today_str:
                    wins_today = 0

                if wins_today >= actual_limit:
                    await db.rollback()
                    await interaction.followup.send(
                        f"❌ {player.mention} достиг дневного лимита в **{actual_limit}** игр в PvP Крестиках!",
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

                player_updates.append((player.id, today_str, wins_today + 1, self.bet))

            for uid, d_str, new_wins, bet_amount in player_updates:
                await db.execute(
                    """
                    INSERT INTO users (user_id, balance, last_ttt_pvp_date, ttt_pvp_plays_today)
                    VALUES (?, 0, ?, ?)
                    ON CONFLICT(user_id) DO UPDATE SET
                        eco_source='pvp',balance = balance - ?,
                        last_ttt_pvp_date = ?,
                        ttt_pvp_plays_today = ?
                    """,
                    (uid, d_str, new_wins, bet_amount, d_str, new_wins)
                )
                await advance(db, uid, "casino", member=p1 if uid==p1.id else p2,
                              unique={"game_modes":"ttt_pvp"})

            await db.commit()

        self.resolved = True
        self.stop()

        cog = interaction.client.get_cog("TicTacToePvP")
        target_message = self.message or interaction.message
        if cog:
            await cog.start_game(p1, p2, self.bet, interaction.guild, target_message)
        else:
            await interaction.followup.send("❌ Ког TicTacToePvP не найден.", ephemeral=True)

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


class TicTacToePvP(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    async def start_game(self, p1, p2, bet, guild, message):
        p1_avatar_bytes = await fetch_avatar_bytes(p1)
        p2_avatar_bytes = await fetch_avatar_bytes(p2)

        view = TicTacToePvPView(
            self.bot, bet, p1, p2, guild,
            p1_avatar_bytes=p1_avatar_bytes, p2_avatar_bytes=p2_avatar_bytes
        )
        file = render_pvp_ttt_image(
            p1, p2, view.board, p1.id, f"Ход: {p1.display_name}",
            p1_avatar_bytes=p1_avatar_bytes, p2_avatar_bytes=p2_avatar_bytes
        )

        embed = discord.Embed(
            title=f"Ход: {p1.display_name}",
            description=f"💰 **Банк:** {bet * 2:,} {COIN}\n"
                        f"🏆 **За победу:** +{bet:,} {COIN}",
            color=discord.Color.blurple()
        )
        embed.set_image(url="attachment://tictactoe_pvp_final.png")

        target_msg = message or view.message
        if target_msg:
            await target_msg.edit(content="🎮 Игра началась!", embed=embed, attachments=[file], view=view)
            view.message = target_msg

    @app_commands.command(name="tictactoe_pvp", description="Вызвать игрока на дуэль в Крестики-Нолики")
    async def pvp_ttt(self, interaction: discord.Interaction, opponent: discord.Member, bet: int):
        if opponent.bot or opponent.id == interaction.user.id:
            await interaction.response.send_message("❌ Выбери противника!", ephemeral=True)
            return

        if bet <= 0:
            await interaction.response.send_message("❌ Ставка должна быть больше нуля!", ephemeral=True)
            return

        view = ChallengeView(interaction.user, opponent, bet, expected_user=opponent)

        embed = discord.Embed(
            title="⚔️ Вызов на дуэль!",
            description=f"{interaction.user.mention} вызывает {opponent.mention} на игру в Крестики-Нолики.\n\n"
                        f"Ставка: **{bet:,}** {COIN}.\n\n"
                        f"{opponent.mention}, ты принимаешь вызов?",
            color=discord.Color.blurple()
        )

        await interaction.response.send_message(content=opponent.mention, embed=embed, view=view)
        view.message = await interaction.original_response()


async def setup(bot):
    await bot.add_cog(TicTacToePvP(bot))
