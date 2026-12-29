import discord
from discord.ext import commands
from discord import app_commands
import aiosqlite
from core.config import DB_PATH, DB_TIMEOUT


# --- МОДАЛКА ДЛЯ СОЗДАНИЯ КЕЙСА ---
class AddCaseModal(discord.ui.Modal, title="Создать новый кейс"):
    name = discord.ui.TextInput(label="Название", placeholder="Например: Обычный кейс", max_length=50)
    price = discord.ui.TextInput(label="Цена (0, если бесплатный)", placeholder="Например: 5000", max_length=10)
    image_url = discord.ui.TextInput(label="Ссылка на картинку", required=False, max_length=200)
    req_key = discord.ui.TextInput(label="ID ключа (если нужен)", placeholder="Оставь пустым, если ключ не нужен", required=False, max_length=10)
    category = discord.ui.TextInput(label="Категория (base или special)", placeholder="base (Базовые) или special (Особые)", default="base", max_length=20)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            price = int(self.price.value)
            req_key_id = int(self.req_key.value) if self.req_key.value else None
            category = self.category.value.strip().lower()
            if category not in ["base", "special"]:
                category = "base"
        except ValueError:
            await interaction.response.send_message("❌ Проверь числа!", ephemeral=True)
            return

        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            try:
                created = await db.execute(
                    "INSERT INTO cases (name, price, image_url, req_key_id, category) VALUES (?, ?, ?, ?, ?)",
                    (self.name.value, price, self.image_url.value or None, req_key_id, category)
                )
                if req_key_id:
                    await db.execute("INSERT OR IGNORE INTO shop_items(name,price) VALUES (?,0)",
                                     (f"Кейс: {created.lastrowid}",))
                await db.commit()
                await interaction.response.send_message(f"✅ Кейс **{self.name.value}** создан в категории `{category}`!", ephemeral=True)
            except aiosqlite.IntegrityError:
                await interaction.response.send_message("❌ Кейс с таким названием уже есть!", ephemeral=True)
            except Exception as e:
                await interaction.response.send_message(f"❌ Ошибка БД: {e}", ephemeral=True)


# --- МОДАЛКА ДЛЯ СОЗДАНИЯ КЛЮЧА ---
class CreateKeyModal(discord.ui.Modal, title="Создать ключ"):
    name = discord.ui.TextInput(label="Название ключа", placeholder="Например: Золотой ключ", max_length=50)
    price = discord.ui.TextInput(label="Цена", placeholder="Например: 1000", max_length=10)
    image_url = discord.ui.TextInput(label="Ссылка на картинку", required=False, max_length=200)
    message = discord.ui.TextInput(label="Описание ключа", placeholder="Что открывает этот ключ?", required=False, style=discord.TextStyle.paragraph, max_length=500)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            price = int(self.price.value)
        except ValueError:
            await interaction.response.send_message("❌ Цена должна быть числом!", ephemeral=True)
            return

        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            try:
                await db.execute(
                    "INSERT INTO shop_items (name, price, image_url, is_key, message) VALUES (?, ?, ?, 1, ?)",
                    (self.name.value, price, self.image_url.value or None, self.message.value or None)
                )
                await db.commit()
                await interaction.response.send_message(f"✅ Ключ **{self.name.value}** создан!", ephemeral=True)
            except aiosqlite.IntegrityError:
                await interaction.response.send_message("❌ Предмет с таким названием уже есть!", ephemeral=True)
            except Exception as e:
                await interaction.response.send_message(f"❌ Ошибка БД: {e}", ephemeral=True)


