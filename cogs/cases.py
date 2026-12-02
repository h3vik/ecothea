import discord
from discord.ext import commands
from discord import app_commands
import aiosqlite
import random
import asyncio
import time
from datetime import datetime
from core.config import DB_PATH

REWARD_EMOJIS = {
    "money": "💰", "role": "🎭", "multiplier": "✨", "reset_kd": "⏳", "empty": "💨", "jackpot": "👑", "item": "🎒"
}

SHOP_COLOR = discord.Color.red()
SHOP_BANNER_URL = "https://cdn.discordapp.com/attachments/1565998014907027567/1566000289545453668/67.png"


async def _ensure_case_owner(interaction: discord.Interaction, owner_id: int | None) -> bool:
    if owner_id is not None and interaction.user.id != owner_id:
        await interaction.response.send_message(
            "❌ Это меню кейсов открыл другой игрок! Вызовите `/cases`, чтобы открыть своё.",
            ephemeral=True
        )
        return False
    return True


async def _safe_edit_message(msg: discord.Message | None, *, content: str | None = None, embed: discord.Embed | None = None) -> bool:
    """Безопасно редактирует сообщение анимации, не роняя сценарий при лагах Discord/хоста."""
    if msg is None:
        return False
    try:
        kwargs = {}
        if content is not None or embed is not None:
            kwargs["content"] = content
        if embed is not None:
            kwargs["embed"] = embed
        await msg.edit(**kwargs)
        return True
    except (discord.HTTPException, asyncio.TimeoutError):
        return False


async def _send_final_result(interaction: discord.Interaction, msg: discord.Message | None, embed: discord.Embed) -> None:
    """Показывает финальный эмбед: редактирует исходное сообщение, а при сбое шлёт новое через followup."""
    if msg is not None:
        try:
            await msg.edit(content=None, embed=embed)
            return
        except (discord.HTTPException, asyncio.TimeoutError):
            pass

    try:
        await interaction.followup.send(embed=embed)
    except (discord.HTTPException, asyncio.TimeoutError):
        pass


async def _roll_single_case(db, guild: discord.Guild | None, member: discord.Member, case_id: int, symbol: str, jp_settings: tuple, case_items: list):
    """Прокручивает один кейс, применяет награду в БД и возвращает (summary_line, is_jackpot, item_type)."""
    jp_chance, jp_min, jp_role_id = jp_settings

    is_jackpot = random.randint(1, 100) <= (jp_chance or 0)

    if is_jackpot:
        async with db.execute("SELECT amount FROM jackpot WHERE id = 1") as cursor:
            row = await cursor.fetchone()
            jp_amount = row[0] if row else 0

        if jp_amount < (jp_min or 0):
            jp_amount = jp_min or 0

        await db.execute("UPDATE jackpot SET amount = 0 WHERE id = 1")
        await db.execute(
            "UPDATE users SET balance = balance + ?, jackpots_won = jackpots_won + 1 WHERE user_id = ?",
            (jp_amount, member.id)
        )
        line = f"👑 **ДЖЕКПОТ:** **{jp_amount:,}** {symbol}"
        if jp_role_id and guild and isinstance(member, discord.Member):
            role = guild.get_role(jp_role_id)
            if role:
                try:
                    await member.add_roles(role)
                    line += f" + роль {role.mention}"
                except discord.Forbidden:
                    line += " *(роль не выдана: нет прав)*"
        return line, True, "jackpot"

    shuffled_items = list(case_items)
    random.shuffle(shuffled_items)
    chosen_item = None
    for item in shuffled_items:
        weight = item[5] if item[5] is not None else 0
        if random.randint(1, 100) <= weight:
            chosen_item = item
            break

    if not chosen_item:
        return "💨 *Пусто*", False, None

    item_type = chosen_item[0]

    if item_type == "money":
        amount = random.randint(chosen_item[1], chosen_item[2])
        await db.execute("UPDATE users SET balance = balance + ? WHERE user_id = ?", (amount, member.id))
        return f"💰 **{amount:,}** {symbol}", False, item_type

    if item_type == "role" and chosen_item[3]:
        role = guild.get_role(chosen_item[3]) if guild else None
        if role and isinstance(member, discord.Member):
            try:
                await member.add_roles(role)
                return f"🎭 Роль {role.mention}", False, item_type
            except discord.Forbidden:
                return "❌ Роль не выдана (нет прав)", False, item_type
        return "❌ Роль удалена с сервера", False, item_type

    if item_type == "multiplier":
        amount = random.randint(chosen_item[1], chosen_item[2])
        boost_until = time.time() + 3600
        await db.execute(
            "UPDATE users SET donate_boost_until = MAX(donate_boost_until, ?) WHERE user_id = ?",
            (boost_until, member.id)
        )
        return f"✨ Множитель **x{amount/100}** (1ч)", False, item_type

    if item_type == "reset_kd":
        await db.execute("UPDATE users SET last_work = 0, last_daily = 0 WHERE user_id = ?", (member.id,))
        return "⏳ Сброс кулдаунов (`/work`, `/daily`)", False, item_type

    if item_type == "item" and chosen_item[4]:
        item_id = chosen_item[4]
        await db.execute("INSERT INTO inventory (user_id, item_id) VALUES (?, ?)", (member.id, item_id))
        async with db.execute("SELECT name FROM shop_items WHERE id = ?", (item_id,)) as cursor:
            item_row = await cursor.fetchone()
            item_name = item_row[0] if item_row else f"ID {item_id}"
        return f"🎒 Предмет **{item_name}**", False, item_type

    return "💨 *Пусто*", False, None


