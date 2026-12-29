from __future__ import annotations

import inspect
import math
import re
from pathlib import Path
from typing import Optional

import aiosqlite
import discord

from parasite_system import (
    PARASITE_LEVELS,
    PARASITE_ITEM_ID,
    PARASITE_ROLE_ID,
    get_parasite_level_config,
)
from special_items_gif import render_special_item_gif

ASSETS_DIR = Path(__file__).resolve().parent / "assets" / "special_items"
COIN_PATH = "assets/coin.png"
ITEM_ID_PATTERN = re.compile(r"^[a-z0-9_-]{1,64}$")
PARASITE_CATALOG_ID = str(PARASITE_ITEM_ID)
HUB_PAGE_SIZE = 6

PARASITE_LEVEL_DESCRIPTIONS = {
    lvl: f"Чат {ct} × {cp}% • Голос {vt} × {vp}%"
    for lvl,_,ct,cp,vt,vp,_,_ in PARASITE_LEVELS
}


def plural_targets(count: int) -> str:
    n = abs(int(count))
    if n % 10 == 1 and n % 100 != 11:
        return f"{n} цель"
    if 2 <= n % 10 <= 4 and not (12 <= n % 100 <= 14):
        return f"{n} цели"
    return f"{n} целей"


def calc_upgrade_cost(base_cost: int, cost_multiplier: float, current_level: int) -> int:
    return max(1, round(base_cost * (cost_multiplier ** max(0, current_level - 1))))


def format_effect(effect_template: str, effect_per_level: int, level: int) -> str:
    value = effect_per_level * level
    tpl = effect_template or "+{value}"
    if "{value}" in tpl:
        return tpl.format(value=value)
    return f"{tpl} ({value})"


def member_has_role_id(member: Optional[discord.abc.Snowflake], role_id: Optional[int]) -> bool:
    if not role_id or int(role_id) <= 0:
        return True
    if member is None:
        return False
    roles = getattr(member, "roles", None)
    if not roles:
        return False
    target_id = int(role_id)
    return any(getattr(r, "id", None) == target_id for r in roles)


async def get_vip_client_bonus_percent(
    db: aiosqlite.Connection,
    member_or_user_id: discord.Member | discord.User | int,
) -> int:
    """
    Возвращает бонус к множителю в процентах (база 20% / 1.2x на 1 ур. + шаг за уровень).
    Если у предмета в каталоге задан required_role_id — проверяет наличие этой роли у участника.
    """
    await ensure_special_items_schema(db)

    member: Optional[discord.Member] = member_or_user_id if isinstance(member_or_user_id, discord.Member) else None
    user_id = member.id if member is not None else int(member_or_user_id)

    async with db.execute(
        """
        SELECT COALESCE(u.level, 0), COALESCE(c.effect_per_level, 0), COALESCE(c.required_role_id, 0)
        FROM user_special_items u
        LEFT JOIN special_items_catalog c ON c.item_id = u.item_id
        WHERE u.user_id = ?
          AND (
              lower(trim(u.item_id)) IN ('vip_client', 'vip-клиент', 'вип-клиент', 'vip')
              OR lower(trim(COALESCE(c.name, ''))) LIKE '%вип-клиент%'
              OR lower(trim(COALESCE(c.name, ''))) LIKE '%vip-клиент%'
          )
        ORDER BY u.level DESC
        LIMIT 1
        """,
        (user_id,),
    ) as cur:
        row = await cur.fetchone()

    if row:
        level = max(0, int(row[0] or 0))
        per_level = max(0, int(row[1] or 0))
        req_role_id = int(row[2] or 0)

        if req_role_id > 0 and member is not None and not member_has_role_id(member, req_role_id):
            return 0
        if level <= 0:
            return 0
        return 20 + ((level - 1) * per_level)

    if member is not None:
        async with db.execute(
            """
            SELECT COALESCE(effect_per_level, 0), COALESCE(required_role_id, 0)
            FROM special_items_catalog
            WHERE COALESCE(required_role_id, 0) > 0
              AND (
                  lower(trim(item_id)) IN ('vip_client', 'vip-клиент', 'вип-клиент', 'vip')
                  OR lower(trim(COALESCE(name, ''))) LIKE '%вип-клиент%'
                  OR lower(trim(COALESCE(name, ''))) LIKE '%vip-клиент%'
              )
            LIMIT 1
            """
        ) as c_cur:
            c_row = await c_cur.fetchone()

        if c_row:
            per_level = max(0, int(c_row[0] or 0))
            req_role_id = int(c_row[1] or 0)
            if req_role_id > 0 and member_has_role_id(member, req_role_id):
                return 20 + ((1 - 1) * per_level)

    return 0


