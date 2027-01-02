from core import specs
import re
import asyncio
import logging
import discord
from core.quest_service import advance
from discord.ext import commands
from discord import app_commands
import aiosqlite
import time
import uuid
from datetime import datetime
from core.config import DB_PATH, DB_TIMEOUT
from parasite_system import (
    PARASITE_ITEM_ID,
    PARASITE_ROLE_ID,
    is_parasite_item,
    parasite_manager,
    get_parasite_level_config,
)
from special_items_common import PARASITE_CATALOG_ID, ensure_special_items_schema

SHOP_COLOR = discord.Color.red()
from core import pirate
from ui.pirate import ASSETS as SHOP_ASSETS

CATEGORY_ECONOMY_ID = 1415779353345658971
CATEGORY_SPECIAL_ID = 1509622863756394696
BEGGAR_MAX_DEBT = 1_000_000


def _is_parasite_shop_item(item_id, name: str | None = None) -> bool:
    try:
        if int(item_id) == int(PARASITE_ITEM_ID):
            return True
    except (TypeError, ValueError):
        pass
    return is_parasite_item(item_id=item_id, name=name)


def _is_beggar_member(member: discord.abc.User | None, item_name: str = "") -> bool:
    if "Нищий" in item_name:
        return True
    if isinstance(member, discord.Member):
        return any("Нищий" in r.name for r in member.roles)
    return False


def _normalize_button_emoji(symbol: str | None):
    if not symbol:
        return None
    s = symbol.strip()
    if s.startswith("<") and s.endswith(">"):
        try:
            return discord.PartialEmoji.from_str(s)
        except Exception:
            return None
    if ":" in s and not s.startswith("<"):
        parts = s.strip(":").split(":")
        if len(parts) == 2 and parts[1].isdigit():
            return discord.PartialEmoji(name=parts[0], id=int(parts[1]))
        return None
    return s


async def _ensure_shop_owner(interaction: discord.Interaction, owner_id: int | None) -> bool:
    if owner_id is not None and interaction.user.id != owner_id:
        await interaction.response.send_message(
            "❌ Это меню магазина открыл другой игрок! Вызовите `/shop`, чтобы открыть своё.",
            ephemeral=True
        )
        return False
    return True


_SPEC_ICONS = {"luck": "🍀", "risk": "🎲", "curse": "💀", "clock": "⏳"}
_SPEC_ICONS.update(getattr(specs, "ICONS", {}))


# =====================================================
# МОДАЛКИ ДЛЯ СОЗДАНИЯ И РЕДАКТИРОВАНИЯ ПРЕДМЕТОВ
# =====================================================
class AddRoleModal(discord.ui.Modal, title="Добавить роль в магазин"):
    item_name = discord.ui.TextInput(label="Название", placeholder="Например: Роль VIP", max_length=50)
    item_price = discord.ui.TextInput(label="Цена", placeholder="Например: 1000", max_length=10)
    item_role = discord.ui.TextInput(label="ID роли", placeholder="ID роли на сервере", max_length=20)
    item_multiplier = discord.ui.TextInput(label="Множитель (необязательно)", placeholder="Например: 110 (x1.10)", required=False, max_length=10)
    item_message = discord.ui.TextInput(label="Описание (необязательно)", placeholder="Что дает роль?", required=False, style=discord.TextStyle.paragraph, max_length=1000)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            price = int(self.item_price.value)
            role_id = int(self.item_role.value)
            multiplier = int(self.item_multiplier.value) if self.item_multiplier.value else None
        except ValueError:
            await interaction.response.send_message("❌ Цена, ID роли и Множитель должны быть числами!", ephemeral=True)
            return

        message = self.item_message.value.strip() or None

        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            try:
                await db.execute(
                    "INSERT INTO shop_items (name, price, role_id, message) VALUES (?, ?, ?, ?)",
                    (self.item_name.value, price, role_id, message)
                )
                if multiplier:
                    await db.execute(
                        "INSERT INTO role_multipliers (role_id, multiplier) VALUES (?, ?) ON CONFLICT(role_id) DO UPDATE SET multiplier = ?",
                        (role_id, multiplier, multiplier)
                    )

                async with db.execute("SELECT id FROM shop_items WHERE name = ?", (self.item_name.value,)) as cursor:
                    new_id = (await cursor.fetchone())[0]

                await db.commit()
                await interaction.response.send_message(f"✅ Роль **{self.item_name.value}** добавлена! (ID: {new_id})", ephemeral=True)
            except aiosqlite.IntegrityError:
                await interaction.response.send_message("❌ Предмет с таким названием уже существует!", ephemeral=True)


class AddProtectedRoleModal(discord.ui.Modal, title="Добавить ЗАЩИЩЕННУЮ роль"):
    item_name = discord.ui.TextInput(label="Название", placeholder="Например: Личный сейф", max_length=50)
    item_price = discord.ui.TextInput(label="Цена", placeholder="Например: 50000", max_length=10)
    item_role = discord.ui.TextInput(label="ID роли", placeholder="ID роли на сервере", max_length=20)
    item_message = discord.ui.TextInput(label="Описание (необязательно)", placeholder="Эта роль защищает от ограблений!", required=False, style=discord.TextStyle.paragraph, max_length=1000)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            price = int(self.item_price.value)
            role_id = int(self.item_role.value)
        except ValueError:
            await interaction.response.send_message("❌ Цена и ID роли должны быть числами!", ephemeral=True)
            return

        message = self.item_message.value.strip() or None

        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            try:
                await db.execute(
                    "INSERT INTO shop_items (name, price, role_id, message, is_protected) VALUES (?, ?, ?, ?, 1)",
                    (self.item_name.value, price, role_id, message)
                )

                async with db.execute("SELECT id FROM shop_items WHERE name = ?", (self.item_name.value,)) as cursor:
                    new_id = (await cursor.fetchone())[0]

                await db.commit()
                await interaction.response.send_message(f"✅ Защищенная роль **{self.item_name.value}** добавлена! (ID: {new_id})", ephemeral=True)
            except aiosqlite.IntegrityError:
                await interaction.response.send_message("❌ Предмет с таким названием уже существует!", ephemeral=True)


