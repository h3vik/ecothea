from __future__ import annotations

import asyncio
import re
from pathlib import Path
from typing import Optional

import aiosqlite
import discord
from discord import app_commands
from discord.ext import commands

from core.config import DB_PATH, DB_TIMEOUT
from special_items_gif import render_special_item_gif

ASSETS_DIR = Path("assets/special_items")
COIN_PATH = "assets/coin.png"
ITEM_ID_PATTERN = re.compile(r"^[a-z0-9_]{2,32}$")


def calc_upgrade_cost(base_cost: int, cost_multiplier: float, current_level: int) -> int:
    return max(1, round(base_cost * (cost_multiplier ** max(0, current_level - 1))))


def format_effect(effect_template: str, effect_per_level: int, level: int) -> str:
    value = effect_per_level * level
    tpl = effect_template or "+{value}"
    if "{value}" in tpl:
        return tpl.format(value=value)
    return f"{tpl} ({value})"


def resolve_item_asset(item_id: str, level: int) -> Optional[str]:
    item_dir = ASSETS_DIR / item_id
    lvl_sprite = item_dir / f"level_{level}.png"
    if lvl_sprite.is_file():
        return str(lvl_sprite)
    base_sprite = item_dir / "level_1.png"
    if base_sprite.is_file():
        return str(base_sprite)
    return None