# --- НАСТРОЙКИ ДЖЕКПОТА ---
class JackpotConfigModal(discord.ui.Modal, title="Настройки Джекпота"):
    chance = discord.ui.TextInput(label="Шанс джекпота (в %)", placeholder="1", max_length=3)
    min_amount = discord.ui.TextInput(label="Мин. сумма джекпота", placeholder="1000", max_length=10)
    role_id = discord.ui.TextInput(label="ID роли за джекпот (необязательно)", required=False, max_length=20)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            jp_chance = int(self.chance.value)
            jp_min = int(self.min_amount.value)
            jp_role = int(self.role_id.value) if self.role_id.value else None
        except ValueError:
            await interaction.response.send_message("❌ Проверь числа!", ephemeral=True)
            return

        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            await db.execute(
                "UPDATE settings SET jackpot_chance = ?, jackpot_min = ?, jackpot_role_id = ? WHERE id = 1",
                (jp_chance, jp_min, jp_role)
            )
            await db.commit()
        await interaction.response.send_message(f"✅ Шанс джекпота: {jp_chance}%, Мин. сумма: {jp_min}, Роль: {jp_role or 'Нет'}", ephemeral=True)


# --- НАСТРОЙКИ КЕЙСА ЗА АКТИВНОСТЬ ---
class ActiveCaseSettingsModal(discord.ui.Modal, title="Настройки кейса за активность"):
    chance = discord.ui.TextInput(label="Шанс за оплаченное сообщение (%)", placeholder="Например, 0.5", max_length=8)
    case_id = discord.ui.TextInput(label="ID кейса", placeholder="Кейс, который будет падать", max_length=10)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            chance_val = float(self.chance.value.replace(",", "."))
            c_id = int(self.case_id.value) if self.case_id.value else None
        except ValueError:
            await interaction.response.send_message("❌ Проверь числа!", ephemeral=True)
            return

        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            if not 0 <= chance_val <= 100 or (chance_val and not await db.execute_fetchall(
                    "SELECT 1 FROM cases c JOIN shop_items s ON s.id=c.req_key_id WHERE c.id=? AND s.is_key=1 AND EXISTS(SELECT 1 FROM case_items WHERE case_id=c.id AND weight>0)", (c_id,))):
                await interaction.response.send_message("Укажите шанс от 0 до 100% и ID кейса, у которого есть ключ и призы.", ephemeral=True)
                return
            await db.execute("UPDATE settings SET chat_case_chance = ?, chat_case_id = ? WHERE id = 1", (chance_val, c_id))
            await db.commit()
        cog=interaction.client.get_cog("Economy")
        if cog:cog.chat_refresh=0
        await interaction.response.send_message(f"✅ Шанс: {chance_val}%, ID кейса: {c_id}", ephemeral=True)


# --- МОДАЛКА ОПИСАНИЯ КЕЙСА ---
class EditCaseDescriptionModal(discord.ui.Modal):
    def __init__(self, case_id, case_name, current_desc=""):
        super().__init__(title=f"Описание: {case_name}"[:45])
        self.case_id = case_id
        self.case_name = case_name

        self.description_input = discord.ui.TextInput(
            label="Описание в магазине (пусто - убрать)",
            placeholder="Например: Кейс с редкими предметами и бустами...",
            default=current_desc or "",
            required=False,
            style=discord.TextStyle.paragraph,
            max_length=300
        )
        self.add_item(self.description_input)

    async def on_submit(self, interaction: discord.Interaction):
        new_desc = self.description_input.value.strip() or None

        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            async with db.execute("PRAGMA table_info(cases)") as cursor:
                cols = [c[1] for c in await cursor.fetchall()]
                if "description" not in cols:
                    await db.execute("ALTER TABLE cases ADD COLUMN description TEXT")

            await db.execute("UPDATE cases SET description = ? WHERE id = ?", (new_desc, self.case_id))
            await db.commit()

        if new_desc:
            await interaction.response.send_message(f"✅ Описание для кейса **{self.case_name}** обновлено!", ephemeral=True)
        else:
            await interaction.response.send_message(f"✅ Описание для кейса **{self.case_name}** удалено!", ephemeral=True)


