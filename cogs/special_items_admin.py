from __future__ import annotations

import inspect
from typing import Optional

import aiosqlite
import discord
from discord import app_commands
from discord.ext import commands

from core.config import DB_PATH, DB_TIMEOUT
from parasite_system import (
    PARASITE_ITEM_ID,
    PARASITE_ROLE_ID,
    PARASITE_LEVELS,
    get_parasite_level_config,
    parasite_manager,
)
from special_items_common import (
    ASSETS_DIR,
    PARASITE_CATALOG_ID,
    ensure_special_items_schema,
    is_parasite_entry,
    resolve_target_item_id,
    upsert_catalog_item,
)


async def _upsert_catalog_safe(
    *,
    clean_id: str,
    name: Optional[str],
    description: Optional[str],
    max_level: Optional[int],
    base_cost: Optional[int],
    cost_multiplier: Optional[float],
    effect_per_level: Optional[int],
    effect_template: Optional[str],
    required_role_id: Optional[int],
    shop_name: Optional[str],
    shop_desc: Optional[str],
) -> tuple[bool, str]:
    kwargs = {
        "db_path": DB_PATH,
        "db_timeout": DB_TIMEOUT,
        "clean_id": clean_id,
        "name": name,
        "description": description,
        "max_level": max_level,
        "base_cost": base_cost,
        "cost_multiplier": cost_multiplier,
        "effect_per_level": effect_per_level,
        "effect_template": effect_template,
        "shop_name": shop_name,
        "shop_desc": shop_desc,
    }
    sig = inspect.signature(upsert_catalog_item)
    if "required_role_id" in sig.parameters:
        kwargs["required_role_id"] = required_role_id

    ok, msg = await upsert_catalog_item(**kwargs)

    # На случай если upsert_catalog_item в старом файле не записал required_role_id —
    # гарантируем колонку и обновляем её прямо в таблице каталога.
    if ok and required_role_id is not None:
        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT, isolation_level=None) as db:
            async with db.execute("PRAGMA table_info(special_items_catalog)") as cur:
                cols = {row[1] for row in await cur.fetchall()}
            if "required_role_id" not in cols:
                await db.execute("ALTER TABLE special_items_catalog ADD COLUMN required_role_id INTEGER DEFAULT NULL")
            role_val = int(required_role_id) if int(required_role_id) > 0 else None
            await db.execute(
                "UPDATE special_items_catalog SET required_role_id = ? WHERE item_id = ?",
                (role_val, clean_id),
            )
            if role_val:
                msg = msg + f"\nПривязана роль: <@&{role_val}> (`{role_val}`)"

    return ok, msg


def _parasite_earned_for_level(target_level: int, current_earned: int = 0) -> int:
    """Подбирает минимальное parasite_earned, при котором get_parasite_level_config даёт target_level."""
    lvl = max(1, min(7, int(target_level)))
    if lvl <= 1:
        return 0

    candidates: list[int] = []
    if isinstance(PARASITE_LEVELS, dict):
        entry = PARASITE_LEVELS.get(lvl) or PARASITE_LEVELS.get(str(lvl))
        if isinstance(entry, dict):
            for k in ("min_earned", "required_earned", "earned", "threshold", "goal"):
                if entry.get(k) is not None:
                    try:
                        candidates.append(int(entry[k]))
                    except (TypeError, ValueError):
                        pass
    elif isinstance(PARASITE_LEVELS, (list, tuple)):
        for item in PARASITE_LEVELS:
            if isinstance(item, (list, tuple)) and len(item) >= 2:
                if int(item[0] or 0) == lvl:
                    try:
                        candidates.append(int(item[1]))
                    except (TypeError, ValueError):
                        pass
            elif isinstance(item, dict) and int(item.get("level", 0) or 0) == lvl:
                for k in ("min_earned", "required_earned", "earned", "threshold", "goal"):
                    if item.get(k) is not None:
                        try:
                            candidates.append(int(item[k]))
                        except (TypeError, ValueError):
                            pass

    for c in sorted(set(candidates)):
        if c >= 0 and int(get_parasite_level_config(c)["level"]) >= lvl:
            return c

    low = max(0, int(current_earned))
    if int(get_parasite_level_config(low)["level"]) >= lvl:
        low = 0

    high = max(1000, low + 1000)
    while int(get_parasite_level_config(high)["level"]) < lvl and high < 10_000_000_000:
        high *= 2

    if int(get_parasite_level_config(high)["level"]) < lvl:
        return high

    lo, hi = low, high
    while lo < hi:
        mid = (lo + hi) // 2
        if int(get_parasite_level_config(mid)["level"]) >= lvl:
            hi = mid
        else:
            lo = mid + 1
    return lo