class AddMoneyModal(discord.ui.Modal, title="Добавить предмет с деньгами"):
    item_name = discord.ui.TextInput(label="Название", placeholder="Например: Мешок монет", max_length=50)
    item_price = discord.ui.TextInput(label="Цена", placeholder="Например: 1000", max_length=10)
    item_balance = discord.ui.TextInput(label="Кол-во монет (может быть -)", placeholder="Например: 2500 или -500", max_length=10)
    item_message = discord.ui.TextInput(label="Описание (необязательно)", placeholder="Что это за предмет?", required=False, style=discord.TextStyle.paragraph, max_length=1000)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            price = int(self.item_price.value)
            add_balance = int(self.item_balance.value)
        except ValueError:
            await interaction.response.send_message("❌ Цена и количество монет должны быть числами!", ephemeral=True)
            return

        message = self.item_message.value.strip() or None

        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            try:
                await db.execute(
                    "INSERT INTO shop_items (name, price, add_balance, message) VALUES (?, ?, ?, ?)",
                    (self.item_name.value, price, add_balance, message)
                )

                async with db.execute("SELECT id FROM shop_items WHERE name = ?", (self.item_name.value,)) as cursor:
                    new_id = (await cursor.fetchone())[0]

                await db.commit()
                await interaction.response.send_message(f"✅ Предмет **{self.item_name.value}** добавлен! (ID: {new_id})", ephemeral=True)
            except aiosqlite.IntegrityError:
                await interaction.response.send_message("❌ Предмет с таким названием уже существует!", ephemeral=True)


class AddTextModal(discord.ui.Modal, title="Добавить текстовый предмет"):
    item_name = discord.ui.TextInput(label="Название", placeholder="Например: 🧪 Эликсир удачи", max_length=50)
    item_price = discord.ui.TextInput(label="Цена", placeholder="Например: 25000", max_length=10)
    item_description = discord.ui.TextInput(label="Описание для магазина", placeholder="Что делает этот предмет? (видно в магазине)", required=False, style=discord.TextStyle.short, max_length=200)
    item_message = discord.ui.TextInput(label="Текст при активации", placeholder="Вы выпили эликсир... (видно при /use)", style=discord.TextStyle.paragraph, max_length=1000)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            price = int(self.item_price.value)
        except ValueError:
            await interaction.response.send_message("❌ Цена должна быть числом!", ephemeral=True)
            return

        final_message = self.item_description.value.strip() or self.item_message.value.strip()

        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            try:
                await db.execute(
                    "INSERT INTO shop_items (name, price, message) VALUES (?, ?, ?)",
                    (self.item_name.value, price, final_message)
                )

                async with db.execute("SELECT id FROM shop_items WHERE name = ?", (self.item_name.value,)) as cursor:
                    new_id = (await cursor.fetchone())[0]

                await db.commit()
                await interaction.response.send_message(f"✅ Предмет **{self.item_name.value}** добавлен! (ID: {new_id})", ephemeral=True)
            except aiosqlite.IntegrityError:
                await interaction.response.send_message("❌ Предмет с таким названием уже существует!", ephemeral=True)


class AddLimitItemModal(discord.ui.Modal, title="Добавить лимитированный товар"):
    item_name = discord.ui.TextInput(label="Название", placeholder="Например: Легендарный сундук", max_length=50)
    item_price = discord.ui.TextInput(label="Цена", placeholder="1000", max_length=10)
    item_stock = discord.ui.TextInput(label="Количество (шт.)", placeholder="5 (оставь пустым, если безлимит)", required=False, max_length=5)
    item_date = discord.ui.TextInput(label="Дата окончания (ДД.ММ.ГГГГ ЧЧ:ММ)", placeholder="31.12.2026 23:59 (или пусто)", required=False, max_length=20)
    item_role = discord.ui.TextInput(label="ID роли (если выдает роль)", placeholder="Оставь пустым, если просто предмет", required=False, max_length=20)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            price = int(self.item_price.value)
        except ValueError:
            await interaction.response.send_message("❌ Цена должна быть числом!", ephemeral=True)
            return

        stock = None
        if self.item_stock.value:
            try:
                stock = int(self.item_stock.value)
            except ValueError:
                await interaction.response.send_message("❌ Количество должно быть числом!", ephemeral=True)
                return

        expires_at = None
        if self.item_date.value:
            try:
                dt = datetime.strptime(self.item_date.value.strip(), "%d.%m.%Y %H:%M")
                expires_at = dt.timestamp()
                if expires_at < time.time():
                    await interaction.response.send_message("❌ Эта дата уже прошла! Укажи будущую.", ephemeral=True)
                    return
            except ValueError:
                await interaction.response.send_message("❌ Неверный формат даты! Пиши так: `31.12.2026 23:59`", ephemeral=True)
                return

        if stock is None and expires_at is None:
            await interaction.response.send_message("❌ Ты должен указать хотя бы количество ИЛИ дату!", ephemeral=True)
            return

        role_id = int(self.item_role.value) if self.item_role.value else None

        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            try:
                await db.execute(
                    "INSERT INTO shop_items (name, price, stock, expires_at, role_id) VALUES (?, ?, ?, ?, ?)",
                    (self.item_name.value, price, stock, expires_at, role_id)
                )

                async with db.execute("SELECT id FROM shop_items WHERE name = ?", (self.item_name.value,)) as cursor:
                    new_id = (await cursor.fetchone())[0]

                await db.commit()

                msg = f"✅ Товар **{self.item_name.value}** добавлен! (ID: {new_id})"
                if expires_at:
                    dt_str = datetime.fromtimestamp(expires_at).strftime("%d.%m.%Y %H:%M")
                    msg += f"\n⏳ Исчезнет: **{dt_str}**"

                await interaction.response.send_message(msg, ephemeral=True)
            except aiosqlite.IntegrityError:
                await interaction.response.send_message("❌ Предмет с таким названием уже существует!", ephemeral=True)