# --- СЕЛЕКТОРЫ ---
class SelectCaseForReward(discord.ui.Select):
    def __init__(self, cases, reward_type, parent_view=None):
        self.cases_data = cases
        self.reward_type = reward_type
        self.parent_view = parent_view

        options = [
            discord.SelectOption(label=f"{name}"[:100], value=str(case_id), description=f"ID: {case_id} | Цена: {price:,}")
            for case_id, name, price in cases[:25]
        ]
        super().__init__(placeholder="Выберите кейс...", min_values=1, max_values=1, options=options)

    async def callback(self, interaction: discord.Interaction):
        case_id = int(self.values[0])
        case_name = next((c[1] for c in self.cases_data if c[0] == case_id), "Неизвестно")

        if self.reward_type == "money":
            await interaction.response.send_modal(AddMoneyRewardModal(case_id, case_name))
        elif self.reward_type == "role":
            await interaction.response.send_modal(AddRoleRewardModal(case_id, case_name))
        elif self.reward_type == "buff":
            await interaction.response.send_modal(AddBuffRewardModal(case_id, case_name))
        elif self.reward_type == "description":
            async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
                async with db.execute("PRAGMA table_info(cases)") as cursor:
                    cols = [c[1] for c in await cursor.fetchall()]
                    if "description" not in cols:
                        await db.execute("ALTER TABLE cases ADD COLUMN description TEXT")
                        await db.commit()
                async with db.execute("SELECT description FROM cases WHERE id = ?", (case_id,)) as cursor:
                    row = await cursor.fetchone()
                    current_desc = row[0] if row else ""
            await interaction.response.send_modal(EditCaseDescriptionModal(case_id, case_name, current_desc))
        elif self.reward_type == "item":
            selected = getattr(self.parent_view, "selected_shop_item", None)
            if not selected:
                await interaction.response.send_message("❌ Сначала выбери предмет из верхнего списка!", ephemeral=True)
                return
            shop_item_id, shop_item_name = selected
            await interaction.response.send_modal(AddShopItemRewardModal(case_id, case_name, shop_item_id, shop_item_name))


class SelectShopItemForCase(discord.ui.Select):
    def __init__(self, shop_items, parent_view):
        self.shop_items_data = shop_items
        self.parent_view = parent_view

        options = [
            discord.SelectOption(
                label=f"{name}"[:100],
                value=str(item_id),
                description=f"ID: {item_id} | Цена: {price:,}"
            )
            for item_id, name, price in shop_items[:25]
        ]
        super().__init__(placeholder="1. Выберите предмет из магазина...", min_values=1, max_values=1, options=options)

    async def callback(self, interaction: discord.Interaction):
        item_id = int(self.values[0])
        item_name = next((i[1] for i in self.shop_items_data if i[0] == item_id), "Предмет")
        self.parent_view.selected_shop_item = (item_id, item_name)
        await interaction.response.defer()


class SelectCaseView(discord.ui.View):
    def __init__(self, cases, reward_type):
        super().__init__(timeout=180)
        self.add_item(SelectCaseForReward(cases, reward_type))


class AddShopItemRewardView(discord.ui.View):
    def __init__(self, cases, shop_items):
        super().__init__(timeout=180)
        self.selected_shop_item = None
        self.add_item(SelectShopItemForCase(shop_items, self))
        self.add_item(SelectCaseForReward(cases, "item", parent_view=self))


# --- МОДАЛКИ НАГРАД ---
class AddMoneyRewardModal(discord.ui.Modal, title="Добавить ДЕНЬГИ"):
    def __init__(self, case_id, case_name):
        super().__init__()
        self.case_id = case_id
        self.min_amt = discord.ui.TextInput(label="Мин. сумма", placeholder="1000", max_length=10)
        self.max_amt = discord.ui.TextInput(label="Макс. сумма", placeholder="5000", max_length=10)
        self.weight = discord.ui.TextInput(label="Шанс (%)", placeholder="80", max_length=3)
        self.add_item(self.min_amt)
        self.add_item(self.max_amt)
        self.add_item(self.weight)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            c_min, c_max, c_weight = int(self.min_amt.value), int(self.max_amt.value), int(self.weight.value)
            if not 0 <= c_min <= c_max:
                raise ValueError
        except ValueError:
            await interaction.response.send_message("❌ Числа!", ephemeral=True)
            return
        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            async with db.execute("SELECT SUM(weight) FROM case_items WHERE case_id = ?", (self.case_id,)) as cursor:
                curr = (await cursor.fetchone())[0] or 0
            if c_weight <= 0 or curr + c_weight > 100:
                await interaction.response.send_message(f"❌ Занято {curr}%", ephemeral=True)
                return
            await db.execute(
                "INSERT INTO case_items (case_id, item_type, amount_min, amount_max, weight) VALUES (?, 'money', ?, ?, ?)",
                (self.case_id, c_min, c_max, c_weight)
            )
            await db.commit()
        await interaction.response.send_message("✅ Добавлено!", ephemeral=True)