async def _ensure_parasite_l5_column(db: aiosqlite.Connection) -> None:
    async with db.execute("PRAGMA table_info(users)") as cur:
        cols = [row[1] for row in await cur.fetchall()]
    if "parasite_l5_mode" not in cols:
        await db.execute("ALTER TABLE users ADD COLUMN parasite_l5_mode TEXT DEFAULT 'chat'")


async def _save_sprite_if_needed(
    clean_id: str,
    sprite: Optional[discord.Attachment],
    target_level: int = 1,
) -> tuple[bool, Optional[str], int]:
    lvl = max(1, min(100, int(target_level)))
    if sprite is None:
        return False, None, lvl
    if not sprite.filename.lower().endswith(".png"):
        return False, "Спрайт должен быть в формате `.png`.", lvl
    item_dir = ASSETS_DIR / clean_id
    item_dir.mkdir(parents=True, exist_ok=True)
    await sprite.save(item_dir / f"level_{lvl}.png")
    return True, None, lvl


async def _collect_special_roles(interaction: discord.Interaction) -> list[tuple[str, int, Optional[discord.Role]]]:
    """Собирает список (подпись, role_id, объект_роли_на_сервере) для всех известных особых ролей."""
    guild = interaction.guild
    found: list[tuple[str, int, Optional[discord.Role]]] = []
    seen_ids: set[int] = set()

    def _add_role(label: str, rid: Optional[int]) -> None:
        if rid is None:
            return
        try:
            rid_int = int(rid)
        except (TypeError, ValueError):
            return
        if rid_int <= 0 or rid_int in seen_ids:
            return
        seen_ids.add(rid_int)
        guild_role = guild.get_role(rid_int) if guild is not None else None
        found.append((label, rid_int, guild_role))

    _add_role(f"Паразит (предмет #{PARASITE_ITEM_ID})", PARASITE_ROLE_ID)

    async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT, isolation_level=None) as db:
        await ensure_special_items_schema(db)
        async with db.execute("PRAGMA table_info(special_items_catalog)") as cur:
            cat_cols = {row[1] for row in await cur.fetchall()}
        if "required_role_id" in cat_cols:
            async with db.execute(
                "SELECT item_id, name, required_role_id FROM special_items_catalog WHERE required_role_id IS NOT NULL ORDER BY item_id ASC"
            ) as cur:
                cat_rows = await cur.fetchall()
            for item_id, item_name, rid in cat_rows:
                _add_role(f"{item_name} (каталог: {item_id})", rid)

        async with db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='shop_items'") as cur:
            if await cur.fetchone():
                async with db.execute("PRAGMA table_info(shop_items)") as cur:
                    cols = {row[1] for row in await cur.fetchall()}
                if "role_id" in cols:
                    async with db.execute(
                        "SELECT id, name, role_id FROM shop_items WHERE role_id IS NOT NULL ORDER BY id ASC"
                    ) as cur:
                        rows = await cur.fetchall()
                    for item_id, item_name, rid in rows:
                        _add_role(f"{item_name} (магазин #{item_id})", rid)

    if guild is not None:
        keywords = ("паразит", "нищ", "особ", "вип", "vip")
        for role in guild.roles:
            if role.id in seen_ids:
                continue
            low_name = role.name.lower()
            if any(k in low_name for k in keywords):
                _add_role(f"Роль сервера: {role.name}", role.id)

    return found