class SpecialItemsView(discord.ui.View):
    def __init__(self, author_id: int, items: list[dict], index: int = 0):
        super().__init__(timeout=180)
        self.author_id = author_id
        self.items = items
        self.index = index % len(items)
        self.message: Optional[discord.Message] = None
        self._sync_buttons()

    @property
    def current(self) -> dict:
        return self.items[self.index]

    def _sync_buttons(self):
        multi = len(self.items) > 1
        self.prev_button.disabled = not multi
        self.next_button.disabled = not multi

        item = self.current
        is_max = item["level"] >= item["max_level"]
        if is_max:
            self.upgrade_button.label = "Макс. уровень"
            self.upgrade_button.style = discord.ButtonStyle.secondary
            self.upgrade_button.disabled = True
        else:
            cost = calc_upgrade_cost(item["base_cost"], item["cost_multiplier"], item["level"])
            self.upgrade_button.label = f"Улучшить ({cost:,})".replace(",", " ")
            self.upgrade_button.style = discord.ButtonStyle.blurple
            self.upgrade_button.disabled = item["balance"] < cost

    async def _fetch_balance(self, db: aiosqlite.Connection) -> int:
        async with db.execute("SELECT balance FROM users WHERE user_id = ?", (self.author_id,)) as cur:
            row = await cur.fetchone()
            if row is not None:
                return int(row[0] or 0)
        await db.execute("INSERT OR IGNORE INTO users (user_id, balance) VALUES (?, 0)", (self.author_id,))
        return 0

    async def refresh_state(self) -> bool:
        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            balance = await self._fetch_balance(db)
            async with db.execute(
                """
                SELECT
                    u.item_id,
                    u.level,
                    c.name,
                    c.description,
                    c.max_level,
                    c.base_cost,
                    c.cost_multiplier,
                    c.effect_per_level,
                    c.effect_template
                FROM user_special_items u
                JOIN special_items_catalog c ON c.item_id = u.item_id
                WHERE u.user_id = ?
                ORDER BY c.name COLLATE NOCASE ASC, u.item_id ASC
                """,
                (self.author_id,),
            ) as cur:
                rows = await cur.fetchall()
            await db.commit()

        if not rows:
            self.items = []
            return False

        current_id = self.current["item_id"] if self.items else None
        refreshed = []
        for r in rows:
            refreshed.append(
                {
                    "item_id": r[0],
                    "level": int(r[1]),
                    "name": r[2],
                    "description": r[3],
                    "max_level": int(r[4]),
                    "base_cost": int(r[5]),
                    "cost_multiplier": float(r[6]),
                    "effect_per_level": int(r[7]),
                    "effect_template": r[8],
                    "balance": balance,
                }
            )
        self.items = refreshed
        if current_id:
            for idx, entry in enumerate(self.items):
                if entry["item_id"] == current_id:
                    self.index = idx
                    break
            else:
                self.index %= len(self.items)
        else:
            self.index = 0

        self._sync_buttons()
        return True

    async def build_gif_file(self) -> discord.File:
        item = self.current
        level = item["level"]
        max_level = item["max_level"]
        is_max = level >= max_level

        cur_eff = format_effect(item["effect_template"], item["effect_per_level"], level)
        if is_max:
            next_lvl = None
            next_eff = None
            cost = None
        else:
            next_lvl = level + 1
            next_eff = format_effect(item["effect_template"], item["effect_per_level"], next_lvl)
            cost = calc_upgrade_cost(item["base_cost"], item["cost_multiplier"], level)

        asset_path = resolve_item_asset(item["item_id"], level)
        buf = await asyncio.to_thread(
            render_special_item_gif,
            name=item["name"],
            description=item["description"],
            level=level,
            current_effect=cur_eff,
            next_level=next_lvl,
            next_effect=next_eff,
            upgrade_cost=cost,
            balance=item["balance"],
            asset_path=asset_path,
            coin_path=COIN_PATH,
        )
        return discord.File(buf, filename=f"{item['item_id']}_lvl{level}.gif")

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                "Это меню принадлежит другому игроку. Откройте своё через `/items`.",
                ephemeral=True,
            )
            return False
        return True

    async def on_timeout(self) -> None:
        for child in self.children:
            if isinstance(child, discord.ui.Button):
                child.disabled = True
        if self.message is not None:
            try:
                await self.message.edit(view=self)
            except discord.HTTPException:
                pass

    @discord.ui.button(label="Назад", style=discord.ButtonStyle.secondary, row=0)
    async def prev_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer()
        self.index = (self.index - 1) % len(self.items)
        if not await self.refresh_state():
            self.stop()
            await interaction.edit_original_response(content="У вас больше нет особых предметов.", attachments=[], view=None)
            return
        file = await self.build_gif_file()
        await interaction.edit_original_response(attachments=[file], view=self)

    @discord.ui.button(label="Улучшить", style=discord.ButtonStyle.blurple, row=0)
    async def upgrade_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer()
        target_id = self.current["item_id"]
        error_msg: Optional[str] = None

        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            await db.execute("BEGIN IMMEDIATE")
            try:
                async with db.execute(
                    """
                    SELECT
                        u.level,
                        c.max_level,
                        c.base_cost,
                        c.cost_multiplier
                    FROM user_special_items u
                    JOIN special_items_catalog c ON c.item_id = u.item_id
                    WHERE u.user_id = ? AND u.item_id = ?
                    """,
                    (self.author_id, target_id),
                ) as cur:
                    item_row = await cur.fetchone()

                if item_row is None:
                    error_msg = "Этот предмет не найден в вашем инвентаре."
                else:
                    cur_level, max_level, base_cost, cost_mult = (
                        int(item_row[0]),
                        int(item_row[1]),
                        int(item_row[2]),
                        float(item_row[3]),
                    )
                    if cur_level >= max_level:
                        error_msg = "Предмет уже прокачан до максимального уровня."
                    else:
                        cost = calc_upgrade_cost(base_cost, cost_mult, cur_level)
                        async with db.execute(
                            "SELECT balance FROM users WHERE user_id = ?",
                            (self.author_id,),
                        ) as cur:
                            bal_row = await cur.fetchone()
                        balance = int(bal_row[0] or 0) if bal_row is not None else 0

                        if balance < cost:
                            error_msg = f"Недостаточно средств для улучшения (нужно {cost:,}).".replace(",", " ")
                        else:
                            await db.execute(
                                "UPDATE users SET balance = balance - ? WHERE user_id = ?",
                                (cost, self.author_id),
                            )
                            await db.execute(
                                "UPDATE user_special_items SET level = level + 1 WHERE user_id = ? AND item_id = ?",
                                (self.author_id, target_id),
                            )

                if error_msg is not None:
                    await db.rollback()
                else:
                    await db.commit()
            except Exception:
                await db.rollback()
                raise

        if not await self.refresh_state():
            self.stop()
            await interaction.edit_original_response(content="У вас больше нет особых предметов.", attachments=[], view=None)
            return

        file = await self.build_gif_file()
        await interaction.edit_original_response(attachments=[file], view=self)
        if error_msg is not None:
            await interaction.followup.send(error_msg, ephemeral=True)

    @discord.ui.button(label="Вперёд", style=discord.ButtonStyle.secondary, row=0)
    async def next_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer()
        self.index = (self.index + 1) % len(self.items)
        if not await self.refresh_state():
            self.stop()
            await interaction.edit_original_response(content="У вас больше нет особых предметов.", attachments=[], view=None)
            return
        file = await self.build_gif_file()
        await interaction.edit_original_response(attachments=[file], view=self)

    @discord.ui.button(label="Закрыть", style=discord.ButtonStyle.danger, row=0)
    async def close_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer()
        self.stop()
        await interaction.delete_original_response()


