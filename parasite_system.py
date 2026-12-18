from __future__ import annotations

import random
import time
from datetime import datetime, timezone
from typing import Optional

import aiosqlite
import discord

from core.config import DB_PATH, DB_TIMEOUT

PARASITE_ITEM_ID = 8
PARASITE_ROLE_ID = 1575191283243425962
VICTIM_ID = 743045383764049962

PARASITE_CHAT_MSG_MIN = 140
PARASITE_CHAT_MSG_MAX = 220
PARASITE_CRIT_CHANCE = 12.0  # % шанс удвоить срез с цели
PARASITE_CRIT_MULT = 2

RANDOM_TARGET_TTL = 3600  # перебор случайных целей раз в час

# (level, min_earned, chat_targets, chat_pct, voice_targets, voice_pct, can_pick, can_switch_mode)
PARASITE_LEVELS = [
    (1, 0,       1, 55, 0,  0,  False, False),
    (2, 5_000,   2, 38, 0,  0,  False, False),
    (3, 15_000,  3, 30, 0,  0,  False, False),
    (4, 35_000,  3, 32, 2,  20, True,  False),
    (5, 75_000,  3, 35, 3,  28, True,  True),
]


def _today_key() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def has_parasite_role(member: Optional[discord.abc.Snowflake]) -> bool:
    if member is None:
        return False
    roles = getattr(member, "roles", None)
    if not roles:
        return False
    return any(getattr(r, "id", None) == PARASITE_ROLE_ID for r in roles)


def is_parasite_item(item_id: object, name: Optional[str] = None) -> bool:
    clean_id = str(item_id or "").strip().lower()
    if clean_id in (str(PARASITE_ITEM_ID), str(PARASITE_ROLE_ID), "parasite"):
        return True
    if name and "паразит" in str(name).strip().lower():
        return True
    return False


def get_parasite_level_config(earned: int, l5_mode: str = "hybrid") -> dict:
    val = max(0, int(earned or 0))
    current = PARASITE_LEVELS[0]
    next_row = None

    for idx, row in enumerate(PARASITE_LEVELS):
        if val >= row[1]:
            current = row
            next_row = PARASITE_LEVELS[idx + 1] if idx + 1 < len(PARASITE_LEVELS) else None
        else:
            break

    level = current[0]
    chat_targets = current[2]
    chat_pct = current[3]
    voice_targets = current[4]
    voice_pct = current[5]
    can_pick = current[6]
    can_switch_mode = current[7]
    active_mode = (l5_mode or "hybrid").strip().lower()

    if level == 5:
        if active_mode in ("five_chat", "5_chat", "chat_5", "voice"):
            active_mode = "five_chat"
            chat_targets = 5
            chat_pct = 26
            voice_targets = 0
            voice_pct = 0
        else:
            active_mode = "hybrid"
            chat_targets = 3
            chat_pct = 35
            voice_targets = 3
            voice_pct = 28

    return {
        "level": level,
        "min_earned": current[1],
        "chat_targets": chat_targets,
        "chat_pct": chat_pct,
        "voice_targets": voice_targets,
        "voice_pct": voice_pct,
        "can_pick": can_pick,
        "can_switch_mode": can_switch_mode,
        "l5_mode": active_mode,
        "next_level": next_row[0] if next_row else None,
        "next_level_earned": next_row[1] if next_row else None,
    }