class SpecialAdminView(discord.ui.View):
    def __init__(self, author_id: int):
        super().__init__(timeout=180)
        self.author_id = author_id

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                "Эта панель открыта не вами.",
                ephemeral=True,
            )
            return False
        return True

    @discord.ui.button(
        label="Особые роли",
        style=discord.ButtonStyle.secondary,
        emoji="🎭",
        row=0,
    )
    async def special_roles_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        roles_list = await _collect_special_roles(interaction)

        if not roles_list:
            await interaction.response.send_message(
                "Особые роли не найдены.",
                ephemeral=True,
            )
            return

        lines: list[str] = []
        for label, rid, role_obj in roles_list:
            mention_or_name = role_obj.mention if role_obj is not None else "*не найдена на этом сервере*"
            lines.append(f"• **{label}** — `{rid}` ({mention_or_name})")

        embed = discord.Embed(
            title="🎭 ID особых ролей",
            description="\n".join(lines),
            color=discord.Color.blurple(),
        )
        if interaction.guild is not None:
            embed.set_footer(text=f"Сервер: {interaction.guild.name} ({interaction.guild.id})")

        await interaction.response.send_message(embed=embed, ephemeral=True)


class SpecialItemCreateModal(discord.ui.Modal, title="Создание / настройка особого предмета"):
    item_id_input = discord.ui.TextInput(
        label="ID предмета из магазина (1–64 симв.)",
        placeholder="например: vip_client или 8",
        min_length=1,
        max_length=64,
        required=True,
    )
    name_input = discord.ui.TextInput(
        label="Название предмета",
        placeholder="например: Вип-Клиент",
        max_length=80,
        required=True,
    )
    description_input = discord.ui.TextInput(
        label="Описание (до 3 строк на карточке)",
        style=discord.TextStyle.paragraph,
        placeholder="Короткое описание предмета и его механики...",
        max_length=300,
        required=True,
    )
    economy_input = discord.ui.TextInput(
        label="Макс.ур | Баз.цена | Множ | ID роли (опц.)",
        placeholder="3 | 50000 | 1.5 | 123456789012345678",
        max_length=90,
        required=True,
    )
    effect_input = discord.ui.TextInput(
        label="Шаг эффекта | Шаблон с {value}",
        placeholder="5 | +{value}% к доходу от активностей",
        max_length=120,
        required=True,
    )

    def __init__(
        self,
        author_id: int,
        sprite: Optional[discord.Attachment] = None,
        sprite_level: int = 1,
    ):
        super().__init__()
        self.author_id = author_id
        self.sprite = sprite
        self.sprite_level = max(1, min(100, int(sprite_level)))

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message("Эта модалка открыта не вами.", ephemeral=True)
            return

        raw_id = self.item_id_input.value.strip().lower()
        if not (1 <= len(raw_id) <= 64):
            await interaction.response.send_message(
                "Длина ID предмета должна быть от 1 до 64 символов.",
                ephemeral=True,
            )
            return

        econ_parts = [p.strip() for p in self.economy_input.value.split("|")]
        if len(econ_parts) not in (3, 4):
            await interaction.response.send_message(
                "Неверный формат поля экономики. Укажите: `макс_ур | баз_цена | множитель` или `макс_ур | баз_цена | множитель | id_роли`.",
                ephemeral=True,
            )
            return

        eff_parts = [p.strip() for p in self.effect_input.value.split("|", 1)]
        if len(eff_parts) != 2 or not eff_parts[1]:
            await interaction.response.send_message(
                "Неверный формат поля эффекта. Укажите: `шаг_эффекта | шаблон с {value}`, например: `5 | +{value}% к доходу`.",
                ephemeral=True,
            )
            return

        try:
            max_lvl = int(econ_parts[0])
            base_cost = int(econ_parts[1].replace(" ", "").replace("_", ""))
            cost_mult = float(econ_parts[2].replace(",", "."))
            eff_per_lvl = int(eff_parts[0].replace(" ", ""))
            req_role_id: Optional[int] = None
            if len(econ_parts) == 4 and econ_parts[3] and econ_parts[3] != "0":
                req_role_id = int(econ_parts[3].replace(" ", ""))
        except ValueError:
            await interaction.response.send_message(
                "Проверьте числа в полях экономики, ID роли и шага эффекта — введены некорректные значения.",
                ephemeral=True,
            )
            return

        if not (1 <= max_lvl <= 100):
            await interaction.response.send_message("Максимальный уровень должен быть в диапазоне 1..100.", ephemeral=True)
            return
        if base_cost < 1:
            await interaction.response.send_message("Базовая стоимость должна быть не меньше 1.", ephemeral=True)
            return
        if not (1.0 <= cost_mult <= 10.0):
            await interaction.response.send_message("Множитель цены должен быть в диапазоне 1.0..10.0.", ephemeral=True)
            return
        if req_role_id is not None and req_role_id <= 0:
            await interaction.response.send_message("ID роли должен быть положительным числом.", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True)

        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT, isolation_level=None) as db:
            clean_id, shop_name, shop_desc = await resolve_target_item_id(db, raw_id)

        sprite_saved, sprite_err, saved_lvl = await _save_sprite_if_needed(
            clean_id,
            self.sprite,
            target_level=self.sprite_level,
        )
        if sprite_err is not None:
            await interaction.edit_original_response(content=sprite_err)
            return

        ok, msg = await _upsert_catalog_safe(
            clean_id=clean_id,
            name=self.name_input.value or shop_name,
            description=self.description_input.value or shop_desc,
            max_level=max_lvl,
            base_cost=base_cost,
            cost_multiplier=cost_mult,
            effect_per_level=eff_per_lvl,
            effect_template=eff_parts[1],
            required_role_id=req_role_id,
            shop_name=shop_name,
            shop_desc=shop_desc,
        )
        if ok and sprite_saved:
            msg = msg + f"\nСпрайт (ур. {saved_lvl}) сохранён: `assets/special_items/{clean_id}/level_{saved_lvl}.png`"
        await interaction.edit_original_response(content=msg)