class EditItemModal(discord.ui.Modal, title="Редактировать предмет по ID"):
    item_id = discord.ui.TextInput(label="ID предмета", placeholder="Введите ID из списка", max_length=10)
    item_name = discord.ui.TextInput(label="Новое название", placeholder="Оставь пустым, чтобы не менять", required=False, max_length=50)
    item_price = discord.ui.TextInput(label="Новая цена", placeholder="Оставь пустым, чтобы не менять", required=False, max_length=10)
    item_stock = discord.ui.TextInput(label="Количество", placeholder="Число или 'бесконечно'", required=False, max_length=10)
    item_role = discord.ui.TextInput(label="ID роли (если выдает)", placeholder="Оставь пустым, если не нужно", required=False, max_length=20)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            item_id = int(self.item_id.value)
        except ValueError:
            await interaction.response.send_message("❌ ID должен быть числом!", ephemeral=True)
            return

        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            async with db.execute("SELECT name FROM shop_items WHERE id = ?", (item_id,)) as cursor:
                if not await cursor.fetchone():
                    await interaction.response.send_message("❌ Предмет с таким ID не найден!", ephemeral=True)
                    return

            updates = []
            params = []

            if self.item_name.value:
                updates.append("name = ?")
                params.append(self.item_name.value)
            if self.item_price.value:
                updates.append("price = ?")
                params.append(int(self.item_price.value))
            if self.item_stock.value:
                if self.item_stock.value.lower() in ("бесконечно", "inf", "none"):
                    updates.append("stock = NULL")
                else:
                    updates.append("stock = ?")
                    params.append(int(self.item_stock.value))
            if self.item_role.value:
                updates.append("role_id = ?")
                params.append(int(self.item_role.value))

            if updates:
                params.append(item_id)
                query = f"UPDATE shop_items SET {', '.join(updates)} WHERE id = ?"
                await db.execute(query, params)
                await db.commit()
                await interaction.response.send_message(f"✅ Предмет с ID {item_id} успешно обновлен!", ephemeral=True)
            else:
                await interaction.response.send_message("❌ Ты ничего не изменил.", ephemeral=True)


class DeleteItemModal(discord.ui.Modal, title="Удалить предмет"):
    item_id = discord.ui.TextInput(label="ID предмета", placeholder="Введите ID из списка", max_length=10)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            i_id = int(self.item_id.value)
        except ValueError:
            await interaction.response.send_message("❌ ID должен быть числом!", ephemeral=True)
            return

        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            async with db.execute("SELECT name FROM shop_items WHERE id = ?", (i_id,)) as cursor:
                row = await cursor.fetchone()
                if not row:
                    await interaction.response.send_message("❌ Предмет с таким ID не найден!", ephemeral=True)
                    return

                item_name = row[0]

            await db.execute("DELETE FROM shop_items WHERE id = ?", (i_id,))
            await db.execute("DELETE FROM inventory WHERE item_id = ?", (i_id,))
            await db.commit()

        await interaction.response.send_message(f"✅ Предмет **{item_name}** (ID: {i_id}) успешно удален из магазина и инвентарей!", ephemeral=True)


# =====================================================
# КНОПКА ПОКУПКИ
# =====================================================
def daily_item(item_id, name, role_id):
    return (not isinstance(item_id, str) and not role_id
            and not _is_parasite_shop_item(item_id, name)
            and bool(re.search(r"(?<!\w)предмет\s*:", tagged(name, role_id), re.I)))


def token_icon(guild):
    return next((e for e in getattr(guild, "emojis", ()) if e.name == "alatea_token"
                 and e.animated and e.is_usable()), "🪙")


