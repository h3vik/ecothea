from core.quest_service import advance
from core.economy3 import JACKPOT
from core.season import MAID, event, bonus
from cogs.economy import contribute_fund
import discord
from discord.ext import commands
from discord import app_commands
import aiosqlite
import random
import asyncio
import time
from core.config import DB_PATH, DB_TIMEOUT

import io
import logging
from core.exchange import grant
from ui import market_art as art

SHOP_COLOR = discord.Color.red()
SHOP_BANNER_URL = "https://cdn.discordapp.com/attachments/1565998014907027567/1566000289545453668/67.png"


async def _ensure_case_owner(interaction: discord.Interaction, owner_id: int | None) -> bool:
    if owner_id is not None and interaction.user.id != owner_id:
        await interaction.response.send_message(
            "❌ Это меню кейсов открыл другой игрок! Вызовите `/cases`, чтобы открыть своё.", ephemeral=True
        )
        return False
    return True


def role_name(guild, rid, fallback=None):
    obj = guild.get_role(rid) if guild else None
    return getattr(obj, "name", None) or fallback or f"Роль {str(rid)[-6:]}"


def preview_lots(guild, cid, items, chance):
    lots = []
    if chance > 0:
        lots.append(art.JACK)
    if chance >= 100:
        return lots
    used = 0
    for kind, lo, hi, rid, sku, weight, name, linked in items:
        if not weight or weight < 0 or used >= 100:
            continue
        used += weight
        if kind == "money":
            lots.extend(art.money(bonus("box", n)) for n in (lo, (lo + hi) // 2, hi))
        elif kind == "role" and rid:
            lots.append(art.item_lot(role_name(guild, rid, name), True))
        elif kind == "item" and sku:
            lots.append(art.item_lot(name or f"Предмет {sku}", bool(linked), cid == 8))
        elif kind == "multiplier":
            lots.extend(art.boost(n) for n in (lo, hi))
        elif kind == "reset_kd":
            lots.append(art.RESET)
    if used < 100:
        lots.append(art.EMPTY)
    return lots


_render_slots = asyncio.Semaphore(1)


async def show_opening(interaction, case, items, hits, jp, lines):
    user = interaction.user
    count = len(hits)
    cost = "за ключ" if case.req_key_id else f"{art.number(case.price * count)} монет"
    label = f"×{count} · {cost}"
    msg = None
    title = f"{art.clean(case.case_name)} · ×{count}"
    result = discord.Embed(
        title=title[:250],
        description="\n".join(lines),
        color=0xFFD062 if any(x.color == art.GOLD for x in hits) else 0x55E4BE,
    )
    result.set_author(name=user.display_name)
    if any("инвентар" in x.lower() for x in lines):
        result.set_footer(text="Призы в /inventory • Продажа /sell • Обмен /trade")
    try:
        # The originating component belongs to the case catalogue, so only edit
        # the new followup, never the catalogue message.
        msg = await interaction.followup.send(f"📦 **{user.mention}** открывает **{title}**…", wait=True)
        choices = preview_lots(interaction.guild, case.case_id, items, jp[0] or 0)
        if case.case_id == 8:
            chance = sum(r[5] for r in items if r[0] == "item" and r[5])
            label += f" · приз {chance}%"
        async with _render_slots:
            gif, still = await asyncio.to_thread(
                art.reel,
                case.case_name,
                choices,
                hits,
                jp[0] or 0,
                label,
                min(8_000_000, getattr(interaction.guild, "filesize_limit", 8_000_000)),
            )
        if gif:
            await msg.edit(
                content=f"{user.mention} · **{title}**",
                attachments=[discord.File(io.BytesIO(gif), filename="opening.gif")],
            )
            await asyncio.sleep(art.DURATION)
        result.set_image(url="attachment://result.png")
        await msg.edit(
            content=None, embed=result, attachments=[discord.File(io.BytesIO(still), filename="result.png")]
        )
        return
    except Exception:
        logging.getLogger(__name__).exception("Не удалось показать ленту кейса %s", case.case_id)
    result.set_image(url=None)
    if msg is not None:
        try:
            await msg.edit(content=None, embed=result, attachments=[])
            return
        except (discord.HTTPException, asyncio.TimeoutError):
            pass
    await interaction.followup.send(embed=result)


async def _roll_single_case(
    db,
    guild: discord.Guild | None,
    member: discord.Member,
    case_id: int,
    symbol: str,
    jp_settings: tuple,
    case_items: list,
    hits: list,
):
    """Прокручивает один кейс, применяет награду в БД и возвращает (summary_line, is_jackpot, item_type)."""
    jp_chance, jp_min, jp_role_id = jp_settings

    is_jackpot = random.randint(1, 100) <= (jp_chance or 0)

    if is_jackpot:
        async with db.execute("SELECT amount FROM jackpot WHERE id = 1") as cursor:
            row = await cursor.fetchone()
            jp_amount = row[0] if row else 0

        jp_amount = min(300000, max(jp_min or 0, jp_amount * JACKPOT.get(case_id, 10) // 100))
        await db.execute("UPDATE jackpot SET amount=max(0,amount-?) WHERE id=1", (jp_amount,))
        await db.execute("DELETE FROM eco_empty WHERE uid=? AND kind=?", (member.id, case_id))
        await db.execute(
            "UPDATE users SET eco_source='jackpot',balance = balance + ?, jackpots_won = jackpots_won + 1 WHERE user_id = ?",
            (jp_amount, member.id),
        )
        line = f"👑 **ДЖЕКПОТ:** **{jp_amount:,}** {symbol}"
        if jp_role_id:
            await store_role(db, guild, member.id, jp_role_id, case_id)
            line += f" · 🎒 <@&{jp_role_id}> в инвентаре"
        hits.append(art.Lot(art.number(jp_amount), "ДЖЕКПОТ", "crown", art.GOLD))
        return line, True, "jackpot"

    protect = case_id in (1, 2, 3)
    ceiling = 100
    if protect:
        pity = await db.execute_fetchall(
            "SELECT n FROM eco_empty WHERE uid=? AND kind=?", (member.id, case_id)
        )
        if pity and pity[0][0] >= (2 if event() == "pity" else 3):
            ceiling = max(1, min(100, sum(max(0, item[5] or 0) for item in case_items)))
    ticket = random.randint(1, ceiling)
    chosen_item = None
    for item in case_items:
        ticket -= max(0, item[5] or 0)
        if ticket <= 0:
            chosen_item = item
            break

    if protect:
        if chosen_item:
            await db.execute("DELETE FROM eco_empty WHERE uid=? AND kind=?", (member.id, case_id))
        else:
            await db.execute(
                "INSERT INTO eco_empty VALUES(?,?,1) ON CONFLICT(uid,kind) DO UPDATE SET n=n+1",
                (member.id, case_id),
            )
    if not chosen_item:
        hits.append(art.EMPTY)
        return "💨 *Пусто*", False, None

    item_type = chosen_item[0]

    if item_type == "money":
        amount = bonus("box", random.randint(chosen_item[1], chosen_item[2]))
        await db.execute(
            "UPDATE users SET eco_source='cases',balance = balance + ? WHERE user_id = ?", (amount, member.id)
        )
        hits.append(art.money(amount))
        return f"💰 **{amount:,}** {symbol}", False, item_type

    if item_type == "role" and chosen_item[3]:
        await store_role(db, guild, member.id, chosen_item[3], case_id)
        hits.append(
            art.item_lot(
                role_name(guild, chosen_item[3], chosen_item[6] if len(chosen_item) > 6 else None), True
            )
        )
        return f"🎭 Роль <@&{chosen_item[3]}> в инвентаре. Активируйте через `/use`.", False, item_type

    if item_type == "multiplier":
        amount = random.randint(chosen_item[1], chosen_item[2])
        await db.execute("DELETE FROM case_boosts WHERE expires<=?", (time.time(),))
        boost_until = time.time() + 3600
        await db.execute(
            "INSERT INTO case_boosts(user_id,mult,expires) VALUES (?,?,?)", (member.id, amount, boost_until)
        )
        hits.append(art.boost(amount))
        return f"✨ Множитель **x{amount / 100}** (1ч)", False, item_type

    if item_type == "reset_kd":
        await db.execute("UPDATE users SET last_work = CASE WHEN EXISTS(SELECT 1 FROM specs WHERE uid=user_id AND kind='clock') THEN strftime('%s','now')-3600 ELSE 0 END, last_daily = 0 WHERE user_id = ?", (member.id,))
        hits.append(art.RESET)
        return "⏳ Сброс кулдаунов (`/work`, `/daily`)", False, item_type

    if item_type == "item" and chosen_item[4]:
        item_id = chosen_item[4]
        item_row = await db.execute_fetchall("SELECT name,role_id FROM shop_items WHERE id=?", (item_id,))
        if not item_row:
            raise ValueError(f"В кейсе {case_id} отсутствует предмет {item_id}")
        item_name, role = item_row[0]
        await grant(db, member.id, item_id, case_id)
        hits.append(art.item_lot(item_name, bool(role), case_id == 8))
        return f"🎒 В инвентаре **{art.clean(item_name)}** · `/use`", False, item_type

    hits.append(art.EMPTY)
    return "💨 *Пусто*", False, None


async def store_role(db, guild, uid, rid, case_id):
    rows = await db.execute_fetchall(
        "SELECT id FROM shop_items WHERE role_id=? ORDER BY price DESC,id LIMIT 1", (rid,)
    )
    if rows:
        item = rows[0][0]
    else:
        role = guild.get_role(rid) if guild else None
        name = f"🎭 {role.name[:55] if role else 'Призовая роль'} · {rid}"
        created = await db.execute(
            "INSERT INTO shop_items(name,price,role_id,message) VALUES(?,0,?,?)",
            (name, rid, "Приз из кейса. Активируйте через /use."),
        )
        item = created.lastrowid
    await grant(db, uid, item, case_id)


async def maid_split(db, case_id, price, symbol):
    if case_id != 8 or price < 4:
        return ""
    amount = price // 4
    await db.execute("INSERT OR IGNORE INTO users(user_id) VALUES(?)", (MAID,))
    await db.execute(
        "UPDATE users SET balance=balance+?,eco_source='transfer' WHERE user_id=?", (amount, MAID)
    )
    _, _, _, _, cycles, _, _, _ = await contribute_fund(db, amount, time.time())
    return f"Из стоимости кейса по **{amount:,}** {symbol} получили <@{MAID}> и копилка сервера." + (
        " Усиление запущено!" if cycles else ""
    )


class CaseOpenButton(discord.ui.Button):
    def __init__(self, case_id, case_name, price, symbol, req_key_id=None, key_name=None, owner_id=None):
        if req_key_id:
            super().__init__(
                style=discord.ButtonStyle.primary,
                label="Открыть ключом",
                emoji="🔑",
                custom_id=f"case_open_{case_id}_{owner_id or 'any'}",
            )
        else:
            super().__init__(
                style=discord.ButtonStyle.success,
                label=f"{price:,}",
                emoji=discord.PartialEmoji.from_str(symbol) if symbol.startswith("<:") else "🔓",
                custom_id=f"case_open_{case_id}_{owner_id or 'any'}",
            )

        self.case_id, self.case_name, self.price, self.symbol = case_id, case_name, price, symbol
        self.req_key_id, self.key_name = req_key_id, key_name
        self.owner_id = owner_id

    async def callback(self, interaction: discord.Interaction):
        owner_id = getattr(self.view, "owner_id", self.owner_id)
        if not await _ensure_case_owner(interaction, owner_id):
            return

        await interaction.response.defer()
        is_quest_done = False

        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            await db.execute("BEGIN IMMEDIATE")
            try:
                current = await db.execute_fetchall(
                    "SELECT price,req_key_id FROM cases WHERE id=?", (self.case_id,)
                )
                if not current or current[0] != (self.price, self.req_key_id):
                    await db.rollback()
                    await interaction.followup.send("Кейс изменён. Откройте /cases заново.", ephemeral=True)
                    return
                await db.execute("INSERT OR IGNORE INTO users(user_id) VALUES (?)", (interaction.user.id,))
                if self.req_key_id:
                    async with db.execute(
                        "SELECT id FROM inventory WHERE user_id = ? AND item_id = (SELECT id FROM shop_items WHERE name = ?) ORDER BY id ASC LIMIT 1",
                        (interaction.user.id, f"Кейс: {self.case_id}"),
                    ) as cursor:
                        has_case = await cursor.fetchone()
                    if not has_case:
                        await db.rollback()
                        await interaction.followup.send(
                            "❌ У вас нет этого кейса в инвентаре!", ephemeral=True
                        )
                        return

                    async with db.execute(
                        "SELECT id FROM inventory WHERE user_id = ? AND item_id = ? ORDER BY id ASC LIMIT 1",
                        (interaction.user.id, self.req_key_id),
                    ) as cursor:
                        has_key = await cursor.fetchone()
                    if not has_key:
                        await db.rollback()
                        await interaction.followup.send(
                            f"❌ У вас нет ключа **{self.key_name}**!", ephemeral=True
                        )
                        return

                    await db.execute("DELETE FROM inventory WHERE id = ?", (has_case[0],))
                    await db.execute("DELETE FROM inventory WHERE id = ?", (has_key[0],))
                else:
                    if self.price > 0:
                        async with db.execute(
                            "SELECT balance FROM users WHERE user_id = ?", (interaction.user.id,)
                        ) as cursor:
                            row = await cursor.fetchone()
                            balance = row[0] if row else 0
                        if balance < self.price:
                            await db.rollback()
                            await interaction.followup.send(
                                f"❌ Недостаточно средств! Кейс стоит **{self.price:,}** {self.symbol}.",
                                ephemeral=True,
                            )
                            return
                        cursor = await db.execute(
                            "UPDATE users SET eco_source='cases',balance = balance - ? WHERE user_id = ? AND balance >= ?",
                            (self.price, interaction.user.id, self.price),
                        )
                        if cursor.rowcount == 0:
                            await db.rollback()
                            await interaction.followup.send(
                                f"❌ Недостаточно средств! Кейс стоит **{self.price:,}** {self.symbol}.",
                                ephemeral=True,
                            )
                            return

                        jackpot_add = int(self.price * 0.10)
                        await db.execute(
                            "UPDATE jackpot SET amount = amount + ? WHERE id = 1", (jackpot_add,)
                        )

                await db.execute(
                    "UPDATE users SET cases_opened = cases_opened + 1 WHERE user_id = ?",
                    (interaction.user.id,),
                )

                async with db.execute(
                    "SELECT jackpot_chance, jackpot_min, jackpot_role_id FROM settings WHERE id = 1"
                ) as cursor:
                    jp_settings = await cursor.fetchone() or (0, 0, None)

                async with db.execute(
                    """SELECT r.item_type,r.amount_min,r.amount_max,r.role_id,r.item_id,r.weight,s.name,s.role_id
                       FROM case_items r LEFT JOIN shop_items s ON s.id=CASE WHEN r.item_type='item' THEN r.item_id
                       WHEN r.item_type='role' THEN (SELECT id FROM shop_items WHERE role_id=r.role_id ORDER BY price DESC,id LIMIT 1) END
                       WHERE r.case_id=? ORDER BY r.id""",
                    (self.case_id,),
                ) as cursor:
                    case_items = await cursor.fetchall()
                if any(row[0] == "item" and row[6] is None and row[5] for row in case_items):
                    await db.rollback()
                    await interaction.followup.send(
                        "В кейсе есть удалённый товар. Сообщите администрации. Оплата сохранена.",
                        ephemeral=True,
                    )
                    return
                if not case_items and not jp_settings[0]:
                    await db.rollback()
                    await interaction.followup.send("В кейсе нет наград. Списания не было.", ephemeral=True)
                    return

                split = await maid_split(db, self.case_id, 0 if self.req_key_id else self.price, self.symbol)
                hits = []
                line_text, _, rolled_type = await _roll_single_case(
                    db,
                    interaction.guild,
                    interaction.user,
                    self.case_id,
                    self.symbol,
                    jp_settings,
                    case_items,
                    hits,
                )
                is_quest_done = await advance(
                    db,
                    interaction.user.id,
                    "case",
                    1,
                    member=interaction.user,
                    unique={"case_unique": self.case_id},
                    extra={
                        "case_item": int(rolled_type in ("item", "role")),
                        "key_use": 1 if self.req_key_id else 0,
                    },
                )
                await db.commit()
            except Exception:
                await db.rollback()
                raise

        if split:
            line_text += "\n" + split
        await show_opening(interaction, self, case_items, hits, jp_settings, [line_text])

        if is_quest_done:
            quest_embed = discord.Embed(
                title="🎉 Квест выполнен!",
                description="Задание выполнено!\nЗайдите в `/quests`, чтобы забрать награду.",
                color=discord.Color.gold(),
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
            custom_id=f"case_open_x3_{case_id}_{owner_id or 'any'}",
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

        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            await db.execute("BEGIN IMMEDIATE")
            try:
                current = await db.execute_fetchall(
                    "SELECT price,req_key_id FROM cases WHERE id=?", (self.case_id,)
                )
                if not current or current[0] != (self.price, self.req_key_id):
                    await db.rollback()
                    await interaction.followup.send("Кейс изменён. Откройте /cases заново.", ephemeral=True)
                    return
                await db.execute("INSERT OR IGNORE INTO users(user_id) VALUES (?)", (interaction.user.id,))
                if self.req_key_id:
                    async with db.execute(
                        "SELECT id FROM inventory WHERE user_id = ? AND item_id = (SELECT id FROM shop_items WHERE name = ?) ORDER BY id ASC LIMIT ?",
                        (interaction.user.id, f"Кейс: {self.case_id}", count),
                    ) as cursor:
                        cases_rows = await cursor.fetchall()
                    if len(cases_rows) < count:
                        await db.rollback()
                        await interaction.followup.send(
                            f"❌ Для открытия **x3** нужно **{count}** таких кейса в инвентаре (у вас: **{len(cases_rows)}**).",
                            ephemeral=True,
                        )
                        return

                    async with db.execute(
                        "SELECT id FROM inventory WHERE user_id = ? AND item_id = ? ORDER BY id ASC LIMIT ?",
                        (interaction.user.id, self.req_key_id, count),
                    ) as cursor:
                        keys_rows = await cursor.fetchall()
                    if len(keys_rows) < count:
                        await db.rollback()
                        await interaction.followup.send(
                            f"❌ Для открытия **x3** нужно **{count}** ключа **{self.key_name}** (у вас: **{len(keys_rows)}**).",
                            ephemeral=True,
                        )
                        return

                    for (inv_id,) in cases_rows:
                        await db.execute("DELETE FROM inventory WHERE id = ?", (inv_id,))
                    for (key_inv_id,) in keys_rows:
                        await db.execute("DELETE FROM inventory WHERE id = ?", (key_inv_id,))
                else:
                    if total_price > 0:
                        async with db.execute(
                            "SELECT balance FROM users WHERE user_id = ?", (interaction.user.id,)
                        ) as cursor:
                            row = await cursor.fetchone()
                            balance = row[0] if row else 0
                        if balance < total_price:
                            await db.rollback()
                            await interaction.followup.send(
                                f"❌ Недостаточно средств! Три кейса стоят **{total_price:,}** {self.symbol}.",
                                ephemeral=True,
                            )
                            return

                        cursor = await db.execute(
                            "UPDATE users SET eco_source='cases',balance = balance - ? WHERE user_id = ? AND balance >= ?",
                            (total_price, interaction.user.id, total_price),
                        )
                        if cursor.rowcount == 0:
                            await db.rollback()
                            await interaction.followup.send(
                                f"❌ Недостаточно средств! Три кейса стоят **{total_price:,}** {self.symbol}.",
                                ephemeral=True,
                            )
                            return

                        jackpot_add = int(total_price * 0.10)
                        await db.execute(
                            "UPDATE jackpot SET amount = amount + ? WHERE id = 1", (jackpot_add,)
                        )

                await db.execute(
                    "UPDATE users SET cases_opened = cases_opened + ? WHERE user_id = ?",
                    (count, interaction.user.id),
                )

                async with db.execute(
                    "SELECT jackpot_chance, jackpot_min, jackpot_role_id FROM settings WHERE id = 1"
                ) as cursor:
                    jp_settings = await cursor.fetchone() or (0, 0, None)

                async with db.execute(
                    """SELECT r.item_type,r.amount_min,r.amount_max,r.role_id,r.item_id,r.weight,s.name,s.role_id
                       FROM case_items r LEFT JOIN shop_items s ON s.id=CASE WHEN r.item_type='item' THEN r.item_id
                       WHEN r.item_type='role' THEN (SELECT id FROM shop_items WHERE role_id=r.role_id ORDER BY price DESC,id LIMIT 1) END
                       WHERE r.case_id=? ORDER BY r.id""",
                    (self.case_id,),
                ) as cursor:
                    case_items = await cursor.fetchall()
                if any(row[0] == "item" and row[6] is None and row[5] for row in case_items):
                    await db.rollback()
                    await interaction.followup.send(
                        "В кейсе есть удалённый товар. Сообщите администрации. Оплата сохранена.",
                        ephemeral=True,
                    )
                    return
                if not case_items and not jp_settings[0]:
                    await db.rollback()
                    await interaction.followup.send("В кейсе нет наград. Списания не было.", ephemeral=True)
                    return

                split = await maid_split(db, self.case_id, 0 if self.req_key_id else total_price, self.symbol)
                hits, lines = [], []
                items_won = 0
                for idx in range(1, count + 1):
                    line_text, _, rolled_type = await _roll_single_case(
                        db,
                        interaction.guild,
                        interaction.user,
                        self.case_id,
                        self.symbol,
                        jp_settings,
                        case_items,
                        hits,
                    )
                    lines.append(f"**#{idx}:** {line_text}")
                    items_won += int(rolled_type in ("item", "role"))
                is_quest_done = await advance(
                    db,
                    interaction.user.id,
                    "case",
                    count,
                    member=interaction.user,
                    unique={"case_unique": self.case_id},
                    extra={"case_item": items_won, "key_use": count if self.req_key_id else 0},
                )
                await db.commit()
            except Exception:
                await db.rollback()
                raise

        if split:
            lines.append(split)
        await show_opening(interaction, self, case_items, hits, jp_settings, lines)

        if is_quest_done:
            quest_embed = discord.Embed(
                title="🎉 Квест выполнен!",
                description="Задание выполнено!\nЗайдите в `/quests`, чтобы забрать награду.",
                color=discord.Color.gold(),
            )
            try:
                await interaction.followup.send(embed=quest_embed, ephemeral=True)
            except (discord.HTTPException, asyncio.TimeoutError):
                pass


# --- КНОПКА "ЧТО В КЕЙСЕ?" ---
class CaseInfoButton(discord.ui.Button):
    def __init__(self, case_id, case_name, symbol, owner_id=None):
        super().__init__(
            style=discord.ButtonStyle.secondary,
            label="Что в кейсе?",
            emoji="❓",
            custom_id=f"case_info_{case_id}_{owner_id or 'any'}",
        )
        self.case_id, self.case_name, self.symbol = case_id, case_name, symbol
        self.owner_id = owner_id

    async def callback(self, interaction: discord.Interaction):
        owner_id = getattr(self.view, "owner_id", self.owner_id)
        if not await _ensure_case_owner(interaction, owner_id):
            return

        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            async with db.execute(
                """
                SELECT ci.item_type, ci.amount_min, ci.amount_max, ci.role_id, ci.weight, si.name
                FROM case_items ci LEFT JOIN shop_items si ON ci.item_id = si.id WHERE ci.case_id = ?
            """,
                (self.case_id,),
            ) as cursor:
                items = await cursor.fetchall()

            async with db.execute(
                "SELECT jackpot_chance, jackpot_min, jackpot_role_id FROM settings WHERE id = 1"
            ) as cursor:
                jp_chance, jp_min, jp_role_id = await cursor.fetchone()

            async with db.execute("SELECT amount FROM jackpot WHERE id = 1") as cursor:
                jp_amount = (await cursor.fetchone())[0]

        if not items and jp_chance == 0:
            await interaction.response.send_message("❌ В этом кейсе пока нет наград.", ephemeral=True)
            return

        embed = discord.Embed(
            title=f"📋 Содержимое кейса: {art.clean(self.case_name)}",
            description="Вот что может выпасть из этого кейса:\n",
            color=discord.Color.blurple(),
        )

        total_weight = 0
        for item in items:
            item_type, amount_min, amount_max, role_id, weight, item_name = item
            display_weight = weight if weight is not None else 0
            total_weight += display_weight

            if item_type == "money":
                amount_min, amount_max = bonus("box", amount_min), bonus("box", amount_max)
                text = f"💰 **Монеты:** от **{amount_min:,}** до **{amount_max:,}** {self.symbol}"
            elif item_type == "role" and role_id:
                role = interaction.guild.get_role(role_id) if interaction.guild else None
                role_name = role.mention if role else "Удалённая роль"
                text = f"🎭 **Роль:** {role_name} · в инвентарь"
            elif item_type == "multiplier":
                text = f"✨ **Множитель:** от **x{amount_min / 100}** до **x{amount_max / 100}** на 1 час"
            elif item_type == "reset_kd":
                text = "⏳ **Сброс кулдаунов** (на /work и /daily)"
            elif item_type == "item":
                text = f"🎒 **Предмет из магазина:** **{art.clean(item_name or 'Предмет удалён')}**"
            else:
                continue

            embed.add_field(name=f"Шанс: {display_weight}%", value=text, inline=False)

        if jp_chance > 0:
            part = JACKPOT.get(self.case_id, 10)
            jp_text = f"🎰 **Джекпот** • {part}% банка, до 300 000. Сейчас **{min(300000, max(jp_min or 0, jp_amount * part // 100)):,}** {self.symbol}."
            if jp_role_id and interaction.guild:
                role = interaction.guild.get_role(jp_role_id)
                if role:
                    jp_text += f"\n➕ Роль {role.mention} попадёт в инвентарь."

            embed.add_field(
                name=f"👑 Шанс: {jp_chance}% (не входит в обычный пул)", value=jp_text, inline=False
            )

        embed.set_footer(
            text=f"Сумма обычных шансов: {total_weight}%. Остаток ({100 - total_weight}%) = шанс пустого кейса."
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)


# --- МЕНЮ КЕЙСОВ С КАТЕГОРИЯМИ И ПАГИНАЦИЕЙ ---
class CategorySelect(discord.ui.Select):
    def __init__(self, current_category, owner_id=None):
        options = [
            discord.SelectOption(
                label="Базовые", value="base", emoji="📦", default=(current_category == "base")
            ),
            discord.SelectOption(
                label="Особые", value="special", emoji="✨", default=(current_category == "special")
            ),
        ]
        super().__init__(
            placeholder="Выберите категорию кейсов...", min_values=1, max_values=1, options=options
        )
        self.owner_id = owner_id

    async def callback(self, interaction: discord.Interaction):
        owner_id = getattr(self.view, "owner_id", self.owner_id)
        if not await _ensure_case_owner(interaction, owner_id):
            return

        new_category = self.values[0]
        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            async with db.execute("SELECT currency_symbol FROM settings WHERE id = 1") as cursor:
                row = await cursor.fetchone()
                symbol = row[0] if row else "🪙"

            async with db.execute("SELECT amount FROM jackpot WHERE id = 1") as cursor:
                row = await cursor.fetchone()
                jackpot = row[0] if row else 0

            async with db.execute(
                """
                SELECT c.id, c.name, c.price, c.image_url, c.req_key_id, s.name as key_name, c.description
                FROM cases c LEFT JOIN shop_items s ON c.req_key_id = s.id WHERE c.category = ?
                ORDER BY c.id ASC
            """,
                (new_category,),
            ) as cursor:
                all_cases = await cursor.fetchall()

        new_view = CasesView(all_cases, symbol, jackpot, category=new_category, page=0, owner_id=owner_id)
        await interaction.response.edit_message(view=new_view)


class PageButton(discord.ui.Button):
    def __init__(
        self,
        label,
        emoji,
        new_page,
        current_page,
        max_pages,
        all_cases,
        symbol,
        jackpot,
        category,
        owner_id=None,
    ):
        super().__init__(
            style=discord.ButtonStyle.secondary,
            label=label,
            emoji=emoji,
            disabled=(new_page < 0 or new_page >= max_pages),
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

        new_view = CasesView(
            self.all_cases,
            self.symbol,
            self.jackpot,
            category=self.category,
            page=self.new_page,
            owner_id=owner_id,
        )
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
                name = art.clean(name)
                if key_name:
                    key_name = art.clean(key_name)

                if image_url:
                    components.append(discord.ui.MediaGallery().add_item(media=image_url))

                lines = [f"**{name}** (ID: {case_id})"]
                if description and description.strip():
                    lines.append(f"📝 {description.strip()}")
                if req_key_id:
                    lines.append(f"Требуется ключ: **{key_name}** 🔑 *(x3 = 3 кейса + 3 ключа)*")
                else:
                    lines.append(f"Цена: **{price:,}** {self.symbol} *(x3 = {price * 3:,} {self.symbol})*")

                lines.append(
                    f"👑 {JACKPOT.get(case_id, 10)}% банка"
                    + (
                        f" · после {2 if event() == 'pity' else 3} пустых подряд - приз"
                        if case_id in (1, 2, 3)
                        else ""
                    )
                )
                if case_id == 8:
                    lines.append("25% цены получает горничная, ещё 25% идут в копилку сервера.")
                card_text = "\n".join(lines)

                section = discord.ui.Section(
                    discord.ui.TextDisplay(card_text),
                    accessory=CaseOpenButton(
                        case_id, name, price, self.symbol, req_key_id, key_name, owner_id=self.owner_id
                    ),
                )
                components.append(section)

                action_row = discord.ui.ActionRow()
                action_row.add_item(
                    CaseTripleOpenButton(
                        case_id, name, price, self.symbol, req_key_id, key_name, owner_id=self.owner_id
                    )
                )
                action_row.add_item(CaseInfoButton(case_id, name, self.symbol, owner_id=self.owner_id))
                components.append(action_row)

        if self.max_pages > 1:
            components.append(discord.ui.Separator(visible=True))
            nav_row = discord.ui.ActionRow()
            nav_row.add_item(
                PageButton(
                    "Назад",
                    "◀️",
                    self.page - 1,
                    self.page,
                    self.max_pages,
                    self.all_cases,
                    self.symbol,
                    self.jackpot_amount,
                    self.category,
                    owner_id=self.owner_id,
                )
            )
            nav_row.add_item(
                discord.ui.Button(
                    style=discord.ButtonStyle.primary,
                    label=f"{self.page + 1}/{self.max_pages}",
                    disabled=True,
                )
            )
            nav_row.add_item(
                PageButton(
                    "Вперед",
                    "▶️",
                    self.page + 1,
                    self.page,
                    self.max_pages,
                    self.all_cases,
                    self.symbol,
                    self.jackpot_amount,
                    self.category,
                    owner_id=self.owner_id,
                )
            )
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
        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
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

        view = CasesView(
            all_cases, symbol, jackpot_amount, category="base", page=0, owner_id=interaction.user.id
        )
        await interaction.followup.send(view=view)


async def setup(bot):
    await bot.add_cog(Cases(bot))