class AddRoleRewardModal(discord.ui.Modal, title="Добавить РОЛЬ"):
    def __init__(self, case_id, case_name):
        super().__init__()
        self.case_id = case_id
        self.role_id = discord.ui.TextInput(label="ID роли", placeholder="123456789", max_length=20)
        self.weight = discord.ui.TextInput(label="Шанс (%)", placeholder="15", max_length=3)
        self.add_item(self.role_id)
        self.add_item(self.weight)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            r_id, c_weight = int(self.role_id.value), int(self.weight.value)
        except ValueError:
            await interaction.response.send_message("❌ Числа!", ephemeral=True)
            return
        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            async with db.execute("SELECT SUM(weight) FROM case_items WHERE case_id = ?", (self.case_id,)) as cursor:
                curr = (await cursor.fetchone())[0] or 0
            if c_weight <= 0 or curr + c_weight > 100:
                await interaction.response.send_message(f"❌ Занято {curr}%", ephemeral=True)
                return
            await db.execute(
                "INSERT INTO case_items (case_id, item_type, role_id, weight) VALUES (?, 'role', ?, ?)",
                (self.case_id, r_id, c_weight)
            )
            await db.commit()
        await interaction.response.send_message("✅ Добавлено!", ephemeral=True)


class AddBuffRewardModal(discord.ui.Modal, title="Добавить БАФФ"):
    def __init__(self, case_id, case_name):
        super().__init__()
        self.case_id = case_id
        self.buff_type = discord.ui.TextInput(label="Тип (multiplier/reset_kd)", placeholder="multiplier", max_length=20)
        self.min_amt = discord.ui.TextInput(label="Мин. (для множителя)", placeholder="150", required=False, max_length=10)
        self.max_amt = discord.ui.TextInput(label="Макс. (для множителя)", placeholder="200", required=False, max_length=10)
        self.weight = discord.ui.TextInput(label="Шанс (%)", placeholder="5", max_length=3)
        self.add_item(self.buff_type)
        self.add_item(self.min_amt)
        self.add_item(self.max_amt)
        self.add_item(self.weight)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            c_min = int(self.min_amt.value) if self.min_amt.value else 0
            c_max = int(self.max_amt.value) if self.max_amt.value else c_min
            if self.buff_type.value.lower() not in ("multiplier", "reset_kd"):
                raise ValueError
            if self.buff_type.value.lower() == "multiplier" and not 100 <= c_min <= c_max:
                raise ValueError
            c_weight = int(self.weight.value)
        except ValueError:
            await interaction.response.send_message("❌ Числа!", ephemeral=True)
            return
        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            async with db.execute("SELECT SUM(weight) FROM case_items WHERE case_id = ?", (self.case_id,)) as cursor:
                curr = (await cursor.fetchone())[0] or 0
            if c_weight <= 0 or curr + c_weight > 100:
                await interaction.response.send_message(f"❌ Занято {curr}%", ephemeral=True)
                return
            await db.execute(
                "INSERT INTO case_items (case_id, item_type, amount_min, amount_max, weight) VALUES (?, ?, ?, ?, ?)",
                (self.case_id, self.buff_type.value.lower(), c_min, c_max, c_weight)
            )
            await db.commit()
        await interaction.response.send_message("✅ Добавлено!", ephemeral=True)


