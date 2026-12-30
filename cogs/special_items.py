from __future__ import annotations

import asyncio
import io
import logging
from core.season import COIN
import time
from typing import Optional

import aiosqlite
import discord
from discord import app_commands
from discord.ext import commands

from core.config import DB_PATH, DB_TIMEOUT
from parasite_system import get_parasite_level_config, has_parasite_role, parasite_manager
from special_items_common import (
    ASSETS_DIR,
    COIN_PATH,
    PARASITE_CATALOG_ID,
    build_parasite_item_payload,
    calc_upgrade_cost,
    call_render_gif,
    ensure_special_items_schema,
    format_effect,
    format_parasite_current_effect,
    format_parasite_next_effect,
    is_parasite_entry,
    member_has_role_id,
    resolve_item_asset,
)

log = logging.getLogger("ecothea")

_GIF_CACHE: dict[tuple, tuple[float, bytes]] = {}
_GIF_CACHE_TTL = 120.0
_GIF_CACHE_MAX = 64


def _get_cached_gif(key: tuple) -> Optional[bytes]:
    now = time.monotonic()
    entry = _GIF_CACHE.get(key)
    if entry is None:
        return None
    ts, raw = entry
    if now - ts > _GIF_CACHE_TTL:
        _GIF_CACHE.pop(key, None)
        return None
    return raw


def _put_cached_gif(key: tuple, raw: bytes) -> None:
    if not raw:
        return
    now = time.monotonic()
    if len(_GIF_CACHE) >= _GIF_CACHE_MAX:
        expired = [k for k, (ts, _) in _GIF_CACHE.items() if now - ts > _GIF_CACHE_TTL]
        for k in expired:
            _GIF_CACHE.pop(k, None)
        while len(_GIF_CACHE) >= _GIF_CACHE_MAX:
            oldest_key = next(iter(_GIF_CACHE))
            _GIF_CACHE.pop(oldest_key, None)
    _GIF_CACHE[key] = (now, raw)


def _is_vip_client_item(item: dict) -> bool:
    iid = str(item.get("item_id") or "").strip().lower()
    iname = str(item.get("name") or "").strip().lower()
    return (
        iid in ("vip_client", "vip-клиент", "вип-клиент", "vip")
        or "вип-клиент" in iname
        or "vip-клиент" in iname
    )


def _format_vip_effect(item: dict, level: int) -> str:
    per_level = max(0, int(item.get("effect_per_level") or 0))
    bonus = 20 + max(0, int(level) - 1) * per_level
    tpl = item.get("effect_template") or "+{value}% к множителю"
    if "{value}" in tpl:
        return tpl.format(value=bonus)
    return f"+{bonus}% к множителю"


def _member_label(guild: Optional[discord.Guild], user_id: int) -> str:
    if guild is not None:
        m = guild.get_member(user_id)
        if m is not None:
            return f"**{m.display_name}** (`{user_id}`)"
    return f"`{user_id}`"


