import discord
from discord.ext import commands
from discord import app_commands
import aiosqlite
import random
import asyncio
import io
import math
import numpy as np
import imageio.v3 as iio
from datetime import datetime
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont
from core.config import DB_PATH

LUDIK_ROLE_ID = 123456789012345678

W, H = 512, 512
BASE = Path(__file__).resolve().parent.parent
COIN_DIR = BASE / "assets"
FONT_CACHE = {}
COIN_IMAGE_CACHE = {}


def _has_beggar_role(member: discord.abc.User | None) -> bool:
    if isinstance(member, discord.Member):
        return any("Нищий" in r.name for r in member.roles)
    return False


def get_font(size: int, bold: bool = False):
    key = (size, bold)
    if key in FONT_CACHE:
        return FONT_CACHE[key]

    candidates = [
        COIN_DIR / ("font_bold.ttf" if bold else "font.ttf"),
        COIN_DIR / ("DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"),
        COIN_DIR / ("arialbd.ttf" if bold else "arial.ttf"),
        COIN_DIR / ("Arial_Bold.ttf" if bold else "Arial.ttf"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
        Path("/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf"),
        Path("C:/Windows/Fonts/arialbd.ttf" if bold else "C:/Windows/Fonts/arial.ttf"),
    ]

    for p in candidates:
        try:
            if p.exists() and p.is_file():
                loaded = ImageFont.truetype(str(p), size=size)
                FONT_CACHE[key] = loaded
                return loaded
        except OSError as e:
            print(f"[coinflip] {p}: {e}")
            continue

    print(f"[coinflip] {COIN_DIR}")
    fallback = ImageFont.load_default()
    FONT_CACHE[key] = fallback
    return fallback


def safe_text(text: str) -> str:
    return "".join(ch for ch in str(text) if ch.isprintable())


def draw_coin_frame(coin_filename, player_name, choice, bet, result_text=None, is_win=False, is_edge=False, scale_x=1.0):
    coin_path = COIN_DIR / coin_filename
    try:
        cached_coin = COIN_IMAGE_CACHE.get(coin_filename)
        if cached_coin is None:
            with Image.open(coin_path) as source:
                cached_coin = source.convert("RGBA")
            COIN_IMAGE_CACHE[coin_filename] = cached_coin.copy()
        coin = cached_coin.copy()
    except Exception as e:
        print(f"{coin_path}: {e}")
        coin = Image.new("RGBA", (W, H), (0, 0, 0, 0))

    if scale_x < 1.0:
        new_w = max(1, int(coin.width * scale_x))
        coin = coin.resize((new_w, coin.height), Image.Resampling.BILINEAR)

    im = Image.new("RGB", (W, H), "#1c1c24")
    d = ImageDraw.Draw(im)

    d.rounded_rectangle((20, 20, W - 20, H - 20), radius=20, fill="#24232e", outline="#3b3850", width=3)

    paste_x = (W - coin.width) // 2
    if coin.size[0] > 0:
        im.paste(coin, (paste_x, 0), coin)

    clean_name = safe_text(player_name)
    d.text((W // 2, 40), clean_name, font=get_font(24, bold=True), fill="#c8b8f3", anchor="mm")
    d.text((W // 2, 475), f"Ставка: {bet:,} | Выбор: {choice}", font=get_font(18, bold=False), fill="#a69abb", anchor="mm")

    if result_text:
        if is_edge:
            color = "#fbbf24"
        else:
            color = "#4ade80" if is_win else "#f87171"

        d.rounded_rectangle((W // 2 - 160, 415, W // 2 + 160, 455), radius=15, fill="#171724", outline=color, width=2)
        d.text((W // 2, 435), safe_text(result_text), font=get_font(20, bold=True), fill=color, anchor="mm")

    return im


def build_coinflip_gif(player_name: str, choice_name: str, bet: int) -> bytes:
    """Собирает GIF вне основного event loop бота."""
    frames = []
    num_frames = 100
    fps = 10

    for i in range(num_frames):
        temp_img_name = "coin_eagle.png" if i % 2 == 0 else "coin_tails.png"
        scale = max(0.2, abs(math.sin(i * math.pi / 2)))
        img_spin = draw_coin_frame(
            temp_img_name, player_name, choice_name, bet, scale_x=scale
        )
        frames.append(np.array(img_spin))

    gif_buffer = io.BytesIO()
    iio.imwrite(gif_buffer, frames, extension=".gif", fps=fps, loop=0)
    return gif_buffer.getvalue()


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


class Coinflip(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        print(f"[coinflip] COIN_DIR = {COIN_DIR} (exists={COIN_DIR.exists()})")

    @app_commands.command(name="coinflip", description="Подбросить монетку и испытать удачу")
    @app_commands.describe(bet="Сколько монет поставить?")
    @app_commands.choices(choice=[
        app_commands.Choice(name="Орёл", value="heads"),
        app_commands.Choice(name="Решка", value="tails"),
        app_commands.Choice(name="Ребро (x10)", value="edge")
    ])
    async def coinflip(self, interaction: discord.Interaction, bet: int, choice: app_commands.Choice[str]):
        if _has_beggar_role(interaction.user):
            await interaction.response.send_message(
                "❌ Роли **Нищий** запрещено играть в казино — сначала расплатитесь с долгами через `/work`!",
                ephemeral=True
            )
            return

        choice_value = choice.value
        choice_name = choice.name

        if bet <= 0:
            await interaction.response.send_message("❌ Ставка должна быть больше нуля!", ephemeral=True)
            return

        async with aiosqlite.connect(DB_PATH) as db:
            today_str = datetime.now().strftime("%Y-%m-%d")

            async with db.execute("SELECT currency_symbol, coinflip_min_bet, coinflip_max_bet, coinflip_daily_limit FROM settings WHERE id = 1") as cursor:
                row = await cursor.fetchone()
                symbol, min_bet, max_bet, daily_limit = row

            has_ludik_role = any(r.id == LUDIK_ROLE_ID for r in interaction.user.roles)
            actual_limit = daily_limit * 2 if has_ludik_role else daily_limit
            actual_max_bet = max_bet * 2 if has_ludik_role else max_bet

            if bet < min_bet:
                await interaction.response.send_message(f"❌ Минимальная ставка — **{min_bet:,}** {symbol}.", ephemeral=True)
                return
            if bet > actual_max_bet:
                await interaction.response.send_message(f"❌ Максимальная ставка — **{actual_max_bet:,}** {symbol}.", ephemeral=True)
                return

            async with db.execute("SELECT last_coinflip_date, coinflip_plays_today, balance FROM users WHERE user_id = ?", (interaction.user.id,)) as cursor:
                user_row = await cursor.fetchone()
                if not user_row:
                    await db.execute("INSERT INTO users (user_id, balance) VALUES (?, 0)", (interaction.user.id,))
                    await db.commit()
                    last_date, plays_today, balance = "", 0, 0
                else:
                    last_date, plays_today, balance = user_row

            if last_date != today_str:
                await db.execute("UPDATE users SET last_coinflip_date = ?, coinflip_plays_today = 0 WHERE user_id = ?", (today_str, interaction.user.id))
                await db.commit()
                plays_today = 0

            if plays_today >= actual_limit:
                await interaction.response.send_message(f"❌ Вы достигли дневного лимита в **{actual_limit}** игр в Монетку!", ephemeral=True)
                return

            if balance < bet:
                await interaction.response.send_message(f"❌ Недостаточно средств! Баланс: {balance:,} {symbol}", ephemeral=True)
                return

            await db.execute("UPDATE users SET balance = balance - ?, coinflip_plays_today = coinflip_plays_today + 1 WHERE user_id = ?", (bet, interaction.user.id))
            await advance_casino_quest(db, interaction.user.id)
            await db.commit()

        roll = random.uniform(0, 100)

        if roll <= 1.0:
            final_img_name = "coin_edge.png"
            result_text = "РЕБРО!"
            is_edge = True

            if choice_value == "edge":
                status_text = f"ДЖЕКПОТ! x10 (+{bet * 9:,})"
                is_win = True
                payout = bet * 10
            else:
                status_text = f"Не повезло... -{bet:,}"
                is_win = False
                payout = 0
        else:
            is_edge = False
            result = random.choice(["heads", "tails"])
            final_img_name = "coin_eagle.png" if result == "heads" else "coin_tails.png"
            result_text = "Орёл!" if result == "heads" else "Решка!"

            if choice_value == result:
                is_win = True
                payout = bet * 2
                status_text = f"Победа! +{bet:,}"
            else:
                is_win = False
                payout = 0
                status_text = f"Проигрыш... -{bet:,}"

        await interaction.response.defer()

        gif_bytes = await asyncio.to_thread(
            build_coinflip_gif,
            interaction.user.display_name,
            choice_name,
            bet
        )
        gif_buffer = io.BytesIO(gif_bytes)

        if payout > 0:
            async with aiosqlite.connect(DB_PATH) as db:
                await db.execute("UPDATE users SET balance = balance + ? WHERE user_id = ?", (payout, interaction.user.id))
                await db.commit()

        file = discord.File(gif_buffer, filename="coinflip.gif")
        embed = discord.Embed(color=discord.Color.blue())
        embed.set_image(url="attachment://coinflip.gif")

        await interaction.followup.send(embed=embed, file=file)
        msg = await interaction.original_response()

        await asyncio.sleep(5.0)

        img_final = draw_coin_frame(final_img_name, interaction.user.display_name, choice_name, bet, f"{result_text} {status_text}", is_win, is_edge)

        final_buffer = io.BytesIO()
        img_final.save(final_buffer, format="PNG")
        final_buffer.seek(0)

        final_file = discord.File(final_buffer, filename="coinflip_result.png")
        final_embed = discord.Embed(color=discord.Color.gold() if is_edge else (discord.Color.green() if is_win else discord.Color.red()))
        final_embed.set_image(url="attachment://coinflip_result.png")

        await msg.edit(embed=final_embed, attachments=[final_file])


async def setup(bot):
    await bot.add_cog(Coinflip(bot))