class AddShopItemRewardModal(discord.ui.Modal):
    def __init__(self, case_id, case_name, shop_item_id, shop_item_name):
        super().__init__(title=f"Предмет в кейс: {case_name}"[:45])
        self.case_id = case_id
        self.case_name = case_name
        self.shop_item_id = shop_item_id
        self.shop_item_name = shop_item_name

        self.weight = discord.ui.TextInput(
            label=f"Шанс (%) для «{shop_item_name}»"[:45],
            placeholder="Например: 10",
            max_length=3
        )
        self.add_item(self.weight)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            c_weight = int(self.weight.value)
            if c_weight <= 0:
                raise ValueError
        except ValueError:
            await interaction.response.send_message("❌ Шанс должен быть положительным целым числом!", ephemeral=True)
            return

        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            async with db.execute("SELECT id, name FROM shop_items WHERE id = ?", (self.shop_item_id,)) as cursor:
                item_row = await cursor.fetchone()
            if not item_row:
                await interaction.response.send_message("❌ Выбранный предмет не найден в магазине!", ephemeral=True)
                return

            async with db.execute("SELECT SUM(weight) FROM case_items WHERE case_id = ?", (self.case_id,)) as cursor:
                curr = (await cursor.fetchone())[0] or 0
            if c_weight <= 0 or curr + c_weight > 100:
                await interaction.response.send_message(f"❌ Сумма шансов превысит 100%! Сейчас занято: {curr}%", ephemeral=True)
                return

            await db.execute(
                "INSERT INTO case_items (case_id, item_type, item_id, weight) VALUES (?, 'item', ?, ?)",
                (self.case_id, item_row[0], c_weight)
            )
            await db.commit()

        await interaction.response.send_message(
            f"✅ Предмет **{item_row[1]}** (ID: `{item_row[0]}`) добавлен в кейс **{self.case_name}** с шансом **{c_weight}%**!",
            ephemeral=True
        )


# --- ОЧИСТКА И УДАЛЕНИЕ ---
class ClearRewardsModal(discord.ui.Modal, title="Очистить награды"):
    case_id = discord.ui.TextInput(label="ID кейса", placeholder="1", max_length=10)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            c_id = int(self.case_id.value)
        except ValueError:
            return
        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            await db.execute("DELETE FROM case_items WHERE case_id = ?", (c_id,))
            await db.commit()
        await interaction.response.send_message(f"✅ Награды кейса {c_id} удалены!", ephemeral=True)


class DeleteCaseModal(discord.ui.Modal, title="Удалить кейс"):
    case_id = discord.ui.TextInput(label="ID кейса", placeholder="1", max_length=10)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            c_id = int(self.case_id.value)
        except ValueError:
            return
        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            await db.execute("DELETE FROM case_items WHERE case_id = ?", (c_id,))
            await db.execute("DELETE FROM cases WHERE id = ?", (c_id,))
            await db.commit()
        await interaction.response.send_message(f"✅ Кейс {c_id} удален!", ephemeral=True)