def resolve_item_asset(item_id: str, level: int) -> Optional[str]:
    item_dir = ASSETS_DIR / item_id
    lvl_sprite = item_dir / f"level_{level}.png"
    if lvl_sprite.is_file():
        return str(lvl_sprite)
    base_sprite = item_dir / "level_1.png"
    if base_sprite.is_file():
        return str(base_sprite)
    if item_id == PARASITE_CATALOG_ID:
        for alt_dir in (ASSETS_DIR / "parasite", ASSETS_DIR / "8"):
            alt_lvl = alt_dir / f"level_{level}.png"
            if alt_lvl.is_file():
                return str(alt_lvl)
            alt_base = alt_dir / "level_1.png"
            if alt_base.is_file():
                return str(alt_base)
    return None


def is_parasite_entry(item_id: str, name: str | None = None) -> bool:
    clean_id = (item_id or "").strip().lower()
    if clean_id in (PARASITE_CATALOG_ID, str(PARASITE_ROLE_ID), "parasite"):
        return True
    if name and "паразит" in name.strip().lower():
        return True
    return False


def format_parasite_current_effect(cfg: dict, parasite_earned: int, l5_mode: str = "hybrid") -> str:
    chat_targets = int(cfg.get("chat_targets") or 0)
    chat_pct = int(cfg.get("chat_pct") or 0)
    voice_targets = int(cfg.get("voice_targets") or 0)
    voice_pct = int(cfg.get("voice_pct") or 0)
    base = f"Чат {chat_targets} × {chat_pct}%"
    if voice_targets:
        base += f" • Голос {voice_targets} × {voice_pct}%"
    return f"{base} • Доход {parasite_earned:,}".replace(",", " ")


def format_parasite_next_effect(next_level: Optional[int], next_goal: Optional[int]) -> Optional[str]:
    if not next_level:
        return None
    desc = PARASITE_LEVEL_DESCRIPTIONS.get(next_level, f"Уровень {next_level}")
    if next_goal is not None:
        return f"{desc} (нужно {next_goal:,})".replace(",", " ")
    return desc


def call_render_gif(**kwargs):
    sig = inspect.signature(render_special_item_gif)
    accepted = {k: v for k, v in kwargs.items() if k in sig.parameters}
    return render_special_item_gif(**accepted)


def get_page_slice(items: list[dict], page: int, per_page: int = HUB_PAGE_SIZE) -> tuple[list[dict], int, int]:
    safe_per_page = max(1, int(per_page))
    total_items = len(items)
    total_pages = max(1, math.ceil(total_items / safe_per_page))
    cur_page = max(1, min(total_pages, int(page)))
    start = (cur_page - 1) * safe_per_page
    end = start + safe_per_page
    return items[start:end], cur_page, total_pages


