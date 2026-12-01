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


async def _roll_single_case(db, guild: discord.Guild, member: discord.Member, case_id: int, symbol: str):
    """Прокручивает один кейс, применяет награду в БД и возвращает (summary_line, is_jackpot)."""
    async with db.execute("SELECT jackpot_chance, jackpot_min, jackpot_role_id FROM settings WHERE id = 1") as cursor:
        jp_chance, jp_min, jp_role_id = await cursor.fetchone()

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
        if jp_role_id:
            role = guild.get_role(jp_role_id)
            if role:
                try:
                    await member.add_roles(role)
                    line += f" + роль {role.mention}"
                except discord.Forbidden:
                    line += " *(роль не выдана: нет прав)*"
        return line, True

    async with db.execute(
        "SELECT item_type, amount_min, amount_max, role_id, item_id, weight FROM case_items WHERE case_id = ?",
        (case_id,)
    ) as cursor:
        items = list(await cursor.fetchall())

    random.shuffle(items)
    chosen_item = None
    for item in items:
        weight = item[5] if item[5] is not None else 0
        if random.randint(1, 100) <= weight:
            chosen_item = item
            break

    if not chosen_item:
        return "💨 *Пусто*", False

    item_type = chosen_item[0]

    if item_type == "money":
        amount = random.randint(chosen_item[1], chosen_item[2])
        await db.execute("UPDATE users SET balance = balance + ? WHERE user_id = ?", (amount, member.id))
        return f"💰 **{amount:,}** {symbol}", False

    if item_type == "role" and chosen_item[3]:
        role = guild.get_role(chosen_item[3])
        if role:
            try:
                await member.add_roles(role)
                return f"🎭 Роль {role.mention}", False
            except discord.Forbidden:
                return "❌ Роль не выдана (нет прав)", False
        return "❌ Роль удалена с сервера", False

    if item_type == "multiplier":
        amount = random.randint(chosen_item[1], chosen_item[2])
        boost_until = time.time() + 3600
        await db.execute(
            "UPDATE users SET donate_boost_until = MAX(donate_boost_until, ?) WHERE user_id = ?",
            (boost_until, member.id)
        )
        return f"✨ Множитель **x{amount/100}** (1ч)", False

    if item_type == "reset_kd":
        await db.execute("UPDATE users SET last_work = 0, last_daily = 0 WHERE user_id = ?", (member.id,))
        return "⏳ Сброс кулдаунов (`/work`, `/daily`)", False

    if item_type == "item" and chosen_item[4]:
        item_id = chosen_item[4]
        await db.execute("INSERT INTO inventory (user_id, item_id) VALUES (?, ?)", (member.id, item_id))
        async with db.execute("SELECT name FROM shop_items WHERE id = ?", (item_id,)) as cursor:
            item_row = await cursor.fetchone()
            item_name = item_row[0] if item_row else f"ID {item_id}"
        return f"🎒 Предмет **{item_name}**", False

    return "💨 *Пусто*", False