async def _update_case_quest(db, user_id: int, count: int) -> bool:
    is_quest_done = False
    today = datetime.now().strftime("%Y-%m-%d")
    async with db.execute(
        "SELECT id, progress, target, is_completed FROM user_quests WHERE user_id = ? AND quest_type = 'case' AND last_reset = ?",
        (user_id, today)
    ) as q_cursor:
        quest = await q_cursor.fetchone()

    if quest and not quest[3]:
        new_progress = min(quest[2], quest[1] + count)
        if new_progress >= quest[2]:
            await db.execute("UPDATE user_quests SET progress = ?, is_completed = 1 WHERE id = ?", (quest[2], quest[0]))
            async with db.execute("SELECT notify_quests FROM users WHERE user_id = ?", (user_id,)) as u_cursor:
                u_row = await u_cursor.fetchone()
                if u_row and u_row[0] == 1:
                    is_quest_done = True
        else:
            await db.execute("UPDATE user_quests SET progress = ? WHERE id = ?", (new_progress, quest[0]))

    return is_quest_done


# --- КНОПКА ОТКРЫТИЯ КЕЙСА ---
class CaseOpenButton(discord.ui.Button):
    def __init__(self, case_id, case_name, price, symbol, req_key_id=None, key_name=None, owner_id=None):
        if req_key_id:
            super().__init__(style=discord.ButtonStyle.primary, label="Открыть ключом", emoji="🔑", custom_id=f"case_open_{case_id}_{owner_id or 'any'}")
        else:
            super().__init__(style=discord.ButtonStyle.success, label=f"{price:,}", emoji="🔓", custom_id=f"case_open_{case_id}_{owner_id or 'any'}")

        self.case_id, self.case_name, self.price, self.symbol = case_id, case_name, price, symbol
        self.req_key_id, self.key_name = req_key_id, key_name
        self.owner_id = owner_id

    async def callback(self, interaction: discord.Interaction):
        owner_id = getattr(self.view, "owner_id", self.owner_id)
        if not await _ensure_case_owner(interaction, owner_id):
            return

        await interaction.response.defer()
        is_quest_done = False

        async with aiosqlite.connect(DB_PATH, timeout=15.0) as db:
            await db.execute("BEGIN IMMEDIATE")
            try:
                if self.req_key_id:
                    async with db.execute(
                        "SELECT id FROM inventory WHERE user_id = ? AND item_id = ? ORDER BY id ASC LIMIT 1",
                        (interaction.user.id, self.case_id)
                    ) as cursor:
                        has_case = await cursor.fetchone()
                    if not has_case:
                        await db.rollback()
                        await interaction.followup.send("❌ У вас нет этого кейса в инвентаре!", ephemeral=True)
                        return

                    async with db.execute(
                        "SELECT id FROM inventory WHERE user_id = ? AND item_id = ? ORDER BY id ASC LIMIT 1",
                        (interaction.user.id, self.req_key_id)
                    ) as cursor:
                        has_key = await cursor.fetchone()
                    if not has_key:
                        await db.rollback()
                        await interaction.followup.send(f"❌ У вас нет ключа **{self.key_name}**!", ephemeral=True)
                        return

                    await db.execute("DELETE FROM inventory WHERE id = ?", (has_case[0],))
                    await db.execute("DELETE FROM inventory WHERE id = ?", (has_key[0],))
                else:
                    if self.price > 0:
                        async with db.execute("SELECT balance FROM users WHERE user_id = ?", (interaction.user.id,)) as cursor:
                            row = await cursor.fetchone()
                            balance = row[0] if row else 0
                        if balance < self.price:
                            await db.rollback()
                            await interaction.followup.send(
                                f"❌ Недостаточно средств! Кейс стоит **{self.price:,}** {self.symbol}.",
                                ephemeral=True
                            )
                            return
                        cursor = await db.execute(
                            "UPDATE users SET balance = balance - ? WHERE user_id = ? AND balance >= ?",
                            (self.price, interaction.user.id, self.price)
                        )
                        if cursor.rowcount == 0:
                            await db.rollback()
                            await interaction.followup.send(
                                f"❌ Недостаточно средств! Кейс стоит **{self.price:,}** {self.symbol}.",
                                ephemeral=True
                            )
                            return

                        jackpot_add = int(self.price * 0.10)
                        await db.execute("UPDATE jackpot SET amount = amount + ? WHERE id = 1", (jackpot_add,))

                await db.execute("UPDATE users SET cases_opened = cases_opened + 1 WHERE user_id = ?", (interaction.user.id,))
                is_quest_done = await _update_case_quest(db, interaction.user.id, 1)

                async with db.execute("SELECT jackpot_chance, jackpot_min, jackpot_role_id FROM settings WHERE id = 1") as cursor:
                    jp_settings = await cursor.fetchone() or (0, 0, None)

                async with db.execute(
                    "SELECT item_type, amount_min, amount_max, role_id, item_id, weight FROM case_items WHERE case_id = ?",
                    (self.case_id,)
                ) as cursor:
                    case_items = await cursor.fetchall()

                await db.commit()
            except Exception:
                await db.rollback()
                raise

        msg = None
        try:
            msg = await interaction.followup.send(
                f"🎰 **{interaction.user.mention} вскрывает кейс {self.case_name}...**\n*Барабаны крутятся...*",
                wait=True
            )
        except (discord.HTTPException, asyncio.TimeoutError):
            pass

        animation_frames = ["🍒", "💎", "🍋", "🔔", "⭐", "🎁", "💰", "🎭", "✨", "🎰", "🎒"]
        for _ in range(4):
            random.shuffle(animation_frames)
            frame_text = " | ".join(animation_frames[:3])
            await asyncio.sleep(0.4)
            await _safe_edit_message(
                msg,
                content=f"🎰 **{interaction.user.mention} вскрывает кейс {self.case_name}...**\n**[ {frame_text} ]**"
            )

        try:
            async with aiosqlite.connect(DB_PATH, timeout=15.0) as db:
                await db.execute("BEGIN IMMEDIATE")
                try:
                    line_text, is_jackpot, rolled_type = await _roll_single_case(
                        db, interaction.guild, interaction.user, self.case_id, self.symbol, jp_settings, case_items
                    )
                    await db.commit()
                except Exception:
                    await db.rollback()
                    raise

            final_emoji_list = ["👑", "💎", "🏆"] if is_jackpot else [REWARD_EMOJIS.get(rolled_type, "💨")] * 3
            await asyncio.sleep(0.4)
            await _safe_edit_message(
                msg,
                content=f"🎰 **{interaction.user.mention} вскрывает кейс {self.case_name}...**\n**[ {' | '.join(final_emoji_list)} ]**"
            )
            await asyncio.sleep(0.8)

            result_embed = discord.Embed(
                title="🎉🎉🎉 ДЖЕКПОТ! 🎉🎉🎉" if is_jackpot else f"📦 {interaction.user.display_name} открыл {self.case_name}!",
                description=line_text,
                color=discord.Color.gold() if is_jackpot else (discord.Color.dark_grey() if rolled_type is None else discord.Color.gold())
            )
        except Exception as e:
            print(f"[cases] Ошибка при выдаче награды (x1): {e}")
            result_embed = discord.Embed(
                title=f"⚠️ Ошибка при открытии {self.case_name}",
                description="Произошёл сбой при обработке награды. Обратитесь к администрации.",
                color=discord.Color.red()
            )

        await _send_final_result(interaction, msg, result_embed)

        if is_quest_done:
            quest_embed = discord.Embed(
                title="🎉 Квест выполнен!",
                description="Вы выполнили квест **«Коллекционер»**!\nЗайдите в `/quests`, чтобы забрать награду.",
                color=discord.Color.gold()
            )
            try:
                await interaction.followup.send(embed=quest_embed, ephemeral=True)
            except (discord.HTTPException, asyncio.TimeoutError):
                pass