class SpecialItems(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def cog_load(self) -> None:
        ASSETS_DIR.mkdir(parents=True, exist_ok=True)
        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            await db.execute(
                """
                CREATE TABLE IF NOT EXISTS special_items_catalog (
                    item_id TEXT PRIMARY KEY,
                    name TEXT,
                    description TEXT,
                    max_level INTEGER,
                    base_cost INTEGER,
                    cost_multiplier REAL,
                    effect_per_level INTEGER,
                    effect_template TEXT
                )
                """
            )
            await db.execute(
                """
                CREATE TABLE IF NOT EXISTS user_special_items (
                    user_id INTEGER,
                    item_id TEXT,
                    level INTEGER,
                    PRIMARY KEY (user_id, item_id)
                )
                """
            )
            await db.commit()

    async def _load_user_items(self, user_id: int) -> list[dict]:
        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            await db.execute("INSERT OR IGNORE INTO users (user_id, balance) VALUES (?, 0)", (user_id,))
            async with db.execute("SELECT balance FROM users WHERE user_id = ?", (user_id,)) as cur:
                bal_row = await cur.fetchone()
            balance = int(bal_row[0] or 0) if bal_row is not None else 0

            async with db.execute(
                """
                SELECT
                    u.item_id,
                    u.level,
                    c.name,
                    c.description,
                    c.max_level,
                    c.base_cost,
                    c.cost_multiplier,
                    c.effect_per_level,
                    c.effect_template
                FROM user_special_items u
                JOIN special_items_catalog c ON c.item_id = u.item_id
                WHERE u.user_id = ?
                ORDER BY c.name COLLATE NOCASE ASC, u.item_id ASC
                """,
                (user_id,),
            ) as cur:
                rows = await cur.fetchall()
            await db.commit()

        return [
            {
                "item_id": r[0],
                "level": int(r[1]),
                "name": r[2],
                "description": r[3],
                "max_level": int(r[4]),
                "base_cost": int(r[5]),
                "cost_multiplier": float(r[6]),
                "effect_per_level": int(r[7]),
                "effect_template": r[8],
                "balance": balance,
            }
            for r in rows
        ]

    @app_commands.command(name="items", description="Открыть меню улучшения ваших особых предметов")
    async def items_cmd(self, interaction: discord.Interaction):
        await interaction.response.defer()
        items = await self._load_user_items(interaction.user.id)
        if not items:
            await interaction.edit_original_response(
                content="У вас пока нет особых предметов для улучшения."
            )
            return

        view = SpecialItemsView(interaction.user.id, items, index=0)
        file = await view.build_gif_file()
        await interaction.edit_original_response(attachments=[file], view=view)
        view.message = await interaction.original_response()

    @app_commands.command(
        name="special_admin",
        description="Управление каталогом особых предметов и выдача предметов игрокам",
    )
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(
        action="Выберите действие: создать/обновить предмет, выдать игроку, забрать или удалить из каталога",
        item_id="Уникальный ID предмета (латиница, цифры, _, например: parasite)",
        name="Отображаемое название предмета",
        description="Описание предмета (до 3 строк на карточке)",
        max_level="Максимальный уровень (по умолчанию 5)",
        base_cost="Базовая стоимость улучшения с 1 на 2 уровень",
        cost_multiplier="Множитель цены за уровень (например, 1.5)",
        effect_per_level="Значение эффекта за 1 уровень",
        effect_template="Шаблон эффекта с {value}, например: +{value}% к доходу от активностей",
        sprite="PNG-спрайт предмета (сохраняется в assets/special_items/<item_id>/level_1.png)",
        target_user="Игрок, которому нужно выдать или у которого забрать предмет",
        level="Уровень предмета при выдаче игроку (по умолчанию 1)",
    )
    @app_commands.choices(
        action=[
            app_commands.Choice(name="Создать / обновить предмет", value="upsert"),
            app_commands.Choice(name="Выдать предмет игроку", value="grant"),
            app_commands.Choice(name="Забрать предмет у игрока", value="revoke"),
            app_commands.Choice(name="Удалить предмет из каталога", value="delete"),
        ]
    )
    async def special_admin_cmd(
        self,
        interaction: discord.Interaction,
        action: app_commands.Choice[str],
        item_id: str,
        name: Optional[str] = None,
        description: Optional[str] = None,
        max_level: Optional[app_commands.Range[int, 1, 100]] = None,
        base_cost: Optional[app_commands.Range[int, 1, 1_000_000_000]] = None,
        cost_multiplier: Optional[app_commands.Range[float, 1.0, 10.0]] = None,
        effect_per_level: Optional[int] = None,
        effect_template: Optional[str] = None,
        sprite: Optional[discord.Attachment] = None,
        target_user: Optional[discord.Member] = None,
        level: Optional[app_commands.Range[int, 1, 100]] = None,
    ):
        await interaction.response.defer(ephemeral=True)
        clean_id = item_id.strip().lower()
        if not ITEM_ID_PATTERN.match(clean_id):
            await interaction.edit_original_response(
                content="Некорректный `item_id`. Используйте только строчные латинские буквы, цифры и `_` (от 2 до 32 символов)."
            )
            return

        if action.value == "upsert":
            if sprite is not None:
                if not sprite.filename.lower().endswith(".png"):
                    await interaction.edit_original_response(
                        content="Спрайт должен быть в формате `.png`."
                    )
                    return
                item_dir = ASSETS_DIR / clean_id
                item_dir.mkdir(parents=True, exist_ok=True)
                await sprite.save(item_dir / "level_1.png")

            async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
                async with db.execute(
                    """
                    SELECT name, description, max_level, base_cost, cost_multiplier, effect_per_level, effect_template
                    FROM special_items_catalog
                    WHERE item_id = ?
                    """,
                    (clean_id,),
                ) as cur:
                    existing = await cur.fetchone()

                if existing is None:
                    missing = [
                        field
                        for field, val in (
                            ("name", name),
                            ("description", description),
                            ("base_cost", base_cost),
                            ("effect_per_level", effect_per_level),
                            ("effect_template", effect_template),
                        )
                        if val is None
                    ]
                    if missing:
                        await interaction.edit_original_response(
                            content=f"Для создания нового предмета укажите обязательные параметры: {', '.join(missing)}."
                        )
                        return
                    final_name = name.strip()
                    final_desc = description.strip()
                    final_max = int(max_level if max_level is not None else 5)
                    final_cost = int(base_cost)
                    final_mult = float(cost_multiplier if cost_multiplier is not None else 1.5)
                    final_eff = int(effect_per_level)
                    final_tpl = effect_template.strip()
                else:
                    final_name = name.strip() if name is not None else existing[0]
                    final_desc = description.strip() if description is not None else existing[1]
                    final_max = int(max_level) if max_level is not None else int(existing[2])
                    final_cost = int(base_cost) if base_cost is not None else int(existing[3])
                    final_mult = float(cost_multiplier) if cost_multiplier is not None else float(existing[4])
                    final_eff = int(effect_per_level) if effect_per_level is not None else int(existing[5])
                    final_tpl = effect_template.strip() if effect_template is not None else existing[6]

                await db.execute(
                    """
                    INSERT INTO special_items_catalog (
                        item_id, name, description, max_level, base_cost, cost_multiplier, effect_per_level, effect_template
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(item_id) DO UPDATE SET
                        name = excluded.name,
                        description = excluded.description,
                        max_level = excluded.max_level,
                        base_cost = excluded.base_cost,
                        cost_multiplier = excluded.cost_multiplier,
                        effect_per_level = excluded.effect_per_level,
                        effect_template = excluded.effect_template
                    """,
                    (clean_id, final_name, final_desc, final_max, final_cost, final_mult, final_eff, final_tpl),
                )
                await db.commit()

            sprite_note = (
                f"
Спрайт сохранён: `assets/special_items/{clean_id}/level_1.png`"
                if sprite is not None
                else ""
            )
            await interaction.edit_original_response(
                content=(
                    f"Предмет **{final_name}** (`{clean_id}`) сохранён в каталоге.
"
                    f"Макс. уровень: **{final_max}**, базовая цена: **{final_cost:,}** (×{final_mult}), "
                    f"эффект: `{final_tpl}` (шаг `{final_eff}`).{sprite_note}"
                ).replace(",", " ")
            )
            return

        if action.value == "grant":
            if target_user is None:
                await interaction.edit_original_response(content="Укажите игрока в параметре `target_user`.")
                return

            async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
                async with db.execute(
                    "SELECT name, max_level FROM special_items_catalog WHERE item_id = ?",
                    (clean_id,),
                ) as cur:
                    cat_row = await cur.fetchone()

                if cat_row is None:
                    await interaction.edit_original_response(
                        content=f"Предмет `{clean_id}` не найден в `special_items_catalog`."
                    )
                    return

                item_name, max_lvl = cat_row[0], int(cat_row[1])
                grant_lvl = min(max_lvl, int(level if level is not None else 1))

                await db.execute("INSERT OR IGNORE INTO users (user_id, balance) VALUES (?, 0)", (target_user.id,))
                await db.execute(
                    """
                    INSERT INTO user_special_items (user_id, item_id, level)
                    VALUES (?, ?, ?)
                    ON CONFLICT(user_id, item_id) DO UPDATE SET level = excluded.level
                    """,
                    (target_user.id, clean_id, grant_lvl),
                )
                await db.commit()

            await interaction.edit_original_response(
                content=f"Игроку {target_user.mention} выдан особый предмет **{item_name}** (`{clean_id}`, уровень **{grant_lvl}**)."
            )
            return

        if action.value == "revoke":
            if target_user is None:
                await interaction.edit_original_response(content="Укажите игрока в параметре `target_user`.")
                return

            async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
                cur = await db.execute(
                    "DELETE FROM user_special_items WHERE user_id = ? AND item_id = ?",
                    (target_user.id, clean_id),
                )
                deleted = cur.rowcount
                await db.commit()

            if deleted:
                await interaction.edit_original_response(
                    content=f"У игрока {target_user.mention} изъят особый предмет `{clean_id}`."
                )
            else:
                await interaction.edit_original_response(
                    content=f"У игрока {target_user.mention} не было предмета `{clean_id}`."
                )
            return

        if action.value == "delete":
            async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
                await db.execute("DELETE FROM user_special_items WHERE item_id = ?", (clean_id,))
                cur = await db.execute("DELETE FROM special_items_catalog WHERE item_id = ?", (clean_id,))
                deleted = cur.rowcount
                await db.commit()

            if deleted:
                await interaction.edit_original_response(
                    content=f"Предмет `{clean_id}` удалён из каталога и инвентарей игроков."
                )
            else:
                await interaction.edit_original_response(
                    content=f"Предмет `{clean_id}` не найден в каталоге."
                )


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(SpecialItems(bot))