class ItemBuyButton(discord.ui.Button):
    def __init__(self, item_data, symbol, stock, expires_at, user_balance=0, bank_balance=0, is_beggar=False, owner_id=None, offer=None, icon="🪙"):
        item_id, name, price, role_id, add_balance, message, _, _ = item_data

        is_expired = bool(expires_at and time.time() > expires_at)
        is_out_of_stock = bool(stock is not None and stock <= 0)

        bal = user_balance or 0
        bank = bank_balance or 0
        p = price or 0
        if "Нищий" in name:
            can_afford = bal >= p
        elif is_beggar:
            can_afford = (bal + bank + BEGGAR_MAX_DEBT) >= p
        else:
            can_afford = bal >= p

        self.offer = offer
        self.daily = daily_item(item_id, name, role_id)
        self.free = bool(offer and offer.key(item_id, self.daily) not in offer.claimed and (add_balance or 0) <= 0)
        if self.free:
            can_afford = True
        is_disabled = is_expired or is_out_of_stock or (not can_afford)
        style = discord.ButtonStyle.secondary if is_disabled else discord.ButtonStyle.success
        btn_emoji = _normalize_button_emoji(symbol)

        super().__init__(
            style=discord.ButtonStyle.secondary if self.free else style,
            label="Забрать" if self.free else f"{p:,}",
            emoji=icon if self.free else btn_emoji,


            disabled=is_disabled,
            custom_id=f"shop_buy_{item_id}_{owner_id or 'any'}_{uuid.uuid4().hex[:8]}"
        )
        self.item_data = (item_id, name, price, role_id, add_balance, message)
        self.symbol = symbol
        self.stock = stock
        self.expires_at = expires_at
        self.owner_id = owner_id

    async def callback(self, interaction: discord.Interaction):
        owner_id = getattr(self.view, "owner_id", self.owner_id)
        if not await _ensure_shop_owner(interaction, owner_id):
            return

        if self.expires_at and time.time() > self.expires_at:
            await interaction.response.send_message("❌ Время действия этого товара истекло!", ephemeral=True)
            return

        if self.stock is not None and self.stock <= 0:
            await interaction.response.send_message("❌ Этот товар уже распродан!", ephemeral=True)
            return

        item_id, name, price, role_id, add_balance, message = self.item_data

        if interaction.guild is None:
            await interaction.response.send_message("❌ Покупки доступны только на сервере.", ephemeral=True)
            return

        is_beggar = _is_beggar_member(interaction.user, name)
        bought_parasite = _is_parasite_shop_item(item_id=item_id, name=name)

        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT, isolation_level=None) as db:
            if bought_parasite:
                await parasite_manager.ensure_schema(db)
                await ensure_special_items_schema(db)

            await db.execute("BEGIN IMMEDIATE")
            try:
                current = await db.execute_fetchall(
                    "SELECT name,price,role_id,add_balance,stock,expires_at FROM shop_items WHERE id=?", (item_id,))
                if (not current or current[0][:4] != (name,price,role_id,add_balance)
                        or (current[0][4] is not None and current[0][4]<=0)
                        or (current[0][5] and current[0][5]<=time.time())):
                    await db.rollback()
                    await interaction.response.send_message("Товар изменился или закончился. Обновите магазин.", ephemeral=True)
                    return
                if "Нищий" in name and await specs.active(db,interaction.user.id)=="curse":
                    await db.rollback()
                    return await interaction.response.send_message("Сначала завершите испытание Проклятого.",ephemeral=True)
                try:
                    offer = await pirate.check_quote(db, interaction, self.offer, item_id if self.free else None, daily=self.daily)
                except ValueError as exc:
                    await db.rollback()
                    return await interaction.response.send_message(str(exc), ephemeral=True)
                if self.free:
                    price = 0
                stock = current[0][4]
                async with db.execute(
                    "SELECT COALESCE(balance, 0), COALESCE(bank_balance, 0), COALESCE(parasite_earned, 0) FROM users WHERE user_id = ?",
                    (interaction.user.id,)
                ) as cursor:
                    row = await cursor.fetchone()

                if row is None:
                    await db.execute("ROLLBACK")
                    await interaction.response.send_message("❌ Аккаунт не найден.", ephemeral=True)
                    return

                balance, bank_balance, parasite_earned = int(row[0] or 0), int(row[1] or 0), int(row[2] or 0)

                if price and (not is_beggar or "Нищий" in name) and balance < price:
                    await db.execute("ROLLBACK")
                    await interaction.response.send_message(f"❌ Недостаточно средств! Нужно: **{price:,}** {self.symbol}", ephemeral=True)
                    return

                if price and is_beggar and (balance + bank_balance + BEGGAR_MAX_DEBT) < price:
                    await db.execute("ROLLBACK")
                    await interaction.response.send_message(
                        f"❌ Превышен лимит долга в банке (**-{BEGGAR_MAX_DEBT:,}** {self.symbol})!",
                        ephemeral=True
                    )
                    return

                role = None
                if role_id:
                    role = interaction.guild.get_role(role_id)
                    if not role:
                        await db.rollback()
                        return await interaction.response.send_message("Роль больше не существует. Покупка отменена.", ephemeral=True)
                    if role and role not in interaction.user.roles:
                        try:
                            await interaction.user.add_roles(role)
                        except discord.Forbidden:
                            await db.execute("ROLLBACK")
                            await interaction.response.send_message("❌ Бот не может выдать эту роль.", ephemeral=True)
                            return
                    elif role and role in interaction.user.roles:
                        await db.execute("ROLLBACK")
                        await interaction.response.send_message("❌ У вас уже есть эта роль!", ephemeral=True)
                        return

                parasite_role = None
                if bought_parasite:
                    parasite_role = interaction.guild.get_role(PARASITE_ROLE_ID)
                    if parasite_role and parasite_role not in interaction.user.roles:
                        try:
                            await interaction.user.add_roles(parasite_role, reason="Покупка предмета Паразит")
                        except discord.Forbidden:
                            await db.execute("ROLLBACK")
                            await interaction.response.send_message("❌ Бот не может выдать роль Паразита.", ephemeral=True)
                            return
                    await parasite_manager.mark_owner_ready(db, interaction.user.id)
                    par_level = int(get_parasite_level_config(parasite_earned)["level"])
                    await db.execute(
                        """
                        INSERT INTO user_special_items (user_id, item_id, level)
                        VALUES (?, ?, ?)
                        ON CONFLICT(user_id, item_id) DO UPDATE SET level = excluded.level
                        """,
                        (interaction.user.id, PARASITE_CATALOG_ID, par_level),
                    )

                if "Нищий" in name:
                    category_role = interaction.guild.get_role(CATEGORY_SPECIAL_ID)
                elif role_id:
                    category_role = interaction.guild.get_role(CATEGORY_ECONOMY_ID)
                else:
                    category_role = None

                if category_role and category_role not in interaction.user.roles:
                    try:
                        await interaction.user.add_roles(category_role)
                    except discord.Forbidden:
                        pass

                # Consumables apply their monetary effect in /use, not twice.
                immediate = (add_balance or 0) if role_id or bought_parasite or "эликсир" in name.lower() else 0
                if "Нищий" in name:
                    new_balance = max(0, balance - price + immediate)
                    new_bank = bank_balance - BEGGAR_MAX_DEBT
                elif self.free:
                    new_balance, new_bank = balance + immediate, bank_balance
                elif is_beggar:
                    if balance >= price:
                        new_balance = balance - price + immediate
                        new_bank = bank_balance
                    else:
                        deficit = price - balance
                        new_balance = max(0, immediate)
                        new_bank = bank_balance - deficit
                else:
                    new_balance = balance - price + immediate
                    new_bank = bank_balance

                await db.execute(
                    "UPDATE users SET eco_source='shop',balance = ?, bank_balance = ? WHERE user_id = ?",
                    (new_balance, new_bank, interaction.user.id)
                )

                new_stock = stock
                if stock is not None:
                    new_stock = stock - 1
                    await db.execute("UPDATE shop_items SET stock = ? WHERE id = ?", (new_stock, item_id))

                if not role_id and not bought_parasite:
                    await db.execute("INSERT INTO inventory (user_id,item_id,pirate_token) VALUES (?,?,?)",
                                     (interaction.user.id, item_id, offer.token if self.free else None))

                if not self.free:
                    await advance(db, interaction.user.id, "shop_spend", price, member=interaction.user,
                                  unique={"shop_unique_buy":item_id})

                await db.execute("COMMIT")
            except Exception:
                await db.execute("ROLLBACK")
                raise

        embed = discord.Embed(
            title="🪙 Получено по жетону" if self.free else "✅ Успешная покупка!",
            description=(f"**{tagged(name,role_id)}** · бесплатно" if self.free else
                         f"Вы приобрели **{tagged(name,role_id)}** за **{price:,}** {self.symbol}."),
            color=0xFFBF32 if self.free else discord.Color.green()


        )

        if "Нищий" in name:
            embed.add_field(
                name="⚠️ Внимание!",
                value=f"Вы стали **Нищим**! Долг в банке вырос на 1 000 000 {self.symbol}. Работать можно каждую минуту. За 15 и 30 смен, а также за 2 ежедневных квеста вы получаете до 6 000 {self.symbol}. Предел премий за сезон - 900 000 {self.symbol}. Как только сумма в кошельке и банке достигнет нуля, премии и золотые смены отключатся до вайпа. Дальше каждая смена приносит 125 {self.symbol}.",
                inline=False
            )

        if bought_parasite:
            role_txt = parasite_role.mention if parasite_role else f"ID `{PARASITE_ROLE_ID}`"
            embed.add_field(
                name="🦠 Паразит активирован",
                value=f"Роль {role_txt} выдана. Выберите цели и режим в `/items`.",
                inline=False
            )

        if message:
            embed.add_field(name="Информация", value=message, inline=False)
        if role:
            embed.add_field(name="Роль", value=role.mention, inline=False)
        if not role and not bought_parasite:
            embed.add_field(name="Инвентарь", value="Предмет добавлен в инвентарь. Используйте `/use`.", inline=False)
        embed.add_field(name="Карман", value=f"**{new_balance:,}** {self.symbol}", inline=True)
        embed.add_field(name="Банк", value=f"**{new_bank:,}** {self.symbol}", inline=True)

        updated_items = []
        for it in getattr(self.view, "items", []):
            if it[0] == item_id:
                updated_items.append((it[0], it[1], it[2], it[3], it[4], it[5], new_stock, it[7]))
            else:
                updated_items.append(it)

        refreshed_view = StoreView(
            updated_items or getattr(self.view, "items", []),
            self.symbol,
            user_balance=new_balance,
            bank_balance=new_bank,
            is_beggar=(is_beggar or ("Нищий" in name)),
            owner_id=owner_id,
            page=getattr(self.view, "page", 0),
            per_page=getattr(self.view, "per_page", 5),
            offer=offer,
            owned_specs=getattr(self.view, "owned_specs", ()),
            icon=getattr(self.view, "icon", "🪙"),
            banner=getattr(self.view, "banner", None),
        )

        try:
            await interaction.response.edit_message(view=refreshed_view)
            if self.view is not None:
                self.view.stop()
            refreshed_view.preview=interaction
        except discord.HTTPException:
            pass
        await interaction.followup.send(embed=embed, ephemeral=True)