# --- КНОПКА ТРОЙНОГО ОТКРЫТИЯ (x3) ---
class CaseTripleOpenButton(discord.ui.Button):
    def __init__(self, case_id, case_name, price, symbol, req_key_id=None, key_name=None, owner_id=None):
        super().__init__(
            style=discord.ButtonStyle.secondary,
            label="Открыть x3",
            emoji="⚡",
            custom_id=f"case_open_x3_{case_id}_{owner_id or 'any'}"
        )
        self.case_id = case_id
        self.case_name = case_name
        self.price = price
        self.symbol = symbol
        self.req_key_id = req_key_id
        self.key_name = key_name
        self.owner_id = owner_id

    async def callback(self, interaction: discord.Interaction):
        owner_id = getattr(self.view, "owner_id", self.owner_id)
        if not await _ensure_case_owner(interaction, owner_id):
            return

        await interaction.response.defer()
        is_quest_done = False
        count = 3
        total_price = (self.price or 0) * count

        async with aiosqlite.connect(DB_PATH, timeout=15.0) as db:
            await db.execute("BEGIN IMMEDIATE")
            try:
                if self.req_key_id:
                    async with db.execute(
                        "SELECT id FROM inventory WHERE user_id = ? AND item_id = ? ORDER BY id ASC LIMIT ?",
                        (interaction.user.id, self.case_id, count)
                    ) as cursor:
                        cases_rows = await cursor.fetchall()
                    if len(cases_rows) < count:
                        await db.rollback()
                        await interaction.followup.send(
                            f"❌ Для открытия **x3** нужно **{count}** таких кейса в инвентаре (у вас: **{len(cases_rows)}**).",
                            ephemeral=True
                        )
                        return

                    async with db.execute(
                        "SELECT id FROM inventory WHERE user_id = ? AND item_id = ? ORDER BY id ASC LIMIT ?",
                        (interaction.user.id, self.req_key_id, count)
                    ) as cursor:
                        keys_rows = await cursor.fetchall()
                    if len(keys_rows) < count:
                        await db.rollback()
                        await interaction.followup.send(
                            f"❌ Для открытия **x3** нужно **{count}** ключа **{self.key_name}** (у вас: **{len(keys_rows)}**).",
                            ephemeral=True
                        )
                        return

                    for (inv_id,) in cases_rows:
                        await db.execute("DELETE FROM inventory WHERE id = ?", (inv_id,))
                    for (key_inv_id,) in keys_rows:
                        await db.execute("DELETE FROM inventory WHERE id = ?", (key_inv_id,))
                else:
                    if total_price > 0:
                        async with db.execute("SELECT balance FROM users WHERE user_id = ?", (interaction.user.id,)) as cursor:
                            row = await cursor.fetchone()
                            balance = row[0] if row else 0
                        if balance < total_price:
                            await db.rollback()
                            await interaction.followup.send(
                                f"❌ Недостаточно средств! Три кейса стоят **{total_price:,}** {self.symbol}.",
                                ephemeral=True
                            )
                            return

                        cursor = await db.execute(
                            "UPDATE users SET balance = balance - ? WHERE user_id = ? AND balance >= ?",
                            (total_price, interaction.user.id, total_price)
                        )
                        if cursor.rowcount == 0:
                            await db.rollback()
                            await interaction.followup.send(
                                f"❌ Недостаточно средств! Три кейса стоят **{total_price:,}** {self.symbol}.",
                                ephemeral=True
                            )
                            return

                        jackpot_add = int(total_price * 0.10)
                        await db.execute("UPDATE jackpot SET amount = amount + ? WHERE id = 1", (jackpot_add,))

                await db.execute("UPDATE users SET cases_opened = cases_opened + ? WHERE user_id = ?", (count, interaction.user.id))
                is_quest_done = await _update_case_quest(db, interaction.user.id, count)

                async with db.execute("SELECT jackpot_chance, jackpot_min, jackpot_role_id FROM settings WHERE id = 1") as cursor:
                    jp_settings = await cursor.fetchone() or (0, 0, None)

                async with db.execute(
                    "SELECT item_type, amount_min, amount_max, role_id, item_id, weight FROM case_items WHERE case_id = ?",
                    (self.case_id,)
                ) as cursor:
                    case_items = await cursor.fetchall()

                await db.commit()
            except Exception:
                await db.rollback()
                raise

        msg = None
        try:
            msg = await interaction.followup.send(
                f"⚡ **{interaction.user.mention} запускает тройное открытие (x3) кейса {self.case_name}** *(списано: **{total_price:,}** {self.symbol})*...\n*Крутим 3 барабана...*",
                wait=True
            )
        except (discord.HTTPException, asyncio.TimeoutError):
            pass

        animation_frames = ["🍒", "💎", "🍋", "🔔", "⭐", "🎁", "💰", "🎭", "✨", "🎰", "🎒"]
        for _ in range(3):
            random.shuffle(animation_frames)
            frame_text = " | ".join(animation_frames[:3])
            await asyncio.sleep(0.4)
            await _safe_edit_message(
                msg,
                content=f"⚡ **{interaction.user.mention} вскрывает 3x {self.case_name}...**\n**[ {frame_text} ]**"
            )

        try:
            lines = []
            any_jackpot = False

            async with aiosqlite.connect(DB_PATH, timeout=15.0) as db:
                await db.execute("BEGIN IMMEDIATE")
                try:
                    for idx in range(1, count + 1):
                        line_text, rolled_jp, _ = await _roll_single_case(
                            db, interaction.guild, interaction.user, self.case_id, self.symbol, jp_settings, case_items
                        )
                        lines.append(f"**#{idx}:** {line_text}")
                        if rolled_jp:
                            any_jackpot = True
                    await db.commit()
                except Exception:
                    await db.rollback()
                    raise

            await asyncio.sleep(0.4)
            result_embed = discord.Embed(
                title="🎉🎉🎉 ТРОЙНОЙ ДЖЕКПОТ! 🎉🎉🎉" if any_jackpot else f"⚡ {interaction.user.display_name} открыл 3x {self.case_name}!",
                description="\n".join(lines),
                color=discord.Color.gold()
            )
        except Exception as e:
            print(f"[cases] Ошибка при выдаче награды (x3): {e}")
            result_embed = discord.Embed(
                title=f"⚠️ Ошибка при тройном открытии {self.case_name}",
                description="Произошёл сбой при обработке награды. Обратитесь к администрации.",
                color=discord.Color.red()
            )

        await _send_final_result(interaction, msg, result_embed)

        if is_quest_done:
            quest_embed = discord.Embed(
                title="🎉 Квест выполнен!",
                description="Вы выполнили квест **«Коллекционер»**!\nЗайдите в `/quests`, чтобы забрать награду.",
                color=discord.Color.gold()
            )
            try:
                await interaction.followup.send(embed=quest_embed, ephemeral=True)
            except (discord.HTTPException, asyncio.TimeoutError):
                pass