class ParasiteTargetsPickerView(discord.ui.View):
    def __init__(
        self,
        *,
        owner_id: int,
        guild_id: Optional[int],
        max_picks: int,
        parent_view: Optional["SpecialItemsView"] = None,
    ):
        super().__init__(timeout=120)
        self.owner_id = owner_id
        self.guild_id = guild_id
        self.max_picks = max(1, min(5, int(max_picks or 3)))
        self.parent_view = parent_view

        self.user_select = discord.ui.UserSelect(
            placeholder=f"Выберите до {self.max_picks} целей вручную...",
            min_values=1,
            max_values=self.max_picks,
            row=0,
        )
        self.user_select.callback = self._on_select_users
        self.add_item(self.user_select)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                "Это меню выбора целей принадлежит другому игроку.",
                ephemeral=True,
            )
            return False
        return True

    async def _save_targets(
        self,
        interaction: discord.Interaction,
        target_ids: list[int],
        *,
        reroll: bool = False,
    ) -> None:
        await interaction.response.defer(ephemeral=True)

        guild = (
            self.parent_view.cog.bot.get_guild(self.guild_id)
            if (self.parent_view and self.parent_view.cog and self.guild_id)
            else interaction.guild
        )

        filtered: list[int] = []
        for uid in target_ids:
            if uid == self.owner_id:
                continue
            member = guild.get_member(uid) if guild else None
            if member and member.bot:
                continue
            if uid not in filtered:
                filtered.append(uid)

        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT, isolation_level=None) as db:
            await parasite_manager.ensure_schema(db)
            await db.execute("BEGIN IMMEDIATE")
            try:
                saved = await parasite_manager.set_custom_targets(db, self.owner_id, filtered[: self.max_picks])
                if reroll:
                    parasite_manager.reroll_random_targets(self.owner_id)
                await db.execute("COMMIT")
            except Exception:
                await db.execute("ROLLBACK")
                raise

        if self.parent_view is not None:
            await self.parent_view.refresh_state()

        if saved:
            listed = "\n".join(f"{i + 1}. {_member_label(guild, uid)}" for i, uid in enumerate(saved))
            msg = f"✅ Ручные цели Паразита сохранены:\n{listed}"
        else:
            active_now = (
                self.parent_view.current.get("active_targets") or []
                if (self.parent_view and self.parent_view.items)
                else []
            )
            if active_now:
                listed = "\n".join(
                    f"{i + 1}. {_member_label(guild, int(t['user_id']))} - *{t.get('kind', 'цель')}*"
                    for i, t in enumerate(active_now)
                )
                msg = f"🎲 Включён случайный выбор из активных сегодня:\n{listed}"
            else:
                msg = "🎲 Включён случайный выбор из активных сегодня (пока недостаточно активных участников в чате)."

        await interaction.edit_original_response(content=msg, view=None)

    async def _on_select_users(self, interaction: discord.Interaction) -> None:
        chosen_ids = [int(u.id) for u in self.user_select.values]
        await self._save_targets(interaction, chosen_ids, reroll=False)

    @discord.ui.button(
        label="Случайные из активных",
        style=discord.ButtonStyle.secondary,
        emoji="🎲",
        row=1,
    )
    async def random_active_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._save_targets(interaction, [], reroll=True)