# =====================================================
# ИНТЕРФЕЙС МАГАЗИНА
# =====================================================
def tagged(name,role_id=None):
    if re.search(r'(?<!\w)(предмет|услуга|роль)\s*:',name,re.I):
        return name
    prefix=re.match(r"^(?:(?:<a?:\w+:\d+>|:\w+:|[^\w\s])\s*)*",name).group()
    kind="Роль" if role_id else "Услуга" if re.search(r"егич на час|смена ника|переименован|смена имени|изменение цвета",name,re.I) else "Предмет"
    return f"{prefix}{kind}: {name[len(prefix):]}"


class SpecBuyButton(discord.ui.Button):
    def __init__(self, key, shop):
        self.key, self.shop = key, shop
        price = specs.CAT[key][1]
        owned = key in shop.owned_specs
        self.free = bool(shop.offer and f"spec:{key}" not in shop.offer.claimed and not owned)
        super().__init__(label="Куплено" if owned else "Забрать" if self.free else f"{price:,}",
                         emoji=None if owned else shop.icon if self.free else _normalize_button_emoji(shop.symbol),
                         style=discord.ButtonStyle.secondary if self.free else discord.ButtonStyle.success,
                         disabled=owned or shop.is_beggar or (not self.free and shop.user_balance < price))




    async def callback(self, interaction):
        if not await _ensure_shop_owner(interaction, self.shop.owner_id):
            return
        name, price, _, desc = specs.CAT[self.key]
        await interaction.response.send_message(
            f"**{name}**\n{desc}\n\nГотовлю подтверждение покупки…", ephemeral=True)
        balance = self.shop.user_balance  # The transaction checks the live balance.
        if self.key == "curse":
            terms = ("**Отказаться нельзя все 30 дней.** Штрафы действуют даже в дни отсутствия "
                     "и могут увести баланс в минус. Участвовать можно раз за сезон, "
                     "если до вайпа осталось хотя бы 30 полных дней.")
        else:
            terms = "Покупка действует до вайпа. Сменить специализацию можно через 72 часа в `/items`."
        files = []
        try:
            from ui.spec_menu import preview_file
            preview = await asyncio.wait_for(preview_file(self.key, balance, self.free), timeout=6)
            if isinstance(preview, discord.File) and preview.fp.seek(0, 2) <= getattr(interaction.guild, "filesize_limit", 10_000_000):
                preview.reset()
                files.append(preview)
            elif isinstance(preview, discord.File):
                preview.close()
        except Exception:
            logging.getLogger(__name__).exception("Ошибка предпросмотра %s", self.key)
        if not files:
            terms = f"{desc}\n\n{terms}"
        question = f"Купить и активировать **{name}** за **{price:,}** {self.shop.symbol}?"
        if self.free:
            question = (f"Бесплатно начать испытание **{name}** прямо сейчас?" if self.key == "curse"
                        else f"Забрать **{name}** бесплатно? Включить можно позже в `/items`.")
        view = SpecPurchaseConfirm(interaction.user.id, self.key, self.shop, interaction.message, self.free)
        try:
            view.preview = await asyncio.wait_for(interaction.edit_original_response(
                content=f"{terms}\n\n{question}", attachments=files, view=view), timeout=12)
        except (discord.HTTPException, asyncio.TimeoutError):
            if not files:
                raise
            logging.getLogger(__name__).exception("Discord отклонил карточку %s", self.key)
            view.preview = await interaction.edit_original_response(
                content=f"{desc}\n\n{terms}\n\n{question}", attachments=[], view=view)