# --- КНОПКА ОТКРЫТИЯ КЕЙСА ---
class CaseOpenButton(discord.ui.Button):
    def __init__(self, case_id, case_name, price, symbol, req_key_id=None, key_name=None):
        if req_key_id:
            super().__init__(style=discord.ButtonStyle.primary, label="Открыть ключом", emoji="🔑", custom_id=f"case_open_{case_id}")
        else:
            super().__init__(style=discord.ButtonStyle.success, label=f"{price:,}", emoji="🔓", custom_id=f"case_open_{case_id}")

        self.case_id, self.case_name, self.price, self.symbol = case_id, case_name, price, symbol
        self.req_key_id, self.key_name = req_key_id, key_name

    async def callback(self, interaction: discord.Interaction):
        is_quest_done = False

        async with aiosqlite.connect(DB_PATH) as db:
            if self.req_key_id:
                async with db.execute("SELECT id FROM inventory WHERE user_id = ? AND item_id = ?", (interaction.user.id, self.case_id)) as cursor:
                    has_case = await cursor.fetchone()
                if not has_case:
                    await interaction.response.send_message("❌ У вас нет этого кейса в инвентаре!", ephemeral=True)
                    return

                async with db.execute("SELECT id FROM inventory WHERE user_id = ? AND item_id = ?", (interaction.user.id, self.req_key_id)) as cursor:
                    has_key = await cursor.fetchone()
                if not has_key:
                    await interaction.response.send_message(f"❌ У вас нет ключа **{self.key_name}**!", ephemeral=True)
                    return

                await db.execute("DELETE FROM inventory WHERE id = ?", (has_case[0],))
                await db.execute("DELETE FROM inventory WHERE id = ?", (has_key[0],))
            else:
                if self.price > 0:
                    async with db.execute("SELECT balance FROM users WHERE user_id = ?", (interaction.user.id,)) as cursor:
                        row = await cursor.fetchone()
                        balance = row[0] if row else 0
                    if balance < self.price:
                        await interaction.response.send_message(f"❌ Недостаточно средств! Кейс стоит **{self.price:,}** {self.symbol}.", ephemeral=True)
                        return
                    await db.execute("UPDATE users SET balance = balance - ? WHERE user_id = ?", (self.price, interaction.user.id))

                    jackpot_add = int(self.price * 0.10)
                    await db.execute("UPDATE jackpot SET amount = amount + ? WHERE id = 1", (jackpot_add,))

            await db.execute("UPDATE users SET cases_opened = cases_opened + 1 WHERE user_id = ?", (interaction.user.id,))

            today = datetime.now().strftime("%Y-%m-%d")
            async with db.execute("SELECT id, progress, target, is_completed FROM user_quests WHERE user_id = ? AND quest_type = 'case' AND last_reset = ?", (interaction.user.id, today)) as q_cursor:
                quest = await q_cursor.fetchone()
            if quest and not quest[3]:
                new_progress = quest[1] + 1
                if new_progress >= quest[2]:
                    new_progress = quest[2]
                    await db.execute("UPDATE user_quests SET progress = ?, is_completed = 1 WHERE id = ?", (new_progress, quest[0]))

                    async with db.execute("SELECT notify_quests FROM users WHERE user_id = ?", (interaction.user.id,)) as u_cursor:
                        u_row = await u_cursor.fetchone()
                        if u_row and u_row[0] == 1:
                            is_quest_done = True
                else:
                    await db.execute("UPDATE user_quests SET progress = ? WHERE id = ?", (new_progress, quest[0]))

            await db.commit()

        async with aiosqlite.connect(DB_PATH) as db:
            async with db.execute("SELECT jackpot_chance, jackpot_min, jackpot_role_id FROM settings WHERE id = 1") as cursor:
                jp_chance, jp_min, jp_role_id = await cursor.fetchone()

            is_jackpot = random.randint(1, 100) <= jp_chance

            if is_jackpot:
                async with db.execute("SELECT amount FROM jackpot WHERE id = 1") as cursor:
                    jp_amount = (await cursor.fetchone())[0]

                if jp_amount < jp_min:
                    jp_amount = jp_min

                await db.execute("UPDATE jackpot SET amount = 0 WHERE id = 1")
                chosen_item = ("jackpot", jp_amount, 0, jp_role_id, None, 0)
            else:
                async with db.execute("SELECT item_type, amount_min, amount_max, role_id, item_id, weight FROM case_items WHERE case_id = ?", (self.case_id,)) as cursor:
                    items = await cursor.fetchall()

                random.shuffle(items)
                chosen_item = None
                for item in items:
                    weight = item[5] if item[5] is not None else 0
                    if random.randint(1, 100) <= weight:
                        chosen_item = item
                        break

        item_type = chosen_item[0] if chosen_item else None

        if item_type == "jackpot":
            final_emoji_list = ["👑", "💎", "🏆"]
        else:
            final_emoji = REWARD_EMOJIS.get(item_type, "💨")
            final_emoji_list = [final_emoji] * 3

        await interaction.response.send_message(f"🎰 **{interaction.user.mention} вскрывает кейс {self.case_name}...**\n*Барабаны крутятся...*")
        msg = await interaction.original_response()

        animation_frames = ["🍒", "💎", "🍋", "🔔", "⭐", "🎁", "💰", "🎭", "✨", "🎰", "🎒"]

        for _ in range(4):
            random.shuffle(animation_frames)
            frame_text = " | ".join(animation_frames[:3])
            await asyncio.sleep(0.4)
            await msg.edit(content=f"🎰 **{interaction.user.mention} вскрывает кейс {self.case_name}...**\n**[ {frame_text} ]**")

        await asyncio.sleep(0.4)
        await msg.edit(content=f"🎰 **{interaction.user.mention} вскрывает кейс {self.case_name}...**\n**[ {' | '.join(final_emoji_list)} ]**")

        await asyncio.sleep(0.8)

        result_embed = discord.Embed(title=f"📦 {interaction.user.display_name} открыл {self.case_name}!", color=discord.Color.gold())

        async with aiosqlite.connect(DB_PATH) as db:
            if not chosen_item:
                result_embed.description = "💨 Кейс оказался пустым. Не повезло..."
                result_embed.color = discord.Color.dark_grey()

            elif item_type == "jackpot":
                jp_amount, _, jp_role_id, _, _ = chosen_item[1:]

                await db.execute("UPDATE users SET balance = balance + ?, jackpots_won = jackpots_won + 1 WHERE user_id = ?", (jp_amount, interaction.user.id))
                desc = f"💰 Вы сорвали **ДЖЕКПОТ** и забрали **{jp_amount:,}** {self.symbol}!"

                if jp_role_id:
                    role = interaction.guild.get_role(jp_role_id)
                    if role:
                        try:
                            await interaction.user.add_roles(role)
                            desc += f"\n🎭 А также получили эксклюзивную роль {role.mention}!"
                        except discord.Forbidden:
                            desc += "\n❌ Ошибка: не удалось выдать роль."

                result_embed.title = "🎉🎉🎉 ДЖЕКПОТ! 🎉🎉🎉"
                result_embed.description = desc
                result_embed.color = discord.Color.gold()

            elif item_type == "money":
                amount = random.randint(chosen_item[1], chosen_item[2])
                await db.execute("UPDATE users SET balance = balance + ? WHERE user_id = ?", (amount, interaction.user.id))
                result_embed.description = f"💰 Выпало **{amount:,}** {self.symbol}!"

            elif item_type == "role" and chosen_item[3]:
                role = interaction.guild.get_role(chosen_item[3])
                if role:
                    try:
                        await interaction.user.add_roles(role)
                        result_embed.description = f"🎭 Выпала роль {role.mention}!"
                    except discord.Forbidden:
                        result_embed.description = "❌ Ошибка: бот не может выдать роль."
                else:
                    result_embed.description = "❌ Ошибка: роль удалена с сервера."

            elif item_type == "multiplier":
                amount = random.randint(chosen_item[1], chosen_item[2])
                boost_until = time.time() + 3600
                await db.execute("UPDATE users SET donate_boost_until = MAX(donate_boost_until, ?) WHERE user_id = ?", (boost_until, interaction.user.id))
                result_embed.description = f"✨ Выпал временный множитель **x{amount/100}** на 1 час!"

            elif item_type == "reset_kd":
                await db.execute("UPDATE users SET last_work = 0, last_daily = 0 WHERE user_id = ?", (interaction.user.id,))
                result_embed.description = "⏳ Выпал **сброс кулдаунов**!"

            elif item_type == "item" and chosen_item[4]:
                item_id = chosen_item[4]
                await db.execute("INSERT INTO inventory (user_id, item_id) VALUES (?, ?)", (interaction.user.id, item_id))

                async with db.execute("SELECT name FROM shop_items WHERE id = ?", (item_id,)) as cursor:
                    item_name = (await cursor.fetchone())[0]

                result_embed.description = f"🎒 Выпал предмет **{item_name}**!\nОн добавлен в ваш инвентарь (`/inventory`)."

            await db.commit()

        await msg.edit(content=None, embed=result_embed)

        if is_quest_done:
            quest_embed = discord.Embed(
                title="🎉 Квест выполнен!",
                description="Вы выполнили квест **«Коллекционер»**!\nЗайдите в `/quests`, чтобы забрать награду.",
                color=discord.Color.gold()
            )
            await interaction.followup.send(embed=quest_embed, ephemeral=True)


