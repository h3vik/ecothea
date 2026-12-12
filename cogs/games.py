import discord
import logging
from discord.ext import commands
from discord import app_commands
import aiosqlite
import random
import io
import os
from datetime import datetime
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont
from core.config import DB_PATH, DB_TIMEOUT

LUDIK_ROLE_ID = 1575241609019265186

log = logging.getLogger(__name__)

W, H = 1536, 1024
BASE = Path(__file__).resolve().parent.parent
ASSETS_DIR = BASE / "assets"

HUMAN = "X"
BOT = "O"
EMPTY = " "

WIN_LINES = [
    (0, 1, 2), (3, 4, 5), (6, 7, 8),
    (0, 3, 6), (1, 4, 7), (2, 5, 8),
    (0, 4, 8), (2, 4, 6)
]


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


async def render_ttt_image(p1, p2, board, current_turn_id, status, winner_line=None):
    p1_avatar_path = f"temp_p1_{p1.id}.png"

    ASSETS_DIR.mkdir(parents=True, exist_ok=True)
    p2_avatar_path = ASSETS_DIR / "dealer_avatar.png"

    try:
        await p1.display_avatar.replace(size=256).save(p1_avatar_path)
        if not p2_avatar_path.exists():
            await p2.display_avatar.replace(size=256).save(p2_avatar_path)
    except Exception:
        pass

    im = Image.new("RGB", (W, H), "#1c1c24")
    d = ImageDraw.Draw(im)

    rounded(d, (24, 18, 1512, 978), 30, "#24232e", outline="#3b3850", width=3)

    draw_x(d, 420, 80, 40, "#a185f6")
    d.text((768, 80), "Крестики-нолики", font=font(60, True), fill="#a185f6", anchor="mm")
    draw_x(d, 1116, 80, 40, "#a185f6")

    d.text((768, 140), status, font=font(36, True), fill="#bba9eb", anchor="mm")

    d.text((222, 200), p1.display_name, font=font(38, True), fill="#c8b8f3", anchor="mm")
    avp1 = fit_avatar(p1_avatar_path, size=(300, 270))
    paste_rounded(im, avp1, (72, 230), 15)
    d = ImageDraw.Draw(im)

    rounded(d, (50, 520, 394, 750), 20, "#1c1c24", outline="#3b3850", width=2)
    d.text((222, 550), "Символ:", font=font(28, True), fill="#c8b8f3", anchor="mm")
    draw_x(d, 222, 650, 50, "#a185f6")

    d.text((1324, 200), "Бот", font=font(38, True), fill="#c8b8f3", anchor="mm")
    avp2 = fit_avatar(str(p2_avatar_path), size=(300, 270))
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

    try:
        os.remove(p1_avatar_path)
    except Exception:
        pass

    return discord.File(buffer, filename="tictactoe_final_v6.png")


def check_winner(board):
    for a, b, c in WIN_LINES:
        if board[a] != EMPTY and board[a] == board[b] == board[c]:
            return board[a], (a, b, c)
    return None, None


def is_full(board):
    return all(cell != EMPTY for cell in board)


def minimax(board, depth, is_maximizing):
    winner, _ = check_winner(board)
    if winner == BOT:
        return 10 - depth
    if winner == HUMAN:
        return depth - 10
    if is_full(board):
        return 0

    empty_cells = [i for i, cell in enumerate(board) if cell == EMPTY]

    if is_maximizing:
        best_score = -100
        for idx in empty_cells:
            board[idx] = BOT
            score = minimax(board, depth + 1, False)
            board[idx] = EMPTY
            if score > best_score:
                best_score = score
        return best_score
    else:
        best_score = 100
        for idx in empty_cells:
            board[idx] = HUMAN
            score = minimax(board, depth + 1, True)
            board[idx] = EMPTY
            if score < best_score:
                best_score = score
        return best_score


def choose_bot_move(board, random_chance=0.10):
    empty_cells = [i for i, cell in enumerate(board) if cell == EMPTY]
    if not empty_cells:
        return None

    if random.random() < random_chance:
        return random.choice(empty_cells)

    best_score = -100
    best_moves = []

    for idx in empty_cells:
        board[idx] = BOT
        score = minimax(board, depth=0, is_maximizing=False)
        board[idx] = EMPTY

        if score > best_score:
            best_score = score
            best_moves = [idx]
        elif score == best_score:
            best_moves.append(idx)

    return random.choice(best_moves)