class ShopPanel:
    preview = None

    async def on_timeout(self):
        if self.preview is None:
            return
        try:
            if isinstance(self, discord.ui.LayoutView):
                self.clear_items()
                self.add_item(discord.ui.TextDisplay("Магазин закрыт. Откройте /shop заново."))
                await self.preview.edit_original_response(view=self, attachments=[])
            else:
                await self.preview.edit(content="Время подтверждения истекло. Откройте /shop заново.",
                                        attachments=[], view=None)
        except discord.HTTPException:
            logging.getLogger(__name__).debug("Не удалось закрыть старое меню", exc_info=True)

    async def on_error(self, interaction, error, item):
        logging.getLogger(__name__).error("Ошибка магазина %s, uid=%s", type(item).__name__,
                                          interaction.user.id, exc_info=error)
        text = "Не удалось обновить магазин. Проверьте покупки в /items и откройте /shop заново."
        if not interaction.response.is_done():
            await interaction.response.send_message(text, ephemeral=True)
        elif isinstance(self, discord.ui.LayoutView):
            await interaction.edit_original_response(content=text, attachments=[], view=None)
        else:
            await interaction.followup.send(text, ephemeral=True)


class SpecPurchaseConfirm(ShopPanel, discord.ui.View):
    def __init__(self, uid, key, shop, message, free=False):
        super().__init__(timeout=300)
        self.uid, self.key, self.shop, self.message = uid, key, shop, message
        self.free = free
        self.offer = shop.offer
        self.busy = False
        if free:
            self.confirm.label = "Начать испытание" if key == "curse" else "Забрать бесплатно"

    async def interaction_check(self, interaction):
        return await _ensure_shop_owner(interaction, self.uid)

    @discord.ui.button(label="Купить и активировать", style=discord.ButtonStyle.success)
    async def confirm(self, interaction, button):
        if self.busy:
            await interaction.response.defer()
            return
        self.busy = True
        await interaction.response.defer()
        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            await db.execute("BEGIN IMMEDIATE")
            try:
                offer = await pirate.check_quote(db, interaction, self.offer, f"spec:{self.key}" if self.free else None)
                await specs.choose(db, interaction.user, self.key, time.time(),
                                   0 if self.free else specs.CAT[self.key][1], gift=self.free)

                await db.commit()
            except ValueError as exc:
                await db.rollback()
                self.stop()
                await interaction.edit_original_response(content=str(exc), attachments=[], view=None)
                return
            balance, bank = await specs.row(db, "SELECT balance,bank_balance FROM users WHERE user_id=?", self.uid)
            owned = {key for key, in await db.execute_fetchall("SELECT kind FROM careers WHERE uid=?", (self.uid,))}
        self.stop()
        status = "получена бесплатно" if self.free and self.key != "curse" else "приобретена и активирована"
        self.shop.offer = offer
        await interaction.edit_original_response(
            content=f"✅ **{_SPEC_ICONS.get(self.key, '✨')} Специализация: {specs.CAT[self.key][0]}** {status}. Управление в `/items`.",
            attachments=[], view=None,
        )
        self.shop.user_balance, self.shop.bank_balance = balance, bank
        self.shop.owned_specs = owned
        if self.shop.is_finished():
            return
        self.shop.build_ui()
        try:
            await self.message.edit(view=self.shop)
        except discord.HTTPException:
            pass

    @discord.ui.button(label="Отмена", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction, button):
        if self.busy:
            return await interaction.response.defer()
        self.busy=True
        self.stop()
        await interaction.response.edit_message(content="Покупка отменена.", attachments=[], view=None)