class SpecialItemsAdmin(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def cog_load(self) -> None:
        ASSETS_DIR.mkdir(parents=True, exist_ok=True)
        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT, isolation_level=None) as db:
            await parasite_manager.ensure_schema(db)
            await ensure_special_items_schema(db)
            await _ensure_parasite_l5_column(db)

    async def _apply_exact_level_or_reset(
        self,
        *,
        interaction: discord.Interaction,
        member: discord.Member,
        raw_id: str,
        target_level: int,
        is_reset: bool = False,
        remove_item: bool = False,
    ) -> None:
        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT, isolation_level=None) as db:
            await parasite_manager.ensure_schema(db)
            await ensure_special_items_schema(db)
            await _ensure_parasite_l5_column(db)
            await db.execute("BEGIN IMMEDIATE")
            try:
                clean_id, shop_name, _ = await resolve_target_item_id(db, raw_id)

                async with db.execute(
                    "SELECT name, max_level FROM special_items_catalog WHERE lower(item_id) = lower(?)",
                    (clean_id,),
                ) as cur:
                    cat_row = await cur.fetchone()

                is_par = is_parasite_entry(clean_id, shop_name or (cat_row[0] if cat_row else None))
                if is_par:
                    clean_id = PARASITE_CATALOG_ID

                if cat_row is None and not is_par:
                    await db.execute("ROLLBACK")
                    await interaction.edit_original_response(
                        content=f"Предмет `{clean_id}` не найден в `special_items_catalog`."
                    )
                    return

                item_name = cat_row[0] if cat_row else "Паразит"
                max_lvl = 7 if is_par else int(cat_row[1] or 5)

                await db.execute("INSERT OR IGNORE INTO users (user_id, balance) VALUES (?, 0)", (member.id,))

                if is_par:
                    async with db.execute(
                        "SELECT COALESCE(parasite_earned, 0),par_floor FROM users WHERE user_id = ?",
                        (member.id,),
                    ) as cur:
                        p_row = await cur.fetchone()
                    cur_earned = int(p_row[0] or 0) if p_row else 0
                    cur_lvl = int(get_parasite_level_config(cur_earned,floor=p_row[1] if p_row else 0)["level"])

                    if is_reset:
                        new_earned = 0
                        await db.execute(
                            "UPDATE users SET par_floor=0, parasite_earned = 0, parasite_l5_mode = 'chat' WHERE user_id = ?",
                            (member.id,),
                        )
                        if hasattr(parasite_manager, "_random_cache") and isinstance(parasite_manager._random_cache, dict):
                            parasite_manager._random_cache.pop(member.id, None)
                        if hasattr(parasite_manager, "_manual_targets") and isinstance(parasite_manager._manual_targets, dict):
                            parasite_manager._manual_targets.pop(member.id, None)
                    else:
                        desired_lvl = max(1, min(max_lvl, int(target_level)))
                        new_earned = _parasite_earned_for_level(desired_lvl, cur_earned)
                        await db.execute(
                            "UPDATE users SET par_floor=0, parasite_earned = ? WHERE user_id = ?",
                            (new_earned, member.id),
                        )

                    actual_lvl = int(get_parasite_level_config(new_earned)["level"])
                    await db.execute(
                        """
                        INSERT INTO user_special_items (user_id, item_id, level)
                        VALUES (?, ?, ?)
                        ON CONFLICT(user_id, item_id) DO UPDATE SET level = excluded.level
                        """,
                        (member.id, PARASITE_CATALOG_ID, actual_lvl),
                    )
                    await db.execute("COMMIT")

                    text = (
                        f"🧪 **[Паразит]** для {member.mention}: сброшен на **1** уровень (высосано: **0**)."
                        if is_reset
                        else f"🧪 **[Паразит]** для {member.mention}: уровень **{cur_lvl} → {actual_lvl}** (высосано: **{new_earned:,}**)."
                    ).replace(",", " ")
                    await interaction.edit_original_response(content=text)
                    return

                async with db.execute(
                    "SELECT level FROM user_special_items WHERE user_id = ? AND item_id = ?",
                    (member.id, clean_id),
                ) as cur:
                    u_item = await cur.fetchone()
                cur_lvl = int(u_item[0]) if u_item is not None else 0

                if is_reset and remove_item:
                    await db.execute(
                        "DELETE FROM user_special_items WHERE user_id = ? AND item_id = ?",
                        (member.id, clean_id),
                    )
                    await db.execute("COMMIT")
                    await interaction.edit_original_response(
                        content=f"🧪 Предмет **{item_name}** (`{clean_id}`) удалён у {member.mention}."
                    )
                    return

                new_lvl = 1 if is_reset else max(1, min(max_lvl, int(target_level)))
                await db.execute(
                    """
                    INSERT INTO user_special_items (user_id, item_id, level)
                    VALUES (?, ?, ?)
                    ON CONFLICT(user_id, item_id) DO UPDATE SET level = excluded.level
                    """,
                    (member.id, clean_id, new_lvl),
                )
                await db.execute("COMMIT")

                text = (
                    f"🧪 Предмет **{item_name}** (`{clean_id}`) у {member.mention} сброшен на **1** уровень."
                    if is_reset
                    else f"🧪 Предмет **{item_name}** (`{clean_id}`) у {member.mention}: уровень **{cur_lvl} → {new_lvl}** (макс. {max_lvl})."
                )
                await interaction.edit_original_response(content=text)
            except Exception:
                await db.execute("ROLLBACK")
                raise

    @app_commands.command(
        name="special_admin",
        description="Управление каталогом особых предметов и выдача предметов игрокам",
    )
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(
        action="Действие: panel (панель), modal (форма), upsert, grant, revoke, delete",
        item_id="ID или точное название товара из магазина (от 1 до 64 символов)",
        name="Название предмета (если не задано, берётся из магазина)",
        description="Описание предмета (если не задано, берётся из магазина)",
        max_level="Максимальный уровень (по умолчанию 5)",
        base_cost="Базовая стоимость улучшения с 1 на 2 уровень",
        cost_multiplier="Множитель цены за уровень (например, 1.5)",
        effect_per_level="Значение эффекта за 1 уровень",
        effect_template="Шаблон эффекта с {value}, например: +{value}% к доходу от активностей",
        required_role="Роль, необходимая для работы/появления предмета (необязательно)",
        sprite="PNG-спрайт предмета (сохраняется в assets/special_items/<item_id>/level_<sprite_level>.png)",
        sprite_level="Для какого уровня сохранить спрайт (по умолчанию 1)",
        target_user="Игрок, которому нужно выдать или у которого забрать предмет",
        level="Уровень предмета при выдаче игроку (по умолчанию 1)",
    )
    @app_commands.choices(
        action=[
            app_commands.Choice(name="Панель управления (кнопки)", value="panel"),
            app_commands.Choice(name="Создать через модальное окно", value="modal"),
            app_commands.Choice(name="Создать / обновить через параметры", value="upsert"),
            app_commands.Choice(name="Выдать предмет игроку", value="grant"),
            app_commands.Choice(name="Забрать предмет у игрока", value="revoke"),
            app_commands.Choice(name="Удалить предмет из каталога", value="delete"),
        ]
    )
    async def special_admin_cmd(
        self,
        interaction: discord.Interaction,
        action: Optional[app_commands.Choice[str]] = None,
        item_id: Optional[str] = None,
        name: Optional[str] = None,
        description: Optional[str] = None,
        max_level: Optional[app_commands.Range[int, 1, 100]] = None,
        base_cost: Optional[app_commands.Range[int, 1, 1_000_000_000]] = None,
        cost_multiplier: Optional[app_commands.Range[float, 1.0, 10.0]] = None,
        effect_per_level: Optional[int] = None,
        effect_template: Optional[str] = None,
        required_role: Optional[discord.Role] = None,
        sprite: Optional[discord.Attachment] = None,
        sprite_level: Optional[app_commands.Range[int, 1, 100]] = 1,
        target_user: Optional[discord.Member] = None,
        level: Optional[app_commands.Range[int, 1, 100]] = None,
    ):
        chosen_action = action.value if action is not None else "panel"
        chosen_sprite_level = int(sprite_level or 1)

        if chosen_action == "panel":
            embed = discord.Embed(
                title="⚙️ Панель особых предметов",
                description="Нажмите **«Особые роли»**, чтобы посмотреть список ID всех особых ролей.",
                color=discord.Color.dark_gray(),
            )
            await interaction.response.send_message(
                embed=embed,
                view=SpecialAdminView(interaction.user.id),
                ephemeral=True,
            )
            return

        if chosen_action == "modal":
            if sprite is not None and not sprite.filename.lower().endswith(".png"):
                await interaction.response.send_message("Спрайт должен быть в формате `.png`.", ephemeral=True)
                return
            await interaction.response.send_modal(
                SpecialItemCreateModal(
                    interaction.user.id,
                    sprite=sprite,
                    sprite_level=chosen_sprite_level,
                )
            )
            return

        await interaction.response.defer(ephemeral=True)
        if not item_id:
            await interaction.edit_original_response(content="Укажите параметр `item_id`.")
            return

        raw_id = item_id.strip().lower()
        if not (1 <= len(raw_id) <= 64):
            await interaction.edit_original_response(content="Длина `item_id` должна быть от 1 до 64 символов.")
            return

        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT, isolation_level=None) as db:
            clean_id, shop_name, shop_desc = await resolve_target_item_id(db, raw_id)

        if chosen_action == "upsert":
            sprite_saved, sprite_err, saved_lvl = await _save_sprite_if_needed(
                clean_id,
                sprite,
                target_level=chosen_sprite_level,
            )
            if sprite_err is not None:
                await interaction.edit_original_response(content=sprite_err)
                return

            ok, msg = await _upsert_catalog_safe(
                clean_id=clean_id,
                name=name,
                description=description,
                max_level=int(max_level) if max_level is not None else None,
                base_cost=int(base_cost) if base_cost is not None else None,
                cost_multiplier=float(cost_multiplier) if cost_multiplier is not None else None,
                effect_per_level=effect_per_level,
                effect_template=effect_template,
                required_role_id=required_role.id if required_role is not None else None,
                shop_name=shop_name,
                shop_desc=shop_desc,
            )
            if ok and sprite_saved:
                msg = msg + f"\nСпрайт (ур. {saved_lvl}) сохранён: `assets/special_items/{clean_id}/level_{saved_lvl}.png`"
            await interaction.edit_original_response(content=msg)
            return

        if chosen_action == "grant":
            if target_user is None:
                await interaction.edit_original_response(content="Укажите игрока в параметре `target_user`.")
                return

            async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT, isolation_level=None) as db:
                async with db.execute("SELECT name, max_level FROM special_items_catalog WHERE item_id = ?", (clean_id,)) as cur:
                    cat_row = await cur.fetchone()

                if cat_row is None:
                    await interaction.edit_original_response(content=f"Предмет `{clean_id}` не найден в `special_items_catalog`.")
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

            await interaction.edit_original_response(
                content=f"Игроку {target_user.mention} выдан особый предмет **{item_name}** (`{clean_id}`, уровень **{grant_lvl}**)."
            )
            return

        if chosen_action == "revoke":
            if target_user is None:
                await interaction.edit_original_response(content="Укажите игрока в параметре `target_user`.")
                return

            async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT, isolation_level=None) as db:
                cur = await db.execute(
                    "DELETE FROM user_special_items WHERE user_id = ? AND item_id = ?",
                    (target_user.id, clean_id),
                )
                deleted = cur.rowcount

            if deleted:
                await interaction.edit_original_response(content=f"У игрока {target_user.mention} изъят особый предмет `{clean_id}`.")
            else:
                await interaction.edit_original_response(content=f"У игрока {target_user.mention} не было предмета `{clean_id}`.")
            return

        if chosen_action == "delete":
            async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT, isolation_level=None) as db:
                await db.execute("DELETE FROM user_special_items WHERE item_id = ?", (clean_id,))
                cur = await db.execute("DELETE FROM special_items_catalog WHERE item_id = ?", (clean_id,))
                deleted = cur.rowcount

            if deleted:
                await interaction.edit_original_response(content=f"Предмет `{clean_id}` удалён из каталога и инвентарей игроков.")
            else:
                await interaction.edit_original_response(content=f"Предмет `{clean_id}` не найден в каталоге.")

    @app_commands.command(
        name="set_item_level",
        description="[Тест] Просто задать точный уровень особому предмету (или сбросить)",
    )
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(
        item_id="ID или название предмета (например: 8, parasite или ID из каталога)",
        level="Какой уровень поставить (1..max_level)",
        target_user="Игрок (по умолчанию вы)",
        reset="Сбросить предмет на 1 уровень вместо установки level",
    )
    async def set_item_level_cmd(
        self,
        interaction: discord.Interaction,
        item_id: str,
        level: app_commands.Range[int, 1, 100],
        target_user: Optional[discord.Member] = None,
        reset: Optional[bool] = False,
    ):
        await interaction.response.defer(ephemeral=True)
        member = target_user or (interaction.user if isinstance(interaction.user, discord.Member) else None)
        if member is None:
            await interaction.edit_original_response(content="Не удалось определить игрока.")
            return

        raw_id = item_id.strip().lower()
        if not (1 <= len(raw_id) <= 64):
            await interaction.edit_original_response(content="Некорректный `item_id`.")
            return

        await self._apply_exact_level_or_reset(
            interaction=interaction,
            member=member,
            raw_id=raw_id,
            target_level=int(level),
            is_reset=bool(reset),
            remove_item=False,
        )

    @app_commands.command(
        name="special_test",
        description="[Тест] Лвл-ап, установка уровня или сброс особых предметов",
    )
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(
        action="Действие: levelup (+уровни), set_level (точный уровень), reset (сброс)",
        item_id="ID или название предмета (например: 8, parasite или ID из каталога)",
        target_user="Игрок, которому меняем предмет (по умолчанию вы)",
        step="На сколько уровней поднять при levelup (по умолчанию 1)",
        level="Точный уровень при set_level (1..max_level)",
        remove_item="Для обычных предметов при reset: удалить запись из инвентаря вместо сброса на 1 ур.",
    )
    @app_commands.choices(
        action=[
            app_commands.Choice(name="Лвл-ап (+уровни)", value="levelup"),
            app_commands.Choice(name="Задать уровень", value="set_level"),
            app_commands.Choice(name="Сбросить прогресс/уровень", value="reset"),
        ]
    )
    async def special_test_cmd(
        self,
        interaction: discord.Interaction,
        action: app_commands.Choice[str],
        item_id: str,
        target_user: Optional[discord.Member] = None,
        step: Optional[app_commands.Range[int, 1, 100]] = 1,
        level: Optional[app_commands.Range[int, 1, 100]] = None,
        remove_item: Optional[bool] = False,
    ):
        await interaction.response.defer(ephemeral=True)
        member = target_user or (interaction.user if isinstance(interaction.user, discord.Member) else None)
        if member is None:
            await interaction.edit_original_response(content="Не удалось определить игрока.")
            return

        raw_id = item_id.strip().lower()
        if not (1 <= len(raw_id) <= 64):
            await interaction.edit_original_response(content="Некорректный `item_id`.")
            return

        if action.value == "reset":
            await self._apply_exact_level_or_reset(
                interaction=interaction,
                member=member,
                raw_id=raw_id,
                target_level=1,
                is_reset=True,
                remove_item=bool(remove_item),
            )
            return

        if action.value == "set_level":
            if level is None:
                await interaction.edit_original_response(content="Укажите параметр `level`.")
                return
            await self._apply_exact_level_or_reset(
                interaction=interaction,
                member=member,
                raw_id=raw_id,
                target_level=int(level),
                is_reset=False,
            )
            return

        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT, isolation_level=None) as db:
            await parasite_manager.ensure_schema(db)
            await ensure_special_items_schema(db)
            await _ensure_parasite_l5_column(db)
            await db.execute("BEGIN IMMEDIATE")
            try:
                clean_id, shop_name, _ = await resolve_target_item_id(db, raw_id)

                async with db.execute(
                    "SELECT name, max_level FROM special_items_catalog WHERE lower(item_id) = lower(?)",
                    (clean_id,),
                ) as cur:
                    cat_row = await cur.fetchone()

                is_par = is_parasite_entry(clean_id, shop_name or (cat_row[0] if cat_row else None))
                if is_par:
                    clean_id = PARASITE_CATALOG_ID

                if cat_row is None and not is_par:
                    await db.execute("ROLLBACK")
                    await interaction.edit_original_response(
                        content=f"Предмет `{clean_id}` не найден в `special_items_catalog`."
                    )
                    return

                item_name = cat_row[0] if cat_row else "Паразит"
                max_lvl = 7 if is_par else int(cat_row[1] or 5)
                inc = int(step or 1)

                await db.execute("INSERT OR IGNORE INTO users (user_id, balance) VALUES (?, 0)", (member.id,))

                if is_par:
                    async with db.execute(
                        "SELECT COALESCE(parasite_earned, 0),par_floor FROM users WHERE user_id = ?",
                        (member.id,),
                    ) as cur:
                        p_row = await cur.fetchone()
                    cur_earned = int(p_row[0] or 0) if p_row else 0
                    cur_lvl = int(get_parasite_level_config(cur_earned,floor=p_row[1] if p_row else 0)["level"])
                    desired_lvl = max(1, min(max_lvl, cur_lvl + inc))
                    new_earned = max(cur_earned, _parasite_earned_for_level(desired_lvl, cur_earned))
                    actual_lvl = int(get_parasite_level_config(new_earned)["level"])

                    await db.execute("UPDATE users SET par_floor=0, parasite_earned = ? WHERE user_id = ?", (new_earned, member.id))
                    await db.execute(
                        """
                        INSERT INTO user_special_items (user_id, item_id, level)
                        VALUES (?, ?, ?)
                        ON CONFLICT(user_id, item_id) DO UPDATE SET level = excluded.level
                        """,
                        (member.id, PARASITE_CATALOG_ID, actual_lvl),
                    )
                    await db.execute("COMMIT")
                    await interaction.edit_original_response(
                        content=(
                            f"🧪 **[Тест — Паразит]** для {member.mention}: "
                            f"уровень **{cur_lvl} → {actual_lvl}** (насосано: **{new_earned:,}**)."
                        ).replace(",", " ")
                    )
                    return

                async with db.execute(
                    "SELECT level FROM user_special_items WHERE user_id = ? AND item_id = ?",
                    (member.id, clean_id),
                ) as cur:
                    u_item = await cur.fetchone()
                cur_lvl = int(u_item[0]) if u_item is not None else 0
                base_start = cur_lvl if cur_lvl > 0 else 1
                new_lvl = max(1, min(max_lvl, base_start + inc))

                await db.execute(
                    """
                    INSERT INTO user_special_items (user_id, item_id, level)
                    VALUES (?, ?, ?)
                    ON CONFLICT(user_id, item_id) DO UPDATE SET level = excluded.level
                    """,
                    (member.id, clean_id, new_lvl),
                )
                await db.execute("COMMIT")
                await interaction.edit_original_response(
                    content=(
                        f"🧪 **[Тест]** Предмет **{item_name}** (`{clean_id}`) у {member.mention}: "
                        f"уровень **{cur_lvl} → {new_lvl}** (макс. {max_lvl})."
                    )
                )
            except Exception:
                await db.execute("ROLLBACK")
                raise


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(SpecialItemsAdmin(bot))