async def find_shop_item(db: aiosqlite.Connection, raw_id: str) -> Optional[tuple[str, Optional[str], Optional[str]]]:
    async with db.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='shop_items'"
    ) as cur:
        if not await cur.fetchone():
            return None

    async with db.execute("PRAGMA table_info(shop_items)") as cur:
        cols = {row[1] for row in await cur.fetchall()}

    id_col = "id" if "id" in cols else ("item_id" if "item_id" in cols else None)
    name_col = "name" if "name" in cols else None
    desc_col = "description" if "description" in cols else None

    if id_col:
        sel = f"{id_col}, {name_col or 'NULL'}, {desc_col or 'NULL'}"
        async with db.execute(f"SELECT {sel} FROM shop_items WHERE lower({id_col}) = ?", (raw_id,)) as cur:
            row = await cur.fetchone()
        if row:
            return str(row[0]).strip().lower(), row[1], row[2]

    if name_col:
        sel = f"{id_col or name_col}, {name_col}, {desc_col or 'NULL'}"
        async with db.execute(f"SELECT {sel} FROM shop_items WHERE lower({name_col}) = ?", (raw_id,)) as cur:
            row = await cur.fetchone()
        if row:
            return str(row[0]).strip().lower(), row[1], row[2]

    return None


async def resolve_target_item_id(db: aiosqlite.Connection, raw_input: str) -> tuple[str, Optional[str], Optional[str]]:
    cleaned = raw_input.strip().lower()
    shop_match = await find_shop_item(db, cleaned)
    if shop_match:
        return shop_match
    return cleaned, None, None