# --- КНОПКА ТРОЙНОГО ОТКРЫТИЯ (x3) ---
class CaseTripleOpenButton(discord.ui.Button):
    def __init__(self, case_id, case_name, price, symbol, req_key_id=None, key_name=None):
        super().__init__(
            style=discord.ButtonStyle.secondary,
            label="Открыть x3",
            emoji="⚡",
            custom_id=f"case_open_x3_{case_id}"
        )
        self.case_id = case_id
        self.case_name = case_name
        self.price = price
        self.symbol = symbol
        self.req_key_id = req_key_id
        self.key_name = key_name

    async def callback(self, interaction: discord.Interaction):
        is_quest_done = False
        total_price = self.price * 3

        async with aiosqlite.connect(DB_PATH) as db:
            if self.req_key_id:
                async with db.execute(
                    "SELECT id FROM inventory WHERE user_id = ? AND item_id = ? ORDER BY id ASC LIMIT 3",
                    (interaction.user.id, self.case_id)
                ) as cursor:
                    cases_rows = await cursor.fetchall()
                if len(cases_rows) < 3:
                    await interaction.response.send_message(
                        f"❌ Для открытия **x3** нужно **3** таких кейса в инвентаре (у вас: **{len(cases_rows)}**).",
                        ephemeral=True
                    )
                    return

                async with db.execute(
                    "SELECT id FROM inventory WHERE user_id = ? AND item_id = ? ORDER BY id ASC LIMIT 3",
                    (interaction.user.id, self.req_key_id)
                ) as cursor:
                    keys_rows = await cursor.fetchall()
                if len(keys_rows) < 3:
                    await interaction.response.send_message(
                        f"❌ Для открытия **x3** нужно **3** ключа **{self.key_name}** (у вас: **{len(keys_rows)}**).",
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
                        await interaction.response.send_message(
                            f"❌ Недостаточно средств! Три кейса стоят **{total_price:,}** {self.symbol}.",
                            ephemeral=True
                        )
                        return
                    await db.execute("UPDATE users SET balance = balance - ? WHERE user_id = ?", (total_price, interaction.user.id))
                    jackpot_add = int(total_price * 0.10)
                    await db.execute("UPDATE jackpot SET amount = amount + ? WHERE id = 1", (jackpot_add,))

            await db.execute("UPDATE users SET cases_opened = cases_opened + 3 WHERE user_id = ?", (interaction.user.id,))

            today = datetime.now().strftime("%Y-%m-%d")
            async with db.execute(
                "SELECT id, progress, target, is_completed FROM user_quests WHERE user_id = ? AND quest_type = 'case' AND last_reset = ?",
                (interaction.user.id, today)
            ) as q_cursor:
                quest = await q_cursor.fetchone()
            if quest and not quest[3]:
                new_progress = min(quest[2], quest[1] + 3)
                if new_progress >= quest[2]:
                    await db.execute("UPDATE user_quests SET progress = ?, is_completed = 1 WHERE id = ?", (quest[2], quest[0]))
                    async with db.execute("SELECT notify_quests FROM users WHERE user_id = ?", (interaction.user.id,)) as u_cursor:
                        u_row = await u_cursor.fetchone()
                        if u_row and u_row[0] == 1:
                            is_quest_done = True
                else:
                    await db.execute("UPDATE user_quests SET progress = ? WHERE id = ?", (new_progress, quest[0]))

            await db.commit()

        await interaction.response.send_message(
            f"⚡ **{interaction.user.mention} запускает тройное открытие (x3) кейса {self.case_name}...**\n*Крутим 3 барабана...*"
        )
        msg = await interaction.original_response()

        animation_frames = ["🍒", "💎", "🍋", "🔔", "⭐", "🎁", "💰", "🎭", "✨", "🎰", "🎒"]
        for _ in range(3):
            random.shuffle(animation_frames)
            frame_text = " | ".join(animation_frames[:3])
            await asyncio.sleep(0.4)
            await msg.edit(
                content=f"⚡ **{interaction.user.mention} вскрывает 3x {self.case_name}...**\n**[ {frame_text} ]**"
            )

        lines = []
        any_jackpot = False

        async with aiosqlite.connect(DB_PATH) as db:
            for idx in range(1, 4):
                line_text, rolled_jp = await _roll_single_case(
                    db, interaction.guild, interaction.user, self.case_id, self.symbol
                )
                lines.append(f"**#{idx}:** {line_text}")
                if rolled_jp:
                    any_jackpot = True
            await db.commit()

        result_embed = discord.Embed(
            title="🎉🎉🎉 ТРОЙНОЙ ДЖЕКПОТ! 🎉🎉🎉" if any_jackpot else f"⚡ {interaction.user.display_name} открыл 3x {self.case_name}!",
            description="\n".join(lines),
            color=discord.Color.gold()
        )
        await msg.edit(content=None, embed=result_embed)

        if is_quest_done:
            quest_embed = discord.Embed(
                title="🎉 Квест выполнен!",
                description="Вы выполнили квест **«Коллекционер»**!\nЗайдите в `/quests`, чтобы забрать награду.",
                color=discord.Color.gold()
            )
            await interaction.followup.send(embed=quest_embed, ephemeral=True)


# --- КНОПКА "ЧТО В КЕЙСЕ?" ---
class CaseInfoButton(discord.ui.Button):
    def __init__(self, case_id, case_name, symbol):
        super().__init__(style=discord.ButtonStyle.secondary, label="Что в кейсе?", emoji="❓", custom_id=f"case_info_{case_id}")
        self.case_id, self.case_name, self.symbol = case_id, case_name, symbol

    async def callback(self, interaction: discord.Interaction):
        async with aiosqlite.connect(DB_PATH) as db:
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
                role = interaction.guild.get_role(role_id)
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
            if jp_role_id:
                role = interaction.guild.get_role(jp_role_id)
                if role:
                    jp_text += f"\n➕ Эксклюзивная роль {role.mention}!"

            embed.add_field(name=f"👑 Шанс: {jp_chance}% (не входит в обычный пул)", value=jp_text, inline=False)

        embed.set_footer(text=f"Сумма обычных шансов: {total_weight}%. Остаток ({100 - total_weight}%) = шанс пустого кейса.")
        await interaction.response.send_message(embed=embed, ephemeral=True)


# --- МЕНЮ КЕЙСОВ С КАТЕГОРИЯМИ И ПАГИНАЦИЕЙ ---
class CategorySelect(discord.ui.Select):
    def __init__(self, current_category):
        options = [
            discord.SelectOption(label="Базовые", value="base", emoji="📦", default=(current_category == "base")),
            discord.SelectOption(label="Особые", value="special", emoji="✨", default=(current_category == "special"))
        ]
        super().__init__(placeholder="Выберите категорию кейсов...", min_values=1, max_values=1, options=options)

    async def callback(self, interaction: discord.Interaction):
        new_category = self.values[0]
        async with aiosqlite.connect(DB_PATH) as db:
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

        new_view = CasesView(all_cases, symbol, jackpot, category=new_category, page=0)
        await interaction.response.edit_message(view=new_view)


class PageButton(discord.ui.Button):
    def __init__(self, label, emoji, new_page, current_page, max_pages, all_cases, symbol, jackpot, category):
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

    async def callback(self, interaction: discord.Interaction):
        new_view = CasesView(self.all_cases, self.symbol, self.jackpot, category=self.category, page=self.new_page)
        await interaction.response.edit_message(view=new_view)


class CasesView(discord.ui.LayoutView):
    def __init__(self, all_cases, symbol, jackpot_amount, category="base", page=0):
        super().__init__(timeout=None)
        self.all_cases = all_cases
        self.symbol = symbol
        self.jackpot_amount = jackpot_amount
        self.category = category
        self.page = page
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
        cat_row.add_item(CategorySelect(self.category))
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
                    accessory=CaseOpenButton(case_id, name, price, self.symbol, req_key_id, key_name)
                )
                components.append(section)

                action_row = discord.ui.ActionRow()
                action_row.add_item(CaseTripleOpenButton(case_id, name, price, self.symbol, req_key_id, key_name))
                action_row.add_item(CaseInfoButton(case_id, name, self.symbol))
                components.append(action_row)

        if self.max_pages > 1:
            components.append(discord.ui.Separator(visible=True))
            nav_row = discord.ui.ActionRow()
            nav_row.add_item(PageButton("Назад", "◀️", self.page - 1, self.page, self.max_pages, self.all_cases, self.symbol, self.jackpot_amount, self.category))
            nav_row.add_item(discord.ui.Button(style=discord.ButtonStyle.primary, label=f"{self.page+1}/{self.max_pages}", disabled=True))
            nav_row.add_item(PageButton("Вперед", "▶️", self.page + 1, self.page, self.max_pages, self.all_cases, self.symbol, self.jackpot_amount, self.category))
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
        async with aiosqlite.connect(DB_PATH) as db:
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

        view = CasesView(all_cases, symbol, jackpot_amount, category="base", page=0)
        await interaction.followup.send(view=view)


async def setup(bot):
    await bot.add_cog(Cases(bot))