class ParasiteManager:
    def __init__(self):
        self._schema_ready = False
        # owner_id -> (expires_at, [target_user_ids])
        self._random_cache: dict[int, tuple[float, list[int]]] = {}
        # guild_id -> (expires_at, [member_ids_with_role])
        self._role_holders_cache: dict[int, tuple[float, list[int]]] = {}

    async def ensure_schema(self, db: aiosqlite.Connection) -> None:
        if self._schema_ready:
            return
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS parasite_settings (
                user_id INTEGER PRIMARY KEY,
                l5_mode TEXT NOT NULL DEFAULT 'hybrid',
                ready INTEGER NOT NULL DEFAULT 1
            )
            """
        )
        async with db.execute("PRAGMA table_info(parasite_settings)") as cur:
            cols = {row[1] for row in await cur.fetchall()}
        if "ready" not in cols:
            await db.execute("ALTER TABLE parasite_settings ADD COLUMN ready INTEGER NOT NULL DEFAULT 1")
        if "l5_mode" not in cols:
            await db.execute("ALTER TABLE parasite_settings ADD COLUMN l5_mode TEXT NOT NULL DEFAULT 'hybrid'")

        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS parasite_targets (
                owner_id INTEGER NOT NULL,
                target_id INTEGER NOT NULL,
                slot INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (owner_id, target_id)
            )
            """
        )
        async with db.execute("PRAGMA table_info(parasite_targets)") as cur:
            t_cols = {row[1] for row in await cur.fetchall()}
        if "slot" not in t_cols:
            await db.execute("ALTER TABLE parasite_targets ADD COLUMN slot INTEGER NOT NULL DEFAULT 0")

        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS parasite_chat_activity (
                day_key TEXT NOT NULL,
                user_id INTEGER NOT NULL,
                PRIMARY KEY (day_key, user_id)
            )
            """
        )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS parasite_victims (
                owner_id INTEGER NOT NULL,
                victim_id INTEGER NOT NULL,
                total_stolen INTEGER NOT NULL DEFAULT 0,
                chat_stolen INTEGER NOT NULL DEFAULT 0,
                voice_stolen INTEGER NOT NULL DEFAULT 0,
                hits INTEGER NOT NULL DEFAULT 0,
                last_stolen_at INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (owner_id, victim_id)
            )
            """
        )
        async with db.execute("PRAGMA table_info(parasite_victims)") as cur:
            v_info = await cur.fetchall()
        v_cols = {row[1] for row in v_info}
        for col_name, ddl in (
            ("total_stolen", "ALTER TABLE parasite_victims ADD COLUMN total_stolen INTEGER NOT NULL DEFAULT 0"),
            ("chat_stolen", "ALTER TABLE parasite_victims ADD COLUMN chat_stolen INTEGER NOT NULL DEFAULT 0"),
            ("voice_stolen", "ALTER TABLE parasite_victims ADD COLUMN voice_stolen INTEGER NOT NULL DEFAULT 0"),
            ("hits", "ALTER TABLE parasite_victims ADD COLUMN hits INTEGER NOT NULL DEFAULT 0"),
            ("last_stolen_at", "ALTER TABLE parasite_victims ADD COLUMN last_stolen_at INTEGER NOT NULL DEFAULT 0"),
        ):
            if col_name not in v_cols:
                await db.execute(ddl)

        self._schema_ready = True

    async def mark_owner_ready(self, db: aiosqlite.Connection, user_id: int) -> None:
        if not user_id or user_id <= 0:
            return
        await self.ensure_schema(db)
        await db.execute(
            """
            INSERT INTO parasite_settings (user_id, l5_mode, ready)
            VALUES (?, 'hybrid', 1)
            ON CONFLICT(user_id) DO UPDATE SET ready = 1
            """,
            (int(user_id),),
        )
        self._role_holders_cache.clear()

    async def record_chat_message(self, user_id: int) -> None:
        if not user_id or user_id <= 0:
            return
        day = _today_key()
        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT, isolation_level=None) as db:
            await self.ensure_schema(db)
            await db.execute(
                """
                INSERT OR IGNORE INTO parasite_chat_activity (day_key, user_id)
                VALUES (?, ?)
                """,
                (day, int(user_id)),
            )
            await db.execute(
                "DELETE FROM parasite_chat_activity WHERE day_key != ?",
                (day,),
            )

    async def get_today_chat_user_ids(self, db: aiosqlite.Connection) -> set[int]:
        await self.ensure_schema(db)
        day = _today_key()
        async with db.execute(
            "SELECT user_id FROM parasite_chat_activity WHERE day_key = ?",
            (day,),
        ) as cur:
            rows = await cur.fetchall()
        return {int(r[0]) for r in rows if r and r[0] is not None}

    async def record_victim_theft(
        self,
        db: aiosqlite.Connection,
        owner_id: int,
        victim_id: int,
        amount: int,
        source_type: str,
    ) -> None:
        if amount <= 0:
            return
        await self.ensure_schema(db)
        chat_add = int(amount) if source_type == "chat" else 0
        voice_add = int(amount) if source_type == "voice" else 0
        now_ts = int(time.time())
        oid = int(owner_id)
        vid = int(victim_id)
        amt = int(amount)

        async with db.execute(
            """
            SELECT COALESCE(total_stolen, 0), COALESCE(chat_stolen, 0), COALESCE(voice_stolen, 0), COALESCE(hits, 0)
            FROM parasite_victims
            WHERE owner_id = ? AND victim_id = ?
            """,
            (oid, vid),
        ) as cur:
            existing = await cur.fetchone()

        if existing:
            new_total = int(existing[0] or 0) + amt
            new_chat = int(existing[1] or 0) + chat_add
            new_voice = int(existing[2] or 0) + voice_add
            new_hits = int(existing[3] or 0) + 1
            await db.execute(
                """
                UPDATE parasite_victims
                SET total_stolen = ?,
                    chat_stolen = ?,
                    voice_stolen = ?,
                    hits = ?,
                    last_stolen_at = ?
                WHERE owner_id = ? AND victim_id = ?
                """,
                (new_total, new_chat, new_voice, new_hits, now_ts, oid, vid),
            )
        else:
            await db.execute(
                """
                INSERT INTO parasite_victims (
                    owner_id, victim_id, total_stolen, chat_stolen, voice_stolen, hits, last_stolen_at
                )
                VALUES (?, ?, ?, ?, ?, 1, ?)
                """,
                (oid, vid, amt, chat_add, voice_add, now_ts),
            )

    async def get_recent_victims(
        self,
        db: aiosqlite.Connection,
        owner_id: int,
        limit: int = 10,
    ) -> list[dict]:
        await self.ensure_schema(db)
        async with db.execute(
            """
            SELECT
                victim_id,
                COALESCE(total_stolen, 0),
                COALESCE(chat_stolen, 0),
                COALESCE(voice_stolen, 0),
                COALESCE(hits, 0),
                COALESCE(last_stolen_at, 0)
            FROM parasite_victims
            WHERE owner_id = ?
            ORDER BY COALESCE(total_stolen, 0) DESC, COALESCE(last_stolen_at, 0) DESC
            LIMIT ?
            """,
            (int(owner_id), max(1, int(limit))),
        ) as cur:
            rows = await cur.fetchall()
        return [
            {
                "victim_id": int(r[0]),
                "total_stolen": int(r[1] or 0),
                "chat_stolen": int(r[2] or 0),
                "voice_stolen": int(r[3] or 0),
                "hits": int(r[4] or 0),
                "last_stolen_at": int(r[5] or 0),
            }
            for r in rows
        ]

    async def get_l5_mode(self, db: aiosqlite.Connection, user_id: int) -> str:
        await self.ensure_schema(db)
        async with db.execute(
            "SELECT l5_mode FROM parasite_settings WHERE user_id = ?",
            (user_id,),
        ) as cur:
            row = await cur.fetchone()
        val = (row[0] if row and row[0] else "hybrid").strip().lower()
        return "five_chat" if val in ("five_chat", "5_chat", "chat_5", "voice") else "hybrid"

    async def set_l5_mode(self, db: aiosqlite.Connection, user_id: int, mode: str) -> str:
        await self.ensure_schema(db)
        clean_mode = "five_chat" if mode in ("five_chat", "5_chat", "chat_5", "voice") else "hybrid"
        await db.execute(
            """
            INSERT INTO parasite_settings (user_id, l5_mode, ready)
            VALUES (?, ?, 1)
            ON CONFLICT(user_id) DO UPDATE SET l5_mode = excluded.l5_mode
            """,
            (user_id, clean_mode),
        )
        return clean_mode

    async def get_custom_targets(self, db: aiosqlite.Connection, owner_id: int) -> list[int]:
        await self.ensure_schema(db)
        async with db.execute(
            "SELECT target_id FROM parasite_targets WHERE owner_id = ? ORDER BY COALESCE(slot, 0) ASC, target_id ASC",
            (owner_id,),
        ) as cur:
            rows = await cur.fetchall()
        return [int(r[0]) for r in rows]

    async def set_custom_targets(self, db: aiosqlite.Connection, owner_id: int, target_ids: list[int]) -> list[int]:
        await self.ensure_schema(db)
        cleaned: list[int] = []
        for tid in target_ids:
            if tid and tid != owner_id and tid not in cleaned:
                cleaned.append(int(tid))

        await db.execute("DELETE FROM parasite_targets WHERE owner_id = ?", (owner_id,))
        for slot, tid in enumerate(cleaned):
            await db.execute(
                "INSERT INTO parasite_targets (owner_id, target_id, slot) VALUES (?, ?, ?)",
                (owner_id, tid, slot),
            )
        self._random_cache.pop(owner_id, None)
        return cleaned

    def reroll_random_targets(self, owner_id: int) -> None:
        self._random_cache.pop(owner_id, None)

    def _get_random_pool(
        self,
        guild: Optional[discord.Guild],
        owner_id: int,
        exclude_ids: set[int],
        need_count: int,
        today_active_ids: Optional[set[int]] = None,
    ) -> list[int]:
        if need_count <= 0 or guild is None:
            return []

        active_set = today_active_ids if today_active_ids is not None else set()
        if not active_set:
            return []

        now = time.monotonic()
        cached = self._random_cache.get(owner_id)
        if cached and cached[0] > now:
            pool = [uid for uid in cached[1] if uid not in exclude_ids and uid != owner_id and uid in active_set]
            if len(pool) >= need_count:
                return pool[:need_count]

        candidates = [
            m.id
            for m in guild.members
            if not m.bot
            and m.id != owner_id
            and m.id not in exclude_ids
            and m.id in active_set
        ]
        random.shuffle(candidates)
        self._random_cache[owner_id] = (now + RANDOM_TARGET_TTL, candidates)
        return candidates[:need_count]

    async def resolve_targets_for_owner(
        self,
        db: aiosqlite.Connection,
        guild: Optional[discord.Guild],
        owner_id: int,
        cfg: dict,
        mode: str = "hybrid",
    ) -> list[int]:
        limit = max(int(cfg.get("chat_targets") or 0), int(cfg.get("voice_targets") or 0))
        if limit <= 0:
            return []

        targets: list[int] = []
        if VICTIM_ID != owner_id:
            targets.append(VICTIM_ID)

        if cfg["can_pick"] and len(targets) < limit:
            custom = await self.get_custom_targets(db, owner_id)
            for uid in custom:
                if uid != owner_id and uid not in targets:
                    targets.append(uid)
                    if len(targets) >= limit:
                        break

        if len(targets) < limit:
            today_active_ids = await self.get_today_chat_user_ids(db)
            rand_ids = self._get_random_pool(
                guild=guild,
                owner_id=owner_id,
                exclude_ids=set(targets),
                need_count=limit - len(targets),
                today_active_ids=today_active_ids,
            )
            targets.extend(rand_ids)

        return targets[:limit]

    async def get_active_targets_detail(
        self,
        db: aiosqlite.Connection,
        guild: Optional[discord.Guild],
        owner_id: int,
        cfg: dict,
        mode: str = "hybrid",
    ) -> list[dict]:
        limit = max(int(cfg.get("chat_targets") or 0), int(cfg.get("voice_targets") or 0))
        if limit <= 0:
            return []

        result: list[dict] = []
        seen: set[int] = set()

        if VICTIM_ID != owner_id and len(result) < limit:
            result.append({"user_id": VICTIM_ID, "kind": "базовая"})
            seen.add(VICTIM_ID)

        if cfg["can_pick"] and len(result) < limit:
            custom = await self.get_custom_targets(db, owner_id)
            for uid in custom:
                if uid != owner_id and uid not in seen:
                    result.append({"user_id": uid, "kind": "ручная"})
                    seen.add(uid)
                    if len(result) >= limit:
                        break

        if len(result) < limit:
            today_active_ids = await self.get_today_chat_user_ids(db)
            rand_ids = self._get_random_pool(
                guild=guild,
                owner_id=owner_id,
                exclude_ids=seen,
                need_count=limit - len(result),
                today_active_ids=today_active_ids,
            )
            for uid in rand_ids:
                if uid not in seen:
                    result.append({"user_id": uid, "kind": "сегодня из чата"})
                    seen.add(uid)
                    if len(result) >= limit:
                        break

        return result[:limit]

    async def _get_candidate_owner_ids(self, db: aiosqlite.Connection, guild: discord.Guild) -> list[int]:
        """Собирает ID потенциальных владельцев роли из кэша гильдии и БД."""
        ids: set[int] = {m.id for m in guild.members if not m.bot and has_parasite_role(m)}

        for table, col in (
            ("parasite_settings", "user_id"),
            ("parasite_targets", "owner_id"),
            ("parasite_victims", "owner_id"),
        ):
            async with db.execute(f"SELECT DISTINCT {col} FROM {table}") as cur:
                rows = await cur.fetchall()
            for r in rows:
                if r and r[0]:
                    ids.add(int(r[0]))

        async with db.execute("SELECT DISTINCT user_id FROM users WHERE COALESCE(has_parasite_role_ever, 0) = 1") as cur:
            rows = await cur.fetchall()
        for r in rows:
            if r and r[0]:
                ids.add(int(r[0]))

        return list(ids)

    async def _resolve_role_member(self, guild: discord.Guild, user_id: int) -> Optional[discord.Member]:
        member = guild.get_member(user_id)
        if member is None:
            try:
                member = await guild.fetch_member(user_id)
            except discord.HTTPException:
                return None
        if member and not member.bot and has_parasite_role(member):
            return member
        return None

    async def collect_payouts(
        self,
        guild: Optional[discord.Guild],
        source_user_id: int,
        base_reward: int,
        source_type: str,  # "chat" или "voice"
    ) -> list[tuple[int, int]]:
        """Возвращает [(parasite_owner_id, share_amount), ...] только для участников с ролью PARASITE_ROLE_ID."""
        if not guild or source_type not in ("chat", "voice"):
            return []

        if source_type == "chat":
            effective_base = random.randint(PARASITE_CHAT_MSG_MIN, PARASITE_CHAT_MSG_MAX)
        else:
            effective_base = int(base_reward or 0)

        if effective_base <= 0:
            return []

        payouts: list[tuple[int, int]] = []

        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT, isolation_level=None) as db:
            await self.ensure_schema(db)

            now_mono = time.monotonic()
            cached_holders = self._role_holders_cache.get(guild.id)
            if cached_holders and cached_holders[0] > now_mono:
                holder_ids = cached_holders[1]
            else:
                candidate_ids = await self._get_candidate_owner_ids(db, guild)
                holder_ids = []
                for uid in candidate_ids:
                    if uid == source_user_id:
                        continue
                    m = await self._resolve_role_member(guild, uid)
                    if m is not None:
                        holder_ids.append(m.id)
                self._role_holders_cache[guild.id] = (now_mono + 15.0, holder_ids)

            for owner_id in holder_ids:
                if owner_id == source_user_id:
                    continue

                await db.execute("INSERT OR IGNORE INTO users (user_id, balance, bank_balance) VALUES (?, 0, 0)", (owner_id,))
                async with db.execute(
                    "SELECT COALESCE(parasite_earned, 0) FROM users WHERE user_id = ?",
                    (owner_id,),
                ) as cur:
                    row = await cur.fetchone()
                parasite_earned = int(row[0] or 0) if row else 0
                l5_mode = await self.get_l5_mode(db, owner_id)
                cfg = get_parasite_level_config(parasite_earned, l5_mode=l5_mode)

                if source_type == "voice":
                    pct = int(cfg.get("voice_pct") or 0)
                    limit = int(cfg.get("voice_targets") or 0)
                else:
                    pct = int(cfg.get("chat_pct") or 0)
                    limit = int(cfg.get("chat_targets") or 0)

                if pct <= 0 or limit <= 0:
                    continue

                all_targets = await self.resolve_targets_for_owner(
                    db=db,
                    guild=guild,
                    owner_id=owner_id,
                    cfg=cfg,
                    mode=l5_mode,
                )
                active_targets = all_targets[:limit]
                if source_user_id in active_targets:
                    share = max(1, (effective_base * pct) // 100)
                    if PARASITE_CRIT_CHANCE > 0 and random.uniform(0, 100) <= PARASITE_CRIT_CHANCE:
                        share *= PARASITE_CRIT_MULT
                    payouts.append((owner_id, share))
                    await self.record_victim_theft(
                        db=db,
                        owner_id=owner_id,
                        victim_id=source_user_id,
                        amount=share,
                        source_type=source_type,
                    )

        return payouts


parasite_manager = ParasiteManager()