class TicTacToeButton(discord.ui.Button):
    def __init__(self, position, game_view):
        super().__init__(style=discord.ButtonStyle.secondary, label="⬜", row=position // 3)
        self.position = position
        self.game_view = game_view

    async def callback(self, interaction: discord.Interaction):
        if interaction.user.id != self.game_view.player.id:
            await interaction.response.send_message("❌ Это не ваша игра!", ephemeral=True)
            return
        if self.game_view.finished:
            return
        if self.game_view.board[self.position] != EMPTY:
            return

        self.game_view.board[self.position] = HUMAN
        self.label = "❌"
        self.style = discord.ButtonStyle.danger
        self.disabled = True

        winner, line = check_winner(self.game_view.board)
        if winner:
            await self.game_view.end_game(interaction, "win", line)
            return
        if is_full(self.game_view.board):
            await self.game_view.end_game(interaction, "draw", None)
            return

        bot_move = choose_bot_move(self.game_view.board, random_chance=0.10)
        if bot_move is not None:
            self.game_view.board[bot_move] = BOT
            for child in self.game_view.children:
                if isinstance(child, TicTacToeButton) and child.position == bot_move:
                    child.label = "⭕"
                    child.style = discord.ButtonStyle.primary
                    child.disabled = True
                    break

        winner, line = check_winner(self.game_view.board)
        if winner:
            await self.game_view.end_game(interaction, "lose", line)
            return
        if is_full(self.game_view.board):
            await self.game_view.end_game(interaction, "draw", None)
            return

        await self.game_view.update_board(interaction)


class TicTacToeView(discord.ui.View):
    def __init__(self, bot, bet, player, guild):
        super().__init__(timeout=600.0)
        self.bot = bot
        self.bet = bet
        self.player = player
        self.guild = guild
        self.board = [EMPTY for _ in range(9)]
        self.finished = False
        self.message = None

        for i in range(9):
            self.add_item(TicTacToeButton(i, self))

    async def update_board(self, interaction):
        file = await render_ttt_image(self.player, self.bot.user, self.board, self.player.id, "Ваш ход!")
        embed = discord.Embed(color=discord.Color.blurple())
        embed.set_image(url="attachment://tictactoe_final_v6.png")

        if interaction.response.is_done():
            await interaction.edit_original_response(embed=embed, attachments=[file], view=self)
        else:
            await interaction.response.edit_message(embed=embed, attachments=[file], view=self)

    async def end_game(self, interaction, result, line):
        self.finished = True
        for child in self.children:
            child.disabled = True

        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            async with db.execute(
                "SELECT balance FROM users WHERE user_id = ?",
                (self.player.id,)
            ) as cursor:
                row = await cursor.fetchone()
                balance = row[0] if row else 0

            if result == "win":
                new_balance = balance + self.bet * 2
                text = f"Вы победили! +{self.bet:,}"
                color = discord.Color.green()
                await db.execute(
                    "UPDATE users SET balance = ? WHERE user_id = ?",
                    (new_balance, self.player.id)
                )
            elif result == "draw":
                new_balance = balance + self.bet
                text = "Ничья. Ставка возвращена."
                color = discord.Color.light_grey()
                await db.execute(
                    "UPDATE users SET balance = ? WHERE user_id = ?",
                    (new_balance, self.player.id)
                )
            else:
                new_balance = balance
                text = "Вы проиграли."
                color = discord.Color.red()

            await db.commit()

        file = await render_ttt_image(self.player, self.bot.user, self.board, None, text, line)
        embed = discord.Embed(description=text, color=color)
        embed.set_image(url="attachment://tictactoe_final_v6.png")
        embed.set_footer(text=f"Баланс: {new_balance:,}")

        if interaction.response.is_done():
            await interaction.edit_original_response(embed=embed, attachments=[file], view=self)
        else:
            await interaction.response.edit_message(embed=embed, attachments=[file], view=self)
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
                    "UPDATE users SET balance = balance + ? WHERE user_id = ?",
                    (self.bet, self.player.id)
                )
                await db.commit()
        except Exception:
            log.exception("Не удалось вернуть ставку после тайм-аута крестиков-ноликов")
            return

        if self.message:
            try:
                await self.message.edit(
                    content="⌛ Игра отменена из-за бездействия. Ставка возвращена.",
                    view=self
                )
            except discord.HTTPException:
                log.exception("Не удалось обновить сообщение после тайм-аута крестиков-ноликов")