# --- ПАНЕЛЬ УПРАВЛЕНИЯ ---
class CaseAdminView(discord.ui.View):
    def __init__(self, bot):
        super().__init__(timeout=180)
        self.bot = bot

    @discord.ui.button(label="Создать кейс", style=discord.ButtonStyle.success, emoji="📦", row=0)
    async def create_case(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(AddCaseModal())

    @discord.ui.button(label="Создать ключ", style=discord.ButtonStyle.success, emoji="🔑", row=0)
    async def create_key(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(CreateKeyModal())

    @discord.ui.button(label="Настройки Джекпота", style=discord.ButtonStyle.danger, emoji="🎰", row=0)
    async def config_jackpot(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(JackpotConfigModal())

    @discord.ui.button(label="Кейс за чат", style=discord.ButtonStyle.secondary, emoji="💬", row=1)
    async def active_case(self, interaction: discord.Interaction, button: discord.ui.Button):
        async with aiosqlite.connect(DB_PATH,timeout=DB_TIMEOUT) as db:
            chance,cid=(await db.execute_fetchall("SELECT chat_case_chance,chat_case_id FROM settings WHERE id=1"))[0]
        modal=ActiveCaseSettingsModal()
        modal.chance.default=f"{chance or 0:g}"
        modal.case_id.default=str(cid or "")
        await interaction.response.send_modal(modal)

    @discord.ui.button(label="Описание кейса", style=discord.ButtonStyle.secondary, emoji="✏️", row=1)
    async def edit_description(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.show_selector(interaction, "description")

    @discord.ui.button(label="Добавить Деньги", style=discord.ButtonStyle.primary, emoji="💰", row=2)
    async def add_money(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.show_selector(interaction, "money")

    @discord.ui.button(label="Добавить Роль", style=discord.ButtonStyle.primary, emoji="🎭", row=2)
    async def add_role(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.show_selector(interaction, "role")

    @discord.ui.button(label="Добавить Бафф", style=discord.ButtonStyle.secondary, emoji="✨", row=3)
    async def add_buff(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.show_selector(interaction, "buff")

    @discord.ui.button(label="Добавить Предмет", style=discord.ButtonStyle.secondary, emoji="🎒", row=3)
    async def add_item(self, interaction: discord.Interaction, button: discord.ui.Button):
        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            async with db.execute("SELECT id, name, price FROM shop_items ORDER BY id ASC") as cursor:
                shop_items = await cursor.fetchall()
            async with db.execute("SELECT id, name, price FROM cases ORDER BY id ASC") as cursor:
                cases = await cursor.fetchall()

        if not shop_items:
            await interaction.response.send_message("❌ В магазине нет предметов!", ephemeral=True)
            return
        if not cases:
            await interaction.response.send_message("❌ Сначала создай кейс!", ephemeral=True)
            return

        items_list = "\n".join([f"`ID: {row[0]}` - **{row[1]}** ({row[2]:,})" for row in shop_items[:25]])
        embed = discord.Embed(
            title="🎒 Добавление предмета из магазина в кейс",
            description=f"1. Выбери предмет из верхнего списка\n2. Выбери кейс из нижнего - откроется окно ввода шанса\n\n{items_list}",
            color=discord.Color.blue()
        )
        view = AddShopItemRewardView(cases, shop_items)
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)

    @discord.ui.button(label="Очистить награды", style=discord.ButtonStyle.danger, emoji="🗑️", row=4)
    async def clear_rewards(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(ClearRewardsModal())

    @discord.ui.button(label="Удалить кейс", style=discord.ButtonStyle.danger, emoji="❌", row=4)
    async def delete_case(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(DeleteCaseModal())

    async def show_selector(self, interaction: discord.Interaction, reward_type: str):
        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            async with db.execute("SELECT id, name, price FROM cases ORDER BY id ASC") as cursor:
                cases = await cursor.fetchall()
        if not cases:
            await interaction.response.send_message("❌ Сначала создай кейс!", ephemeral=True)
            return
        view = SelectCaseView(cases, reward_type)
        embed = discord.Embed(title="Выбери кейс", description="Нажми на кейс из списка.", color=discord.Color.blue())
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)


class CaseAdmin(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="case_admin", description="Управление кейсами (Админ)")
    @app_commands.default_permissions(administrator=True)
    async def case_admin(self, interaction: discord.Interaction):
        embed = discord.Embed(
            title="⚙️ Управление кейсами",
            description="В разделе «Кейс за чат» укажите шанс в процентах. Бот проверяет его при каждой оплате сообщения. Укажите 0, чтобы отключить выпадение.",
            color=discord.Color.dark_gray()
        )
        await interaction.response.send_message(embed=embed, view=CaseAdminView(self.bot), ephemeral=True)


async def setup(bot):
    await bot.add_cog(CaseAdmin(bot))