# --- КНОПКА "ЧТО В КЕЙСЕ?" ---
class CaseInfoButton(discord.ui.Button):
    def __init__(self, case_id, case_name, symbol, owner_id=None):
        super().__init__(style=discord.ButtonStyle.secondary, label="Что в кейсе?", emoji="❓", custom_id=f"case_info_{case_id}_{owner_id or 'any'}")
        self.case_id, self.case_name, self.symbol = case_id, case_name, symbol
        self.owner_id = owner_id

    async def callback(self, interaction: discord.Interaction):
        owner_id = getattr(self.view, "owner_id", self.owner_id)
        if not await _ensure_case_owner(interaction, owner_id):
            return

        async with aiosqlite.connect(DB_PATH, timeout=15.0) as db:
            async with db.execute("""
                SELECT ci.item_type, ci.amount_min, ci.amount_max, ci.role_id, ci.weight, si.name
                FROM case_items ci LEFT JOIN shop_items si ON ci.item_id = si.id WHERE ci.case_id = ?
            """, (self.case_id,)) as cursor:
                items = await cursor.fetchall()

            async with db.execute("SELECT jackpot_chance, jackpot_min, jackpot_role_id FROM settings WHERE id = 1") as cursor:
                jp_chance, jp_min, jp_role_id = await cursor.fetchone()

            async with db.execute("SELECT amount FROM jackpot WHERE id = 1") as cursor:
                jp_amount = (await cursor.fetchone())[0]

        if not items and jp_chance == 0:
            await interaction.response.send_message("❌ В этом кейсе пока нет наград.", ephemeral=True)
            return

        embed = discord.Embed(title=f"📋 Содержимое кейса: {self.case_name}", description="Вот что может выпасть из этого кейса:\n", color=discord.Color.blurple())

        total_weight = 0
        for item in items:
            item_type, amount_min, amount_max, role_id, weight, item_name = item
            display_weight = weight if weight is not None else 0
            total_weight += display_weight

            if item_type == "money":
                text = f"💰 **Монеты:** от **{amount_min:,}** до **{amount_max:,}** {self.symbol}"
            elif item_type == "role" and role_id:
                role = interaction.guild.get_role(role_id) if interaction.guild else None
                role_name = role.mention if role else "Удаленная роль"
                text = f"🎭 **Роль:** {role_name}"
            elif item_type == "multiplier":
                text = f"✨ **Множитель:** от **x{amount_min/100}** до **x{amount_max/100}** на 1 час"
            elif item_type == "reset_kd":
                text = f"⏳ **Сброс кулдаунов** (на /work и /daily)"
            elif item_type == "item":
                text = f"🎒 **Предмет из магазина:** **{item_name or 'Удален'}**"
            else:
                continue

            embed.add_field(name=f"Шанс: {display_weight}%", value=text, inline=False)

        if jp_chance > 0:
            jp_text = f"🎰 **ДЖЕКПОТ:** Весь банк (сейчас **{jp_amount:,}** {self.symbol}), но не менее **{jp_min:,}** {self.symbol}."
            if jp_role_id and interaction.guild:
                role = interaction.guild.get_role(jp_role_id)
                if role:
                    jp_text += f"\n➕ Эксклюзивная роль {role.mention}!"

            embed.add_field(name=f"👑 Шанс: {jp_chance}% (не входит в обычный пул)", value=jp_text, inline=False)

        embed.set_footer(text=f"Сумма обычных шансов: {total_weight}%. Остаток ({100 - total_weight}%) = шанс пустого кейса.")
        await interaction.response.send_message(embed=embed, ephemeral=True)