async def ensure_special_items_schema(db: aiosqlite.Connection) -> None:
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
            effect_template TEXT,
            required_role_id INTEGER DEFAULT NULL
        )
        """
    )
    async with db.execute("PRAGMA table_info(special_items_catalog)") as cur:
        cols = {row[1] for row in await cur.fetchall()}
    if "required_role_id" not in cols:
        await db.execute("ALTER TABLE special_items_catalog ADD COLUMN required_role_id INTEGER DEFAULT NULL")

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
    await db.execute(
        """
        INSERT OR IGNORE INTO special_items_catalog (
            item_id, name, description, max_level, base_cost, cost_multiplier, effect_per_level, effect_template, required_role_id
        )
        VALUES (?, ?, ?, 7, 50000, 1.5, 10, ?, ?)
        """,
        (
            PARASITE_CATALOG_ID,
            "Паразит",
            "Когда выбранные игроки общаются, вы получаете монеты. Их баланс не уменьшается. Уровень растёт вместе с доходом.",
            "Процент с целей: {value}%",
            PARASITE_ROLE_ID,
        ),
    )


    from core.season import VIP
    await db.execute("""INSERT OR IGNORE INTO special_items_catalog
        (item_id,name,description,max_level,base_cost,cost_multiplier,effect_per_level,effect_template,required_role_id)
        SELECT 'vip_client','VIP-клиент','Получайте больше за /work, /daily и сообщения. Из нескольких ролей действует самая выгодная.',
        1,0,1,0,'+{value}% к базовой награде',?
        WHERE NOT EXISTS(SELECT 1 FROM special_items_catalog WHERE required_role_id=?)""",(VIP,VIP))


async def upsert_catalog_item(
    *,
    db_path,
    db_timeout: float,
    clean_id: str,
    name: Optional[str],
    description: Optional[str],
    max_level: Optional[int],
    base_cost: Optional[int],
    cost_multiplier: Optional[float],
    effect_per_level: Optional[int],
    effect_template: Optional[str],
    required_role_id: Optional[int] = None,
    shop_name: Optional[str] = None,
    shop_desc: Optional[str] = None,
) -> tuple[bool, str]:
    async with aiosqlite.connect(db_path, timeout=db_timeout) as db:
        await ensure_special_items_schema(db)
        async with db.execute(
            """
            SELECT name, description, max_level, base_cost, cost_multiplier, effect_per_level, effect_template, required_role_id
            FROM special_items_catalog
            WHERE item_id = ?
            """,
            (clean_id,),
        ) as cur:
            existing = await cur.fetchone()

        fallback_name = name or shop_name
        fallback_desc = description or shop_desc

        if existing is None:
            missing = [
                field
                for field, val in (
                    ("name", fallback_name),
                    ("description", fallback_desc),
                    ("base_cost", base_cost),
                    ("effect_per_level", effect_per_level),
                    ("effect_template", effect_template),
                )
                if val is None
            ]
            if missing:
                return False, f"Для создания нового предмета укажите обязательные параметры: {', '.join(missing)}."
            final_name = fallback_name.strip()
            final_desc = fallback_desc.strip()
            final_max = max(1, min(100, int(max_level if max_level is not None else 5)))
            final_cost = max(1, int(base_cost))
            final_mult = max(1.0, min(10.0, float(cost_multiplier if cost_multiplier is not None else 1.5)))
            final_eff = int(effect_per_level)
            final_tpl = effect_template.strip()
            final_role_id = int(required_role_id) if required_role_id and int(required_role_id) > 0 else None
        else:
            final_name = name.strip() if name is not None else existing[0]
            final_desc = description.strip() if description is not None else existing[1]
            final_max = max(1, min(100, int(max_level if max_level is not None else existing[2])))
            final_cost = max(1, int(base_cost if base_cost is not None else existing[3]))
            final_mult = max(1.0, min(10.0, float(cost_multiplier if cost_multiplier is not None else existing[4])))
            final_eff = int(effect_per_level if effect_per_level is not None else existing[5])
            final_tpl = effect_template.strip() if effect_template is not None else existing[6]
            if required_role_id is not None:
                final_role_id = int(required_role_id) if int(required_role_id) > 0 else None
            else:
                final_role_id = existing[7]

        await db.execute(
            """
            INSERT INTO special_items_catalog (
                item_id, name, description, max_level, base_cost, cost_multiplier, effect_per_level, effect_template, required_role_id
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(item_id) DO UPDATE SET
                name = excluded.name,
                description = excluded.description,
                max_level = excluded.max_level,
                base_cost = excluded.base_cost,
                cost_multiplier = excluded.cost_multiplier,
                effect_per_level = excluded.effect_per_level,
                effect_template = excluded.effect_template,
                required_role_id = excluded.required_role_id
            """,
            (clean_id, final_name, final_desc, final_max, final_cost, final_mult, final_eff, final_tpl, final_role_id),
        )
        await db.commit()

    nl = "\n"
    role_part = f", роль: `<@&{final_role_id}>`" if final_role_id else ""
    summary = (
        f"Предмет **{final_name}** (`{clean_id}`) сохранён в каталоге."
        + nl
        + f"Макс. уровень: **{final_max}**, базовая цена: **{final_cost:,}** (×{final_mult}), "
        + f"эффект: `{final_tpl}` (шаг `{final_eff}`){role_part}."
    ).replace(",", " ")
    return True, summary


def build_parasite_item_payload(
    *,
    item_id: str,
    name: Optional[str],
    description: Optional[str],
    base_cost: Optional[int],
    cost_multiplier: Optional[float],
    effect_template: Optional[str],
    balance: int,
    parasite_earned: int,
    floor: int = 0,
    l5_mode: str = "hybrid",
    victims: Optional[list[dict]] = None,
    active_targets: Optional[list[dict]] = None,
) -> dict:
    clean_mode = (l5_mode or "hybrid").strip().lower()
    cfg = get_parasite_level_config(parasite_earned, l5_mode=clean_mode,floor=floor)
    return {
        "item_id": item_id,
        "level": int(cfg["level"]),
        "name": name or "Паразит",
        "description": "Когда выбранные игроки общаются, вы получаете монеты. Их баланс не уменьшается. Уровень растёт вместе с доходом.",
        "max_level": 7,
        "base_cost": int(base_cost or 50000),
        "cost_multiplier": float(cost_multiplier or 1.5),
        "effect_per_level": int(cfg["chat_pct"] or cfg["voice_pct"] or 10),
        "effect_template": effect_template or "Процент с целей: {value}%",
        "balance": balance,
        "is_parasite": True,
        "theme": "green",
        "parasite_earned": parasite_earned,
        "l5_mode": cfg["l5_mode"],
        "next_level_earned": cfg["next_level_earned"],
        "victims": victims or [],
        "active_targets": active_targets or [],
    }