class StoreView(ShopPanel, discord.ui.LayoutView):
    def __init__(self, items, symbol, user_balance=0, bank_balance=0, is_beggar=False, owner_id=None, page=0, per_page=5, owned_specs=(), offer=None, icon="🪙", banner=None):
        self.banner = banner
        super().__init__(timeout=600)
        self.offer = offer
        self.icon = icon
        self.owned_specs = set(owned_specs)
        self.items = [item for item in items if not isinstance(item[0], str)]
        self.items.extend((f"spec:{key}", f"{_SPEC_ICONS.get(key, '✨')} Специализация: {data[0]}", data[1], None, 0, data[3], None, None)
                          for key, data in specs.CAT.items())
        self.items.sort(key=lambda item: item[2])
        self.symbol = symbol
        self.user_balance = user_balance
        self.bank_balance = bank_balance
        self.is_beggar = is_beggar
        self.owner_id = owner_id
        self.page = page
        self.per_page = per_page
        self.max_pages = max(1, (len(self.items) + per_page - 1) // per_page)
        self.page = min(max(0, self.page), self.max_pages - 1)

        self.build_ui()

    def build_ui(self):
        self.clear_items()

        components = []
        if self.banner:
            components.append(discord.ui.MediaGallery(discord.MediaGalleryItem(media=f"attachment://{self.banner}")))
            components.append(discord.ui.Separator(visible=True))
        if self.offer:
            reset = "Обновление" if self.offer.day < 6 else "Конец действия"
            header = (f"## 🛒 Магазин\n{self.icon} День **{self.offer.day+1}/7** · {reset} <t:{int(self.offer.renews)}:R>\n"
                      "Каждый предмет бесплатен раз в сутки. Роли, услуги и специализации — один раз за жетон. "
                      "Кнопка с ценой списывает монеты.")
        else:
            header = ("## 🛒 Магазин\nСпециализация меняет правила заработка в боте. Роль Discord не выдаётся. "
                      "Активна только одна специализация. Управление в `/items`.\n"
                      "Нажмите на цену специализации, чтобы посмотреть условия и подтвердить покупку.")
        components.append(discord.ui.TextDisplay(header))




        components.append(discord.ui.Separator(visible=True))

        start_idx = self.page * self.per_page
        end_idx = start_idx + self.per_page
        page_items = self.items[start_idx:end_idx]

        for index, item in enumerate(page_items):
            item_id, name, price, role_id, add_balance, message, stock, expires_at = item

            spec_key = item_id.removeprefix("spec:") if isinstance(item_id, str) else None
            if spec_key:
                lines = [f"**{name}**", "Приобретено • управление в `/items`" if spec_key in self.owned_specs else f"Цена: **{price:,}** {self.symbol}"]
            else:
                lines = [f"**{tagged(name,role_id)}**", f"Цена: **{price:,}** {self.symbol}"]

            if self.offer and spec_key not in self.owned_specs:
                if self.offer.key(item_id, daily_item(item_id, name, role_id)) in self.offer.claimed:
                    lines[1] = f"✓ Получено · повторно **{price:,}** {self.symbol}"
                elif (add_balance or 0) <= 0:
                    lines[1] = f"🪙 **Бесплатно** · ~~{price:,}~~ {self.symbol}"
            if stock is not None:
                lines.append(f"📦 Осталось: **{stock}** шт.")
            if expires_at:
                remaining = int(expires_at - time.time())
                if remaining > 0:
                    lines.append(f"⏳ Время: **{remaining // 3600}ч {(remaining % 3600) // 60}м**")
                else:
                    lines.append("⏳ **Время вышло**")

            if "Нищий" in name:
                message="Долг 1 000 000. Смена раз в минуту. Премии до выхода в ноль. Бонусы специализаций приостанавливаются."
            if message:
                lines.append(message)

            effects = []

            if add_balance and add_balance > 0:
                effects.append(f"💰 Начисляет **{add_balance:,}** {self.symbol}.")
            elif add_balance and add_balance < 0:
                effects.append(f"💸 Забирает **{abs(add_balance):,}** {self.symbol}.")

            if effects:
                lines.extend(effects)

            card_text = "\n".join(lines)

            section = discord.ui.Section(
                discord.ui.TextDisplay(card_text),
                accessory=SpecBuyButton(spec_key, self) if spec_key else ItemBuyButton(
                    item,
                    self.symbol,
                    stock,
                    expires_at,
                    user_balance=self.user_balance,
                    bank_balance=self.bank_balance,
                    is_beggar=self.is_beggar,
                    offer=self.offer,
                    icon=self.icon,
                    owner_id=self.owner_id
                )
            )
            components.append(section)

            if index < len(page_items) - 1:
                components.append(discord.ui.Separator(visible=True))

        container = discord.ui.Container(*components, accent_colour=0xFFBF32 if self.offer else SHOP_COLOR)
        self.add_item(container)

        if self.max_pages > 1:
            nav_row = discord.ui.ActionRow()

            prev_btn = discord.ui.Button(style=discord.ButtonStyle.secondary, label="◀ Назад", disabled=(self.page == 0))
            prev_btn.callback = self.prev_page
            nav_row.add_item(prev_btn)

            next_btn = discord.ui.Button(style=discord.ButtonStyle.secondary, label="Вперед ▶", disabled=(self.page >= self.max_pages - 1))
            next_btn.callback = self.next_page
            nav_row.add_item(next_btn)

            self.add_item(nav_row)

    async def prev_page(self, interaction: discord.Interaction):
        if not await _ensure_shop_owner(interaction, self.owner_id):
            return
        self.page = max(0, self.page - 1)
        self.build_ui()
        await interaction.response.edit_message(view=self)

    async def next_page(self, interaction: discord.Interaction):
        if not await _ensure_shop_owner(interaction, self.owner_id):
            return
        self.page = min(self.max_pages - 1, self.page + 1)
        self.build_ui()
        await interaction.response.edit_message(view=self)


# =====================================================
# АДМИН-ПАНЕЛЬ
# =====================================================
class AdminView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=180)

    @discord.ui.button(label="Добавить РОЛЬ", style=discord.ButtonStyle.primary, emoji="🎭", row=0)
    async def add_role(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(AddRoleModal())

    @discord.ui.button(label="Добавить ДЕНЬГИ", style=discord.ButtonStyle.success, emoji="💰", row=0)
    async def add_money(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(AddMoneyModal())

    @discord.ui.button(label="Добавить ЗАЩИЩЕННУЮ роль", style=discord.ButtonStyle.success, emoji="🛡️", row=1)
    async def add_protected_role(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(AddProtectedRoleModal())

    @discord.ui.button(label="Добавить ТЕКСТ", style=discord.ButtonStyle.secondary, emoji="📝", row=1)
    async def add_text(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(AddTextModal())

    @discord.ui.button(label="Добавить ЛИМИТКУ", style=discord.ButtonStyle.success, emoji="📦", row=2)
    async def add_limit(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(AddLimitItemModal())

    @discord.ui.button(label="Редактировать по ID", style=discord.ButtonStyle.primary, emoji="✏️", row=2)
    async def edit_item(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(EditItemModal())

    @discord.ui.button(label="Список ID", style=discord.ButtonStyle.secondary, emoji="🔍", row=3)
    async def list_ids(self, interaction: discord.Interaction, button: discord.ui.Button):
        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            async with db.execute("SELECT id, name, price, is_key, is_protected,role_id FROM shop_items ORDER BY id") as cursor:
                items = await cursor.fetchall()

        if not items:
            await interaction.response.send_message("🛒 В магазине пока нет предметов.", ephemeral=True)
            return

        embed = discord.Embed(
            title="📋 Список предметов в магазине",
            description="Здесь ты можешь посмотреть ID предметов для кейсов или других нужд.",
            color=discord.Color.blue()
        )

        for item_id, name, price, is_key, is_protected, role_id in items:
            marks = ""
            if is_key:
                marks += "🔑 "
            if is_protected:
                marks += "🛡️ "

            embed.add_field(
                name=f"ID: {item_id}",
                value=f"{marks}**{tagged(name,role_id)}** (Цена: {price:,})",
                inline=True
            )

        await interaction.response.send_message(embed=embed, ephemeral=True)

    @discord.ui.button(label="Удалить предмет", style=discord.ButtonStyle.danger, emoji="🗑️", row=3)
    async def delete_item(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(DeleteItemModal())


# =====================================================
# COG
# =====================================================
class Shop(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="shop", description="Магазин предметов")
    async def shop(self, interaction: discord.Interaction):
        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            async with db.execute("PRAGMA table_info(shop_items)") as cursor:
                columns = [col[1] for col in await cursor.fetchall()]
                if "stock" not in columns:
                    await db.execute("ALTER TABLE shop_items ADD COLUMN stock INTEGER DEFAULT NULL")
                if "expires_at" not in columns:
                    await db.execute("ALTER TABLE shop_items ADD COLUMN expires_at REAL DEFAULT NULL")
                if "role_id" not in columns:
                    await db.execute("ALTER TABLE shop_items ADD COLUMN role_id INTEGER")
                if "add_balance" not in columns:
                    await db.execute("ALTER TABLE shop_items ADD COLUMN add_balance INTEGER")
                await db.commit()

            async with db.execute("SELECT currency_symbol FROM settings WHERE id = 1") as cursor:
                row = await cursor.fetchone()
                symbol = row[0] if row else "🪙"

            async with db.execute(
                "SELECT COALESCE(balance, 0), COALESCE(bank_balance, 0) FROM users WHERE user_id = ?",
                (interaction.user.id,)
            ) as cursor:
                u_row = await cursor.fetchone()
                user_balance = u_row[0] if u_row else 0
                bank_balance = u_row[1] if u_row else 0

            async with db.execute("SELECT id, name, price, role_id, add_balance, message, stock, expires_at FROM shop_items WHERE price > 0 ORDER BY price ASC") as cursor:
                items = await cursor.fetchall()
            owned_specs = {key for key, in await db.execute_fetchall("SELECT kind FROM careers WHERE uid=?", (interaction.user.id,))}
            offer = await pirate.active(db, getattr(interaction.guild, "id", None), interaction.user.id)

        is_beggar = _is_beggar_member(interaction.user)
        attachment = None
        for filename in (("gold.webp", "shop.webp") if offer else ("shop.webp",)):
            try:
                attachment = discord.File(SHOP_ASSETS / filename)
                break
            except OSError as exc:
                logging.getLogger(__name__).warning("Баннер магазина недоступен: %s", exc)
        try:
            view = StoreView(
                items,
                symbol,
                user_balance=user_balance,
                bank_balance=bank_balance,
                is_beggar=is_beggar,
                owner_id=interaction.user.id,
                offer=offer,
                banner=attachment.filename if attachment else None,
                owned_specs=owned_specs,
                icon=token_icon(interaction.guild) if offer else "🪙",
            )
            files = {"file": attachment} if attachment else {}
            await interaction.response.send_message(view=view, ephemeral=bool(offer), **files)
            view.preview = interaction
        finally:
            if attachment:
                attachment.close()

    @app_commands.command(name="shop_admin", description="Управление магазином")
    @app_commands.default_permissions(administrator=True)
    async def shop_admin(self, interaction: discord.Interaction):
        embed = discord.Embed(
            title="⚙️ Управление магазином",
            description="Выберите, что вы хотите добавить в магазин.",
            color=discord.Color.dark_gray()
        )
        await interaction.response.send_message(embed=embed, view=AdminView(), ephemeral=True)


async def setup(bot):
    await bot.add_cog(Shop(bot))