# --- МЕНЮ КЕЙСОВ С КАТЕГОРИЯМИ И ПАГИНАЦИЕЙ ---
class CategorySelect(discord.ui.Select):
    def __init__(self, current_category, owner_id=None):
        options = [
            discord.SelectOption(label="Базовые", value="base", emoji="📦", default=(current_category == "base")),
            discord.SelectOption(label="Особые", value="special", emoji="✨", default=(current_category == "special"))
        ]
        super().__init__(placeholder="Выберите категорию кейсов...", min_values=1, max_values=1, options=options)
        self.owner_id = owner_id

    async def callback(self, interaction: discord.Interaction):
        owner_id = getattr(self.view, "owner_id", self.owner_id)
        if not await _ensure_case_owner(interaction, owner_id):
            return

        new_category = self.values[0]
        async with aiosqlite.connect(DB_PATH, timeout=15.0) as db:
            async with db.execute("PRAGMA table_info(cases)") as cursor:
                cols = [c[1] for c in await cursor.fetchall()]
                if "description" not in cols:
                    await db.execute("ALTER TABLE cases ADD COLUMN description TEXT")
                    await db.commit()

            async with db.execute("SELECT currency_symbol FROM settings WHERE id = 1") as cursor:
                row = await cursor.fetchone()
                symbol = row[0] if row else "🪙"

            async with db.execute("SELECT amount FROM jackpot WHERE id = 1") as cursor:
                row = await cursor.fetchone()
                jackpot = row[0] if row else 0

            async with db.execute("""
                SELECT c.id, c.name, c.price, c.image_url, c.req_key_id, s.name as key_name, c.description
                FROM cases c LEFT JOIN shop_items s ON c.req_key_id = s.id WHERE c.category = ?
                ORDER BY c.id ASC
            """, (new_category,)) as cursor:
                all_cases = await cursor.fetchall()

        new_view = CasesView(all_cases, symbol, jackpot, category=new_category, page=0, owner_id=owner_id)
        await interaction.response.edit_message(view=new_view)