class SpecialItemsView(discord.ui.View):
    def __init__(
        self,
        author_id: int,
        items: list[dict],
        index: int = 0,
        cog: Optional["SpecialItems"] = None,
    ):
        super().__init__(timeout=180)
        self.author_id = author_id
        self.items = items
        self.index = index % max(1, len(items))
        self.cog = cog
        self.message: Optional[discord.Message] = None
        self._rebuild_components()

    @property
    def current(self) -> dict:
        return self.items[self.index]

    def _rebuild_components(self) -> None:
        self.clear_items()
        if not self.items:
            return

        item = self.current
        is_par = bool(item.get("is_parasite"))
        is_max = item["level"] >= item["max_level"]

        if is_par:
            if is_max:
                up_label = "Макс. ур. (7)"
                up_style = discord.ButtonStyle.secondary
                up_disabled = True
            else:
                up_label = "Как повысить уровень"
                up_style = discord.ButtonStyle.secondary
                up_disabled = False

            up_btn = discord.ui.Button(label=up_label, style=up_style, disabled=up_disabled, row=0)
            up_btn.callback = self._on_upgrade
            self.add_item(up_btn)

            targets_btn = discord.ui.Button(label="Мои цели", style=discord.ButtonStyle.secondary, row=0)
            targets_btn.callback = self._on_targets
            self.add_item(targets_btn)

            can_pick_now = bool(item.get("can_pick"))
            pick_btn = discord.ui.Button(
                label="Сменить цели" if can_pick_now else "Выбор с ур. 4",
                disabled=not can_pick_now,
                style=discord.ButtonStyle.primary if can_pick_now else discord.ButtonStyle.secondary,
                row=0,
            )
            pick_btn.callback = self._on_pick_targets
            self.add_item(pick_btn)

            is_lvl5 = int(item.get("level") or 0) >= 5
            cur_mode = item.get("l5_mode") or "hybrid"
            if is_lvl5:
                l5_label = "Включить чат и голос" if cur_mode == "five_chat" else "Только чат"
            else:
                l5_label = "Режим с ур. 5"
            l5_btn = discord.ui.Button(
                label=l5_label,
                style=discord.ButtonStyle.secondary,
                disabled=not is_lvl5,
                row=0,
            )
            l5_btn.callback = self._on_switch_l5_mode
            self.add_item(l5_btn)
        elif not _is_vip_client_item(item) or not is_max:
            if is_max:
                up_label = "Макс. уровень"
                up_style = discord.ButtonStyle.secondary
                up_disabled = True
            else:
                cost = calc_upgrade_cost(item["base_cost"], item["cost_multiplier"], item["level"])
                up_label = f"Улучшить ({cost:,})".replace(",", " ")
                up_style = discord.ButtonStyle.blurple
                up_disabled = item["balance"] < cost

            up_btn = discord.ui.Button(label=up_label, style=up_style, disabled=up_disabled, row=0)
            up_btn.callback = self._on_upgrade
            self.add_item(up_btn)

        nav_row = 1
        multi = len(self.items) > 1

        prev_btn = discord.ui.Button(
            label="◀ Назад",
            style=discord.ButtonStyle.secondary,
            disabled=not multi,
            row=nav_row,
        )
        prev_btn.callback = self._on_prev_item
        if multi:self.add_item(prev_btn)

        next_btn = discord.ui.Button(
            label="Вперёд ▶",
            style=discord.ButtonStyle.secondary,
            disabled=not multi,
            row=nav_row,
        )
        next_btn.callback = self._on_next_item
        if multi:self.add_item(next_btn)

        close_btn = discord.ui.Button(label="Закрыть", style=discord.ButtonStyle.danger, row=nav_row)
        close_btn.callback = self._on_close
        self.add_item(close_btn)
        from ui.spec_menu import Entry
        self.add_item(Entry(self.author_id,DB_PATH,row=2))

    async def _apply_edit(self, interaction: discord.Interaction, **kwargs) -> None:
        if "attachments" not in kwargs:
            kwargs["attachments"] = []
        if not interaction.response.is_done():
            try:
                await interaction.response.edit_message(**kwargs)
                return
            except discord.HTTPException:
                pass
        try:
            await interaction.edit_original_response(**kwargs)
            return
        except discord.HTTPException:
            pass
        if self.message is not None:
            try:
                await self.message.edit(**kwargs)
            except discord.HTTPException:
                pass

    async def refresh_state(self, step: int = 0) -> bool:
        current_id = self.current["item_id"] if self.items else None
        refreshed = await self.cog._load_user_items(self.author_id) if self.cog is not None else []

        if not refreshed:
            self.items = []
            self.index = 0
            self._rebuild_components()
            return False

        self.items = refreshed
        if current_id:
            for idx, entry in enumerate(self.items):
                if entry["item_id"] == current_id:
                    self.index = (idx + step) % len(self.items)
                    break
            else:
                self.index = (self.index + step) % len(self.items)
        else:
            self.index = step % len(self.items)

        self._rebuild_components()
        return True

    def _step_in_memory(self, step: int) -> bool:
        if not self.items:
            return False
        self.index = (self.index + step) % len(self.items)
        self._rebuild_components()
        return True

    async def build_detail_gif_file(self) -> Optional[discord.File]:
        item = self.current
        level = item["level"]
        max_level = item["max_level"]
        is_max = level >= max_level
        is_par = bool(item.get("is_parasite"))
        is_vip = _is_vip_client_item(item)

        if is_par:
            earned = int(item.get("parasite_earned") or 0)
            l5_mode = item.get("l5_mode") or "hybrid"
            cfg = get_parasite_level_config(earned,l5_mode,floor=item["level"])
            cur_eff = format_parasite_current_effect(cfg, earned, l5_mode)
            if is_max or cfg["next_level"] is None:
                next_lvl = None
                next_eff = None
                cost = None
                cost_label = None
            else:
                next_lvl = cfg["next_level"]
                next_goal = cfg["next_level_earned"]
                next_eff = format_parasite_next_effect(next_lvl, next_goal)
                if cfg["l5_mode"]=="five_chat":
                    after = get_parasite_level_config(next_goal,"five_chat")
                    next_eff = f"Чат 5 × {after['chat_pct']}% • Цель {next_goal:,}"
                cost = max(0, int(next_goal or 0) - earned)
                cost_label = "До нового уровня:"
            theme = "green"
        elif is_vip:
            cur_eff = _format_vip_effect(item, level)
            if is_max:
                next_lvl = None
                next_eff = None
                cost = None
                cost_label = None
            else:
                next_lvl = level + 1
                next_eff = _format_vip_effect(item, next_lvl)
                cost = calc_upgrade_cost(item["base_cost"], item["cost_multiplier"], level)
                cost_label = "Стоимость улучшения:"
            theme = "gold"
        else:
            cur_eff = format_effect(item["effect_template"], item["effect_per_level"], level)
            if is_max:
                next_lvl = None
                next_eff = None
                cost = None
                cost_label = None
            else:
                next_lvl = level + 1
                next_eff = format_effect(item["effect_template"], item["effect_per_level"], next_lvl)
                cost = calc_upgrade_cost(item["base_cost"], item["cost_multiplier"], level)
                cost_label = "Стоимость улучшения:"
            theme = item.get("theme")

        asset_path = resolve_item_asset("vip_client" if is_vip else item["item_id"], level)
        cache_key = (
            item["item_id"],
            level,
            cur_eff,
            next_eff,
            cost,
            item["balance"],
            asset_path,
            item.get("l5_mode"),
            is_par,
        )
        cached_bytes = _get_cached_gif(cache_key)
        if cached_bytes is not None:
            return discord.File(io.BytesIO(cached_bytes), filename=f"{item['item_id']}_lvl{level}.gif")

        try:
            buf = await asyncio.to_thread(
                call_render_gif,
                name=item["name"],
                description=item["description"],
                level=level,
                current_effect=cur_eff,
                next_level=next_lvl,
                next_effect=next_eff,
                upgrade_cost=cost,
                cost_label=cost_label,
                bottom_left_label=cost_label,
                balance=item["balance"],
                asset_path=asset_path,
                coin_path=COIN_PATH,
                theme=theme,
                item_id=item["item_id"],
                is_parasite=is_par, is_vip=is_vip and is_max,
            )
        except Exception as exc:
            log.exception("Ошибка рендера GIF для %s (lvl %s): %s", item["item_id"], level, exc)
            return None

        if buf is None:
            return None
        try:
            buf.seek(0)
            raw = buf.getvalue()
        except Exception:
            raw = b""
        if not raw:
            return None

        _put_cached_gif(cache_key, raw)
        return discord.File(io.BytesIO(raw), filename=f"{item['item_id']}_lvl{level}.gif")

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

    async def _delete_old_message_bg(self, old_message: Optional[discord.Message], new_id: Optional[int]) -> None:
        if old_message is None:
            return
        if new_id is not None and old_message.id == new_id:
            return
        try:
            await old_message.delete()
        except discord.HTTPException:
            pass

    async def _send_fresh_card(self, interaction: discord.Interaction, step: int = 0) -> None:
        if not interaction.response.is_done():
            await interaction.response.defer()

        old_message = self.message
        self.stop()

        if not self._step_in_memory(step):
            asyncio.create_task(self._delete_old_message_bg(old_message, None))
            try:
                await interaction.followup.send("У вас больше нет особых предметов.", ephemeral=True)
            except discord.HTTPException:
                pass
            return

        file = await self.build_detail_gif_file()
        new_view = SpecialItemsView(
            self.author_id,
            self.items,
            index=self.index,
            cog=self.cog,
        )

        sent_msg: Optional[discord.Message] = None
        try:
            if file is not None:
                sent_msg = await interaction.followup.send(file=file, view=new_view, wait=True)
            else:
                sent_msg = await interaction.followup.send(
                    content="⚠️ Не удалось сгенерировать карточку предмета.",
                    view=new_view,
                    wait=True,
                )
        except discord.HTTPException:
            return

        new_view.message = sent_msg
        asyncio.create_task(self._delete_old_message_bg(old_message, sent_msg.id if sent_msg else None))

    async def _on_prev_item(self, interaction: discord.Interaction):
        await self._send_fresh_card(interaction, step=-1)

    async def _on_next_item(self, interaction: discord.Interaction):
        await self._send_fresh_card(interaction, step=1)

    async def _on_close(self, interaction: discord.Interaction):
        await interaction.response.defer()
        self.stop()
        try:
            if self.message is not None:
                await self.message.delete()
            else:
                await interaction.delete_original_response()
        except discord.HTTPException:
            pass

    async def _on_upgrade(self, interaction: discord.Interaction):
        await interaction.response.defer()
        target_id = self.current["item_id"]
        error_msg: Optional[str] = None

        if self.current.get("is_parasite"):
            earned = int(self.current.get("parasite_earned") or 0)
            l5_mode = self.current.get("l5_mode") or "hybrid"
            cfg = get_parasite_level_config(earned,l5_mode,floor=self.current["level"])
            if cfg["next_level"] and cfg["next_level_earned"] is not None:
                rem = max(0, int(cfg["next_level_earned"]) - earned)
                error_msg = (
                    f"🦠 Уровень Паразита растёт автоматически, когда его цели общаются. Тратить монеты не нужно.\n"
                    f"Паразит уже принёс **{earned:,}** {COIN}. До следующего уровня осталось **{rem:,}** {COIN}."
                ).replace(",", " ")
            else:
                error_msg = "🦠 **Паразит** уже достиг максимального **7** уровня!"

            if not await self.refresh_state():
                self.stop()
                await self._apply_edit(interaction, content="У вас больше нет особых предметов.", attachments=[], view=None)
                return

            file = await self.build_detail_gif_file()
            await self._apply_edit(interaction, attachments=[file] if file else [], view=self)
            if error_msg:
                try:
                    await interaction.followup.send(error_msg, ephemeral=True)
                except discord.HTTPException:
                    pass
            return

        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT, isolation_level=None) as db:
            await db.execute("BEGIN IMMEDIATE")
            try:
                async with db.execute(
                    """
                    SELECT u.level, c.max_level, c.base_cost, c.cost_multiplier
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
                        async with db.execute("SELECT balance FROM users WHERE user_id = ?", (self.author_id,)) as cur:
                            bal_row = await cur.fetchone()
                        balance = int(bal_row[0] or 0) if bal_row is not None else 0

                        if balance < cost:
                            error_msg = f"Недостаточно средств для улучшения (нужно {cost:,}).".replace(",", " ")
                        else:
                            await db.execute(
                                "UPDATE users SET eco_source='items',balance = balance - ? WHERE user_id = ?",
                                (cost, self.author_id),
                            )
                            await db.execute(
                                "UPDATE user_special_items SET level = level + 1 WHERE user_id = ? AND item_id = ?",
                                (self.author_id, target_id),
                            )

                if error_msg is not None:
                    await db.execute("ROLLBACK")
                else:
                    await db.execute("COMMIT")
            except Exception:
                await db.execute("ROLLBACK")
                raise

        if not await self.refresh_state():
            self.stop()
            await self._apply_edit(interaction, content="У вас больше нет особых предметов.", attachments=[], view=None)
            return

        file = await self.build_detail_gif_file()
        await self._apply_edit(interaction, attachments=[file] if file else [], view=self)
        if error_msg is not None:
            try:
                await interaction.followup.send(error_msg, ephemeral=True)
            except discord.HTTPException:
                pass

    async def _on_targets(self, interaction: discord.Interaction):
        if not self.current.get("is_parasite"):
            await interaction.response.send_message("Эта кнопка доступна только для Паразита.", ephemeral=True)
            return

        item = self.current
        guild = self.cog.bot.get_guild(item["guild_id"]) if (self.cog and item.get("guild_id")) else interaction.guild
        active_targets = item.get("active_targets") or []
        victims = item.get("victims") or []

        if active_targets:
            targets_text = "\n".join(
                f"{idx + 1}. {_member_label(guild, int(t['user_id']))} - *{t.get('kind', 'цель')}*"
                for idx, t in enumerate(active_targets)
            )
        else:
            targets_text = "Пока нет целей. Они появятся, когда участники начнут общаться."

        if victims:
            victims_text = "\n".join(
                f"• {_member_label(guild, int(v['victim_id']))}: **{int(v.get('total_stolen') or 0):,}**".replace(",", " ")
                for v in victims
            )
        else:
            victims_text = "Дохода пока не было."

        embed = discord.Embed(title="🦠 Паразит • Активность целей", color=discord.Color.green())
        async with aiosqlite.connect(DB_PATH,timeout=DB_TIMEOUT) as db:
            daily=await db.execute_fetchall("SELECT parasite FROM eco_day WHERE uid=? AND day=date('now','localtime')",(self.author_id,))
        earned=daily[0][0] if daily else 0
        embed.description=(f"Сегодня **{earned:,}** {COIN} • Выплаты сейчас **{100 if earned<10000 else 50 if earned<20000 else 20}%**\n"
            "До 10 000 - полная выплата, затем половина, с 20 000 - пятая часть.\n"
            "Игроки не теряют монеты. Сообщения каждого участника приносят вам доход не чаще раза в 15 секунд. Шанс удвоить выплату - 15%.")
        embed.add_field(name="Текущие цели", value=targets_text, inline=False)
        embed.add_field(name="Доход по целям", value=victims_text, inline=False)
        await interaction.response.send_message(embed=embed, ephemeral=True)

    async def _on_pick_targets(self, interaction: discord.Interaction):
        if not self.current.get("is_parasite"):
            await interaction.response.send_message("Эта кнопка доступна только для Паразита.", ephemeral=True)
            return

        item = self.current
        earned = int(item.get("parasite_earned") or 0)
        l5_mode = item.get("l5_mode") or "hybrid"
        cfg = get_parasite_level_config(earned,l5_mode,floor=self.current["level"])
        if not cfg.get("can_pick"):
            await interaction.response.send_message(
                "🔒 Ручной выбор целей открывается с **4 уровня** Паразита.",
                ephemeral=True,
            )
            return

        max_picks = max(1, min(5, max(int(cfg.get("chat_targets") or 0), int(cfg.get("voice_targets") or 0))))
        picker = ParasiteTargetsPickerView(
            owner_id=self.author_id,
            guild_id=item.get("guild_id") or (interaction.guild.id if interaction.guild else None),
            max_picks=max_picks,
            parent_view=self,
        )
        await interaction.response.send_message(
            f"🎯 Выберите до **{max_picks}** участников вручную или переключитесь на случайных из активных сегодня:",
            view=picker,
            ephemeral=True,
        )

    async def _on_switch_l5_mode(self, interaction: discord.Interaction):
        if not self.current.get("is_parasite"):
            await interaction.response.send_message("Эта кнопка доступна только для Паразита.", ephemeral=True)
            return

        item = self.current
        if int(item.get("level") or 0) < 5:
            await interaction.response.send_message(
                "🔒 Переключение режима открывается на **5 уровне** Паразита.",
                ephemeral=True,
            )
            return

        await interaction.response.defer()
        cur_mode = item.get("l5_mode") or "hybrid"
        next_mode = "five_chat" if cur_mode != "five_chat" else "hybrid"

        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT, isolation_level=None) as db:
            await parasite_manager.ensure_schema(db)
            await db.execute("BEGIN IMMEDIATE")
            try:
                saved_mode = await parasite_manager.set_l5_mode(db, self.author_id, next_mode)
                await db.execute("COMMIT")
            except Exception:
                await db.execute("ROLLBACK")
                raise

        if not await self.refresh_state():
            self.stop()
            await self._apply_edit(interaction, content="У вас больше нет особых предметов.", attachments=[], view=None)
            return

        file = await self.build_detail_gif_file()
        await self._apply_edit(interaction, attachments=[file] if file else [], view=self)
        progress = self.current.get("parasite_earned",0)
        cfg = get_parasite_level_config(progress,saved_mode,self.current["level"])
        mode_text = format_parasite_current_effect(cfg,progress,saved_mode)
        try:
            await interaction.followup.send(f"🔄 Режим изменён: **{mode_text}**.", ephemeral=True)
        except discord.HTTPException:
            pass


class SpecialItems(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def cog_load(self) -> None:
        ASSETS_DIR.mkdir(parents=True, exist_ok=True)
        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT, isolation_level=None) as db:
            await parasite_manager.ensure_schema(db)
            await ensure_special_items_schema(db)

    async def _find_parasite_guild_id(self, user_id: int) -> Optional[int]:
        for guild in self.bot.guilds:
            member = guild.get_member(user_id)
            if member and has_parasite_role(member):
                return guild.id
        return None

    async def _user_has_role_anywhere(self, user_id: int, role_id: Optional[int]) -> bool:
        if not role_id or int(role_id) <= 0:
            return False
        rid = int(role_id)
        for guild in self.bot.guilds:
            member = guild.get_member(user_id)
            if member and member_has_role_id(member, rid):
                return True
        return False

    async def _claim_from_shop_inventory(self, db: aiosqlite.Connection, user_id: int) -> None:
        async with db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='inventory'") as cur:
            if not await cur.fetchone():
                return

        async with db.execute(
            """
            SELECT inv.item_id, c.max_level
            FROM inventory inv
            JOIN special_items_catalog c ON lower(c.item_id) = lower(inv.item_id)
            WHERE inv.user_id = ? AND NOT EXISTS (SELECT 1 FROM shop_items s WHERE s.id=inv.item_id AND s.role_id IS NOT NULL)
            """,
            (user_id,),
        ) as cur:
            shop_rows = await cur.fetchall()

        if not shop_rows:
            return

        async with db.execute(
            "SELECT item_id, level FROM user_special_items WHERE user_id = ?",
            (user_id,),
        ) as cur:
            user_levels = {str(r[0]): int(r[1] or 1) for r in await cur.fetchall()}

        for item_id, max_lvl in shop_rows:
            iid_str = str(item_id)
            if is_parasite_entry(iid_str):
                continue

            max_level = int(max_lvl or 1)
            if iid_str not in user_levels:
                await db.execute(
                    "INSERT INTO user_special_items (user_id, item_id, level) VALUES (?, ?, 1)",
                    (user_id, item_id),
                )
                user_levels[iid_str] = 1
            else:
                new_lvl = min(max_level, user_levels[iid_str] + 1)
                await db.execute(
                    "UPDATE user_special_items SET level = ? WHERE user_id = ? AND item_id = ?",
                    (new_lvl, user_id, item_id),
                )
                user_levels[iid_str] = new_lvl

            await db.execute("DELETE FROM inventory WHERE user_id = ? AND item_id = ?", (user_id, item_id))

    async def _sync_role_required_items(self, db: aiosqlite.Connection, user_id: int) -> None:
        async with db.execute("PRAGMA table_info(special_items_catalog)") as cur:
            cols = {row[1] for row in await cur.fetchall()}
        if "required_role_id" not in cols:
            return

        async with db.execute(
            """
            SELECT item_id, name, required_role_id
            FROM special_items_catalog
            WHERE COALESCE(required_role_id, 0) > 0
            """
        ) as cur:
            role_items = await cur.fetchall()

        if not role_items:
            return

        async with db.execute(
            "SELECT item_id FROM user_special_items WHERE user_id = ?",
            (user_id,),
        ) as cur:
            owned_ids = {str(r[0]) for r in await cur.fetchall()}

        for item_id, item_name, req_role_id in role_items:
            iid_str = str(item_id)
            if is_parasite_entry(iid_str, item_name):
                continue
            has_req_role = await self._user_has_role_anywhere(user_id, int(req_role_id))
            if has_req_role and iid_str not in owned_ids:
                await db.execute(
                    "INSERT INTO user_special_items (user_id, item_id, level) VALUES (?, ?, 1)",
                    (user_id, item_id),
                )
                owned_ids.add(iid_str)
            elif not has_req_role and iid_str in owned_ids:
                await db.execute(
                    "DELETE FROM user_special_items WHERE user_id = ? AND item_id = ?",
                    (user_id, item_id),
                )
                owned_ids.discard(iid_str)

    async def _load_user_items(self, user_id: int) -> list[dict]:
        par_guild_id = await self._find_parasite_guild_id(user_id)
        has_role_now = par_guild_id is not None

        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT, isolation_level=None) as db:
            await db.execute("BEGIN IMMEDIATE")
            try:
                await db.execute("INSERT OR IGNORE INTO users (user_id, balance) VALUES (?, 0)", (user_id,))
                await self._claim_from_shop_inventory(db, user_id)
                await self._sync_role_required_items(db, user_id)

                async with db.execute(
                    "SELECT COALESCE(balance, 0), COALESCE(parasite_earned, 0),par_floor FROM users WHERE user_id = ?",
                    (user_id,),
                ) as cur:
                    u_row = await cur.fetchone()
                balance = int(u_row[0] or 0) if u_row else 0
                parasite_earned = int(u_row[1] or 0) if u_row else 0
                l5_mode = await parasite_manager.get_l5_mode(db, user_id)

                if has_role_now:
                    par_cfg = get_parasite_level_config(parasite_earned,l5_mode,floor=u_row[2])
                    par_level = int(par_cfg["level"])
                    await db.execute(
                        """
                        INSERT INTO user_special_items (user_id, item_id, level)
                        VALUES (?, ?, ?)
                        ON CONFLICT(user_id, item_id) DO UPDATE SET level = excluded.level
                        """,
                        (user_id, PARASITE_CATALOG_ID, par_level),
                    )
                else:
                    par_cfg = None
                    await db.execute(
                        "DELETE FROM user_special_items WHERE user_id = ? AND item_id = ?",
                        (user_id, PARASITE_CATALOG_ID),
                    )

                async with db.execute(
                    """
                    SELECT
                        u.item_id, u.level, c.name, c.description, c.max_level,
                        c.base_cost, c.cost_multiplier, c.effect_per_level, c.effect_template
                    FROM user_special_items u
                    JOIN special_items_catalog c ON c.item_id = u.item_id
                    WHERE u.user_id = ?
                    ORDER BY c.name COLLATE NOCASE ASC, u.item_id ASC
                    """,
                    (user_id,),
                ) as cur:
                    rows = await cur.fetchall()

                victims = await parasite_manager.get_recent_victims(db, user_id, limit=5) if has_role_now else []
                par_guild = self.bot.get_guild(par_guild_id) if par_guild_id else None
                active_targets = (
                    await parasite_manager.get_active_targets_detail(
                        db=db,
                        guild=par_guild,
                        owner_id=user_id,
                        cfg=par_cfg,
                        mode=l5_mode,
                    )
                    if (has_role_now and par_cfg is not None)
                    else []
                )
                await db.execute("COMMIT")
            except Exception:
                await db.execute("ROLLBACK")
                raise

        result: list[dict] = []
        for r in rows:
            item_id_val = str(r[0])
            name_val = r[2]
            is_par = is_parasite_entry(item_id_val, name_val)
            if is_par and not has_role_now:
                continue

            if is_par:
                payload = build_parasite_item_payload(
                    item_id=item_id_val,
                    name=name_val,
                    description=r[3],
                    base_cost=r[5],
                    cost_multiplier=r[6],
                    effect_template=r[8],
                    balance=balance,
                    parasite_earned=parasite_earned, floor=u_row[2],
                    l5_mode=l5_mode,
                    victims=victims,
                    active_targets=active_targets,
                )
                payload["guild_id"] = par_guild_id
                payload["can_pick"] = bool(par_cfg.get("can_pick")) if par_cfg else False
                result.append(payload)
            else:
                result.append(
                    {
                        "item_id": item_id_val,
                        "level": int(r[1]),
                        "name": name_val,
                        "description": r[3],
                        "max_level": int(r[4]),
                        "base_cost": int(r[5]),
                        "cost_multiplier": float(r[6]),
                        "effect_per_level": int(r[7]),
                        "effect_template": r[8],
                        "balance": balance,
                        "is_parasite": False,
                        "theme": None,
                    }
                )

        return result

    @app_commands.command(name="items", description="Открыть меню ваших особых предметов и улучшений")
    async def items_cmd(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        items = await self._load_user_items(interaction.user.id)
        if not items:
            from ui.spec_menu import panel
            await panel(interaction,DB_PATH)
            return

        view = SpecialItemsView(interaction.user.id, items, index=0, cog=self)
        file = await view.build_detail_gif_file()
        if file is not None:
            await interaction.edit_original_response(attachments=[file], view=view)
        else:
            await interaction.edit_original_response(content="⚠️ Не удалось сгенерировать карточку предмета.", view=view)
        view.message = await interaction.original_response()


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(SpecialItems(bot))