class Games(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="tictactoe", description="Сыграть в крестики-нолики против бота")
    @app_commands.describe(bet="Сколько монет поставить?")
    async def tictactoe(self, interaction: discord.Interaction, bet: int):
        if _has_beggar_role(interaction.user):
            await interaction.response.send_message(
                "❌ Роли **Нищий** запрещено играть в казино и ставки — сначала расплатитесь с долгами через `/work`!",
                ephemeral=True
            )
            return

        if bet <= 0:
            await interaction.response.send_message("❌ Ставка должна быть больше нуля!", ephemeral=True)
            return

        await interaction.response.defer()

        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            async with db.execute("SELECT currency_symbol, ttt_min_bet, ttt_max_bet, ttt_daily_limit FROM settings WHERE id = 1") as cursor:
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

            async with db.execute("SELECT ttt_wins_today, last_ttt_date, balance FROM users WHERE user_id = ?", (interaction.user.id,)) as cursor:
                user_row = await cursor.fetchone()

                if not user_row:
                    await db.execute("INSERT INTO users (user_id, balance) VALUES (?, 0)", (interaction.user.id,))
                    await db.commit()
                    ttt_attempts, last_date, balance = 0, "", 0
                else:
                    ttt_attempts, last_date, balance = user_row

            today = datetime.now().strftime("%Y-%m-%d")
            if last_date != today:
                ttt_attempts = 0
                await db.execute("UPDATE users SET ttt_wins_today = 0, last_ttt_date = ? WHERE user_id = ?", (today, interaction.user.id))
                await db.commit()

            if actual_limit <= 0 or ttt_attempts >= actual_limit:
                await interaction.followup.send(f"❌ Вы достигли дневного лимита попыток в Крестиках-Ноликах ({actual_limit}). Возвращайтесь завтра!", ephemeral=True)
                return

            if balance < bet:
                await interaction.followup.send(f"❌ Недостаточно средств! Ваш баланс: {balance:,} {symbol}", ephemeral=True)
                return

            new_ttt_attempts = ttt_attempts + 1
            await db.execute(
                "UPDATE users SET balance = balance - ?, ttt_wins_today = ?, last_ttt_date = ? WHERE user_id = ?",
                (bet, new_ttt_attempts, today, interaction.user.id)
            )

            now = datetime.now()
            today = now.strftime("%Y-%m-%d")
            current_week = now.strftime("%Y-W%W")
            current_month = now.strftime("%Y-%m")

            async with db.execute("SELECT id, progress, target, is_completed, period, last_reset FROM user_quests WHERE user_id = ? AND quest_type = 'casino' AND is_completed = 0", (interaction.user.id,)) as q_cursor:
                quests = await q_cursor.fetchall()

            for q in quests:
                q_id, progress, target, is_completed, period, last_reset = q
                is_valid = False
                if period == "daily" and last_reset == today:
                    is_valid = True
                elif period == "weekly" and last_reset == current_week:
                    is_valid = True
                elif period == "monthly" and last_reset == current_month:
                    is_valid = True

                if is_valid:
                    new_progress = progress + 1
                    if new_progress >= target:
                        await db.execute("UPDATE user_quests SET progress = ?, is_completed = 1 WHERE id = ?", (target, q_id))
                    else:
                        await db.execute("UPDATE user_quests SET progress = ? WHERE id = ?", (new_progress, q_id))

            await db.commit()

        view = TicTacToeView(self.bot, bet, interaction.user, interaction.guild)

        file = await render_ttt_image(interaction.user, self.bot.user, view.board, interaction.user.id, "Ваш ход!")
        embed = discord.Embed(color=discord.Color.blurple())
        embed.set_image(url="attachment://tictactoe_final_v6.png")

        await interaction.followup.send(embed=embed, file=file, view=view)
        view.message = await interaction.original_response()


async def setup(bot):
    await bot.add_cog(Games(bot))