class PageButton(discord.ui.Button):
    def __init__(self, label, emoji, new_page, current_page, max_pages, all_cases, symbol, jackpot, category, owner_id=None):
        super().__init__(
            style=discord.ButtonStyle.secondary,
            label=label,
            emoji=emoji,
            disabled=(new_page < 0 or new_page >= max_pages)
        )
        self.new_page = new_page
        self.all_cases = all_cases
        self.symbol = symbol
        self.jackpot = jackpot
        self.category = category
        self.owner_id = owner_id

    async def callback(self, interaction: discord.Interaction):
        owner_id = getattr(self.view, "owner_id", self.owner_id)
        if not await _ensure_case_owner(interaction, owner_id):
            return

        new_view = CasesView(self.all_cases, self.symbol, self.jackpot, category=self.category, page=self.new_page, owner_id=owner_id)
        await interaction.response.edit_message(view=new_view)


class CasesView(discord.ui.LayoutView):
    def __init__(self, all_cases, symbol, jackpot_amount, category="base", page=0, owner_id=None):
        super().__init__(timeout=None)
        self.all_cases = all_cases
        self.symbol = symbol
        self.jackpot_amount = jackpot_amount
        self.category = category
        self.page = page
        self.owner_id = owner_id
        self.per_page = 3

        self.max_pages = max(1, (len(all_cases) + self.per_page - 1) // self.per_page)

        if self.page >= self.max_pages:
            self.page = max(0, self.max_pages - 1)

        self.build_ui()

    def build_ui(self):
        self.clear_items()
        components = []

        if SHOP_BANNER_URL:
            components.append(discord.ui.MediaGallery().add_item(media=SHOP_BANNER_URL))
            components.append(discord.ui.Separator(visible=True))

        components.append(
            discord.ui.TextDisplay(
                f"## 📦 Магазин кейсов\nНажмите на кнопку рядом с кейсом, чтобы открыть его.\n\n### 🎰 Текущий Джекпот: **{self.jackpot_amount:,}** {self.symbol}"
            )
        )
        components.append(discord.ui.Separator(visible=True))

        cat_row = discord.ui.ActionRow()
        cat_row.add_item(CategorySelect(self.category, owner_id=self.owner_id))
        components.append(cat_row)
        components.append(discord.ui.Separator(visible=True))

        start_idx = self.page * self.per_page
        end_idx = start_idx + self.per_page
        page_cases = self.all_cases[start_idx:end_idx]

        if not page_cases:
            components.append(discord.ui.TextDisplay("*В этой категории пока нет кейсов.*"))
        else:
            for case in page_cases:
                case_id, name, price, image_url, req_key_id, key_name, description = case

                if image_url:
                    components.append(discord.ui.MediaGallery().add_item(media=image_url))

                lines = [f"**{name}** (ID: {case_id})"]
                if description and description.strip():
                    lines.append(f"📝 {description.strip()}")
                if req_key_id:
                    lines.append(f"Требуется ключ: **{key_name}** 🔑 *(x3 = 3 кейса + 3 ключа)*")
                else:
                    lines.append(f"Цена: **{price:,}** {self.symbol} *(x3 = {price * 3:,} {self.symbol})*")

                card_text = "\n".join(lines)

                section = discord.ui.Section(
                    discord.ui.TextDisplay(card_text),
                    accessory=CaseOpenButton(case_id, name, price, self.symbol, req_key_id, key_name, owner_id=self.owner_id)
                )
                components.append(section)

                action_row = discord.ui.ActionRow()
                action_row.add_item(CaseTripleOpenButton(case_id, name, price, self.symbol, req_key_id, key_name, owner_id=self.owner_id))
                action_row.add_item(CaseInfoButton(case_id, name, self.symbol, owner_id=self.owner_id))
                components.append(action_row)

        if self.max_pages > 1:
            components.append(discord.ui.Separator(visible=True))
            nav_row = discord.ui.ActionRow()
            nav_row.add_item(PageButton("Назад", "◀️", self.page - 1, self.page, self.max_pages, self.all_cases, self.symbol, self.jackpot_amount, self.category, owner_id=self.owner_id))
            nav_row.add_item(discord.ui.Button(style=discord.ButtonStyle.primary, label=f"{self.page+1}/{self.max_pages}", disabled=True))
            nav_row.add_item(PageButton("Вперед", "▶️", self.page + 1, self.page, self.max_pages, self.all_cases, self.symbol, self.jackpot_amount, self.category, owner_id=self.owner_id))
            components.append(nav_row)

        container = discord.ui.Container(*components, accent_colour=SHOP_COLOR)
        self.add_item(container)


# --- КОГ ---
class Cases(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="cases", description="Посмотреть доступные кейсы")
    async def cases(self, interaction: discord.Interaction):
        await interaction.response.defer()
        async with aiosqlite.connect(DB_PATH, timeout=15.0) as db:
            async with db.execute("PRAGMA table_info(cases)") as cursor:
                cols = [c[1] for c in await cursor.fetchall()]
                if "category" not in cols:
                    await db.execute("ALTER TABLE cases ADD COLUMN category TEXT DEFAULT 'base'")
                if "description" not in cols:
                    await db.execute("ALTER TABLE cases ADD COLUMN description TEXT")
                await db.commit()

            async with db.execute("SELECT currency_symbol FROM settings WHERE id = 1") as cursor:
                row = await cursor.fetchone()
                symbol = row[0] if row else "🪙"

            async with db.execute("SELECT amount FROM jackpot WHERE id = 1") as cursor:
                row = await cursor.fetchone()
                jackpot_amount = row[0] if row else 0

            async with db.execute("""
                SELECT c.id, c.name, c.price, c.image_url, c.req_key_id, s.name as key_name, c.description
                FROM cases c LEFT JOIN shop_items s ON c.req_key_id = s.id WHERE c.category = 'base'
                ORDER BY c.id ASC
            """) as cursor:
                all_cases = await cursor.fetchall()

        view = CasesView(all_cases, symbol, jackpot_amount, category="base", page=0, owner_id=interaction.user.id)
        await interaction.followup.send(view=view)


async def setup(bot):
    await bot.add_cog(Cases(bot))
