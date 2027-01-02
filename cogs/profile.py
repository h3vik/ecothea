import asyncio
import io
import json
import logging
import os
import time
from datetime import datetime, timedelta

import aiosqlite
import discord
from discord import app_commands
from discord.ext import commands

from core import pirate, specs
from core.config import DB_PATH, DB_TIMEOUT
from core.season import VIP
from ui.profile_card import SPECIAL, pattern_for, PALETTE, ART, FIELDS, TABS, draw, fmt

PARASITE_ROLE_ID = 1575191283243425962


class Profile(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.icons = {}
        self.icon_task = None

    async def cog_load(self):
        if self.bot and os.getenv("ECOTHEA_PROFILE_ICONS", "1") != "0":
            self.icon_task = asyncio.create_task(self.load_icons())

    def cog_unload(self):
        if self.icon_task:
            self.icon_task.cancel()

    async def load_icons(self):
        # Application emoji belong to the bot and do not consume guild slots.
        try:
            existing = {
                item.name: item for item in await self.bot.fetch_application_emojis()
            }
            for key, slug in zip(
                (
                    0,
                    1,
                    2,
                    3,
                    "period",
                    "ready",
                    "buff",
                    "luck",
                    "clock",
                    "curse",
                    "risk",
                    "beggar",
                ),
                (
                    "arrow-left",
                    "chart-bar",
                    "stack",
                    "paint-brush",
                    "calendar",
                    "check-circle",
                    "lightning",
                    "clover",
                    "clock",
                    "moon",
                    "dice-five",
                    "briefcase",
                ),
            ):
                name = "eco_ph_" + slug.replace("-", "_")
                item = existing.get(name)
                if item is None:
                    item = await self.bot.create_application_emoji(
                        name=name, image=(ART / (slug + ".png")).read_bytes()
                    )
                self.icons[key] = item
        except (discord.DiscordException, OSError):
            logging.getLogger(__name__).warning(
                "Иконки профиля недоступны, оставлены текстовые кнопки", exc_info=True
            )

    @app_commands.guild_only()
    @app_commands.command(
        name="balance", description="Посмотреть эко-профиль (свой или чужой)"
    )
    @app_commands.describe(
        user="Пользователь, чей профиль вы хотите посмотреть (оставьте пустым для своего)"
    )
    async def balance(
        self, interaction: discord.Interaction, user: discord.Member = None
    ):
        target_user = user or interaction.user
        viewer = interaction.user
        is_admin = viewer.guild_permissions.administrator

        uid = target_user.id
        guild = interaction.guild.id
        is_beggar_now = any(
            "Нищий" in getattr(r, "name", "") for r in target_user.roles
        )
        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            if uid == viewer.id:
                await db.execute(
                    "INSERT OR IGNORE INTO users (user_id,balance,bank_balance) VALUES (?,0,0)",
                    (uid,),
                )
                await db.commit()
            visible = await specs.row(
                db, "SELECT is_invisible FROM users WHERE user_id=?", uid
            )
            private = bool(visible and visible[0])
            if private and viewer.id != uid and not is_admin:
                await interaction.response.send_message(
                    "Профиль скрыт владельцем.", ephemeral=True
                )
                return
            await interaction.response.defer(ephemeral=private)
            await db.execute("BEGIN IMMEDIATE")
            await specs.progress(db, uid, time.time(), {})
            await db.commit()
            await db.execute("BEGIN")
            info, badge = await specs.summary(db, uid, time.time())
            row = await specs.row(
                db,
                """SELECT u.balance,u.bank_balance,u.donated,u.cases_opened,
                u.is_invisible,u.has_paid_debt,u.parasite_earned,u.has_parasite_role_ever,
                coalesce((SELECT total FROM quest_history WHERE user_id=u.user_id),0)
                    +(SELECT count(*) FROM user_quests WHERE user_id=u.user_id AND is_completed=2),
                (SELECT count(*)+1 FROM users WHERE coalesce(balance,0)+coalesce(bank_balance,0)
                    > coalesce(u.balance,0)+coalesce(u.bank_balance,0)),
                daily_total,premiums,aid_done FROM users u WHERE u.user_id=?""",
                uid,
            )
            if not row:
                await interaction.edit_original_response(
                    content="У игрока пока нет профиля."
                )
                return
            (
                balance,
                bank_balance,
                donated,
                cases_opened,
                is_invisible,
                has_paid_debt,
                parasite_earned,
                has_parasite_ever,
                quests_completed,
                top_place,
                total,
                premiums,
                aid_done,
            ) = [v or 0 for v in row]
            if is_invisible and not private:
                await interaction.edit_original_response(
                    content="Видимость профиля изменилась."
                )
                return
            protected = await db.execute_fetchall(
                "SELECT name,role_id FROM shop_items WHERE is_protected=1"
            )
            has_shield = any(
                r.id == rid or getattr(r, "name", None) == name
                for name, rid in protected
                for r in target_user.roles
            )
            achievements = []
            for threshold, title in [
                (500000, "💎 Легенда сервера"),
                (250000, "🥇 Покровитель"),
                (100000, "🥈 Меценат"),
                (25000, "🥉 Благотворитель"),
            ]:
                if donated >= threshold:
                    achievements.append(title)
                    break
            if total >= 30:
                achievements.append(f"📅 Дейлики • {min(3, total // 30) * 30}")
            if is_beggar_now and not has_paid_debt:
                if bank_balance >= -250000:
                    achievements.append("💼 Почти свободен")
                elif bank_balance >= -500000:
                    achievements.append("🪙 На полпути")
                elif bank_balance >= -750000:
                    achievements.append("🥺 Первые сбережения")
            if cases_opened >= 50:
                achievements.append("📦 Коллекционер")
            if quests_completed >= 100:
                achievements.append("📜 Трудяга")
            if has_shield:
                achievements.append("🛡️ Неприкосновенный")
            if has_paid_debt == 1:
                achievements.append("👑 Из грязи в князи")
            if has_parasite_ever == 1:
                achievements.append("🕵️ Паразит")

            if badge:
                achievements.append("🌙 Снявший проклятие")

            now = datetime.now()
            data = {
                "name": target_user.display_name,
                "cash": balance or 0,
                "bank": bank_balance or 0,
                "rank": top_place,
                "fund": donated or 0,
                "cases": cases_opened or 0,
                "quests": quests_completed,
                "parasite": parasite_earned or 0,
                "daily": total or 0,
            }
            data["total"] = data["cash"] + data["bank"]
            roles = {r.id for r in target_user.roles}
            data["admin_style"] = bool(
                getattr(
                    getattr(target_user, "guild_permissions", None),
                    "administrator",
                    False,
                )
            )
            await details(
                db, data, guild, uid, now, roles, is_beggar_now, achievements, badge
            )
        if is_beggar_now:
            info = "**Нищий** · " + (
                "125 за смену"
                if aid_done or data["total"] >= 0
                else f"До выхода в ноль {fmt(-data['total'])} · Премии {fmt(premiums or 0)} / 900 000"
            )
        data["info"] = info[info.find("**") :] if info and "**" in info else info
        avatar = b""
        if hasattr(target_user.display_avatar, "read"):
            try:
                avatar = await asyncio.wait_for(
                    target_user.display_avatar.replace(size=256, format="png").read(), 5
                )
            except (TimeoutError, discord.HTTPException, OSError):
                pass
        view = ProfileView(data, avatar, guild, uid, viewer.id, private, self.icons)
        file = await view.render()
        await interaction.edit_original_response(attachments=[file], view=view)


async def details(db, d, guild, uid, now, roles, beggar, achievements, curse):
    today = now.date()
    ts = now.timestamp()
    rev = (await specs.row(db, "SELECT " + pirate.SEASON))[0]
    d["season"] = rev + 1
    d["work"], d["contracts"] = await specs.row(
        db,
        "SELECT shifts,contracts FROM profile_counts WHERE uid=? AND season=?",
        uid,
        rev,
    ) or (0, 0)
    history = await specs.row(
        db, "SELECT extra FROM profile_daily_history WHERE uid=? AND season=?", uid, rev
    )
    d["daily"] += history[0] if history else 0
    flows = await db.execute_fetchall(
        """SELECT day,source,income,spent FROM eco_flows
        WHERE uid=? AND source NOT IN ('bank','debt')""",
        (uid,),
    )
    month = [today - timedelta(days=i) for i in reversed(range(30))]
    days = month[-7:]
    d["days"] = [["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"][v.weekday()] for v in days]
    net = {}
    for day, source, inc, spent in flows:
        net[day] = net.get(day, 0) + inc - spent
    running = d["total"]
    graph = []
    for day in reversed(month):
        graph.append(running)
        running -= net.get(day.isoformat(), 0)
    first = (await specs.row(db, "SELECT min(day) FROM eco_flows WHERE uid=?", uid))[
        0
    ] or today.isoformat()
    monthly = [
        v if day.isoformat() >= first or day == today else None
        for day, v in zip(month, reversed(graph))
    ]
    d["graph"] = monthly[-7:]
    hour = int(ts) // 3600
    ticks = range(hour - 23, hour + 1)
    records = dict(
        await db.execute_fetchall(
            "SELECT hour,total FROM profile_hours WHERE uid=? AND hour BETWEEN ? AND ?",
            (uid, hour - 23, hour),
        )
    )
    records[hour] = d["total"]
    hourly = []
    last = None
    for tick in ticks:
        last = records.get(tick, last)
        hourly.append(last)
    d["charts"] = {
        "Сутки": (
            hourly,
            [datetime.fromtimestamp(t * 3600).strftime("%H:%M") for t in ticks],
        ),
        "Неделя": (d["graph"], d["days"]),
        "Месяц": (monthly, [t.strftime("%d.%m") for t in month]),
    }
    d["sources"] = []
    for start in ("", days[0].isoformat(), today.isoformat()):
        sums = [0, 0, 0]
        for day, src, inc, _ in flows:
            if day >= start:
                sums[
                    0
                    if src in ("work", "beggar")
                    else 1
                    if src in ("quest", "contract")
                    else 2
                ] += inc
        income = sum(sums)
        shares = [int(100 * n / (income or 1)) for n in sums]
        if income:
            shares[sums.index(max(sums))] += 100 - sum(shares)
        d["sources"].append((income, shares))
    series, last, daily, until, mult = await specs.row(
        db,
        """SELECT coalesce(series,0),last_work,last_daily,
        donate_boost_until,donate_boost_mult FROM users WHERE user_id=?""",
        uid,
    ) or (0, 0, 0, 0, 0)
    d["series"] = series or 0
    kind = await specs.active(db, uid)
    d["kind"] = "beggar" if beggar else kind
    d["spec"] = (
        "Нищий" if beggar else specs.CAT[kind][0] if kind in specs.CAT else "Участник"
    )
    d["roles"] = [
        name
        for flag, name in [
            (VIP in roles, "Вип-клиент"),
            (PARASITE_ROLE_ID in roles, "Паразит"),
            (beggar, "Нищий"),
        ]
        if flag
    ]
    if kind and not beggar:
        d["roles"].append(d["spec"])
    d["roles"].append(f"Дейликов {d['daily']}")
    spare = 0
    if kind == "clock" and not beggar:
        spare = (await specs.stock(db, uid, ts, last or 0))[0]
    due = (last or 0) + (60 if beggar else 3600)
    work = "доступно" if spare or due <= ts else f"<t:{int(due)}:R>"
    if await specs.row(db, "SELECT 1 FROM work_choices WHERE uid=?", uid):
        work = "завершите выбор"
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    daily = (
        "доступно"
        if (daily or 0) < midnight.timestamp()
        else f"<t:{int((midnight + timedelta(days=1)).timestamp())}:R>"
    )
    d["availability"] = (work, daily)
    buffs = []
    fund = await specs.row(
        db,
        """SELECT coalesce((SELECT mult FROM earned_buff WHERE id=1),bonus_mult),
        buff_until FROM server_fund WHERE id=1 AND buff_until>?""",
        ts,
    )
    if fund:
        buffs.append(f"Серверный ×{fund[0] / 100:g} до <t:{int(fund[1])}:R>")
    if not beggar:
        boosts = await db.execute_fetchall(
            "SELECT mult,expires FROM case_boosts WHERE user_id=? AND expires>?",
            (uid, ts),
        )
        if (until or 0) > ts:
            boosts.append(
                (
                    mult
                    or (
                        await specs.row(
                            db, "SELECT boost_multiplier FROM settings WHERE id=1"
                        )
                    )[0],
                    until,
                )
            )
        if boosts:
            m, end = max(boosts)
            buffs.append(f"Личный ×{m / 100:g} до <t:{int(end)}:R>")
    d["buffs"] = " · ".join(buffs)
    token = await specs.row(
        db,
        """SELECT id FROM pirate_tokens WHERE guild=? AND uid=?
        ORDER BY activated IS NOT NULL,id LIMIT 1""",
        guild,
        uid,
    )
    d["token"] = token[0] if token else None
    won = await specs.row(
        db,
        """SELECT 1 FROM season_history h WHERE user_id=? AND id=(
        SELECT min(id) FROM season_history WHERE season_id=h.season_id) LIMIT 1""",
        uid,
    )
    icons = {
        "📅": "calendar-check",
        "📦": "cube",
        "📜": "scroll",
        "🛡️": "shield",
        "👑": "crown",
        "🕵️": "bug",
        "🌙": "moon",
    }
    badges = {
        entry.split(" ", 1)[1]: icons.get(entry.split()[0], "medal")
        for entry in achievements
    }
    if d["total"] >= 1000000:
        badges["Миллионер"] = "trophy"
    if kind in specs.CAT and not beggar:
        badges[specs.CAT[kind][0]] = {
            "luck": "clover",
            "risk": "dice-five",
            "curse": "moon",
            "clock": "clock",
        }[kind]
    if won:
        badges["Чемпион"] = "crown"
    if token:
        badges["Пират"] = "compass"
    d["badges"] = badges
    # Cosmetics only. No new specialization or economy multiplier.
    admin = d.get("admin_style", False)
    themes = ["Классика", "Сапфир"]
    metrics = {**d, "income": d["sources"][0][0]}
    locked = []
    for name, (_, _, metric, goal, hint) in PALETTE.items():
        if admin or not metric or metrics[metric] >= goal:
            themes.append(name)
        else:
            locked.append(f"{name} · {hint.lower()}")
    d["locked"] = locked
    if admin or token:
        themes.append("Пират")
    if admin or curse:
        themes.append("Бездна")
    display = badges.copy()
    if admin:
        for name in (
            "Легенда сервера",
            "Покровитель",
            "Меценат",
            "Благотворитель",
            "Почти свободен",
            "На полпути",
            "Первые сбережения",
        ):
            display.setdefault(name, "medal")
        for n in (30, 60, 90):
            display[f"Дейлики • {n}"] = "calendar-check"
        display.update(
            {
                "Коллекционер": "cube",
                "Трудяга": "scroll",
                "Неприкосновенный": "shield",
                "Из грязи в князи": "crown",
                "Паразит": "bug",
                "Снявший проклятие": "moon",
                "Миллионер": "trophy",
                "Чемпион": "crown",
                "Пират": "compass",
            }
        )
        for key, icon in zip(
            ("luck", "risk", "curse", "clock"), ("clover", "dice-five", "moon", "clock")
        ):
            display[specs.CAT[key][0]] = icon
    sets = [SPECIAL[t] for t in themes if t in SPECIAL]
    d["display_icons"] = display
    d["options"] = {
        "Паттерн": list(dict.fromkeys(["Нет", "Круги", *map(pattern_for, themes)])),
        "Фон": themes,
        "Рамка": themes,
        "Акцент": themes,
        "Титул": list(dict.fromkeys(["Нет", *(t for t, _ in sets), *display])),
        "Витрина": ["Нет", *(v for _, v in sets), *display],
    }
    record = await specs.row(
        db, "SELECT settings FROM profile_style WHERE guild=? AND uid=?", guild, uid
    )
    d["saved"] = record[0] if record else None
    d["style"] = preset("Пират" if token else "Классика")
    if record:
        stored = json.loads(record[0])
        if stored.get("Витрина") == "Сердце 1М":
            stored["Витрина"] = "Королевская душа"
        for key, value in stored.items():
            if value in d["options"].get(key, ()):
                d["style"][key] = value
        if stored.get("Паттерн") not in d["options"]["Паттерн"]:
            d["style"]["Паттерн"] = pattern_for(d["style"]["Фон"])


def preset(name):
    return {
        "Паттерн": pattern_for(name),
        "Фон": name,
        "Рамка": name,
        "Акцент": name,
        "Титул": SPECIAL.get(name, ("Нет", "Нет"))[0],
        "Витрина": SPECIAL.get(name, ("Нет", "Нет"))[1],
    }


class ProfileView(discord.ui.LayoutView):
    def __init__(self, data, avatar, guild, uid, viewer, private, icons=None):
        self.icons = icons or {}
        super().__init__(timeout=300)
        self.data, self.avatar, self.guild, self.uid = data, avatar, guild, uid
        self.viewer, self.private = viewer, private
        self.tab = self.period = self.page = 0
        self.style = data["style"].copy()
        self.chunk = 0
        self.field = None
        self.lock = asyncio.Lock()

    async def interaction_check(self, i):
        if i.user.id != self.viewer:
            await i.response.send_message(
                "Откройте свой просмотр через /balance.", ephemeral=True
            )
            return False
        return True

    def button(self, label, action, row=2, active=False, disabled=False):
        btn = discord.ui.Button(
            label=label,
            emoji=self.icons.get(action),
            disabled=disabled,
            style=discord.ButtonStyle.primary
            if active
            else discord.ButtonStyle.secondary,
        )

        async def click(i):
            await self.change(i, action)

        btn.callback = click
        self.rows[row].add_item(btn)

    def select(self, hint, choices, key, row=0):
        if key == "choose" and len(choices) > 25:
            pages = (len(choices) + 23) // 24
            start = 24 * (self.chunk % pages)
            choices = choices[start : start + 24] + ["Другие варианты →"]
            hint += f" · {start // 24 + 1}/{pages}"
        menu = discord.ui.Select(
            placeholder=hint,
            options=[
                discord.SelectOption(
                    label=v,
                    description=PALETTE[v][-1]
                    if key == "choose" and v in PALETTE
                    else None,
                    value=v,
                    emoji=self.icons.get(key),
                    default=key == "period" and v == hint,
                )
                for v in choices
            ],
        )

        async def pick(i):
            if key == "choose" and menu.values[0] == "Другие варианты →":
                await self.change(i, "more_styles")
            else:
                await self.change(i, key, menu.values[0])

        menu.callback = pick
        self.rows[row].add_item(menu)

    def build(self):
        self.rows = [discord.ui.ActionRow() for _ in range(4)]
        if self.tab:
            self.button("К профилю", 0, 1)
        if self.tab == 1:
            self.select(PERIODS[self.period], PERIODS, "period")
            for span in ("Сутки", "Неделя", "Месяц"):
                self.button(
                    span, span, 1, active=self.data.get("span", "Неделя") == span
                )
        if self.tab == 2 and len(self.data["badges"]) > 6:
            self.button("Назад", "prev", 1, disabled=self.page == 0)
            self.button(
                "Далее",
                "next",
                1,
                disabled=(self.page + 1) * 6 >= len(self.data["badges"]),
            )
        if self.tab == 3:
            self.select("Что изменить?", ["Пресет", *FIELDS], "field")
            if self.field:
                opts = self.data["options"]
                self.select(
                    self.field,
                    opts["Фон" if self.field == "Пресет" else self.field],
                    "choose",
                    3,
                )
            self.button("Сохранить", "save", 1, True)
            self.button("Сбросить", "reset", 1)
        for j in range(1, 4):
            self.button(
                TABS[j],
                j,
                2,
                self.tab == j,
                self.tab == j or (j == 3 and self.viewer != self.uid),
            )

    async def render(self, note=""):
        d = self.data
        raw = await asyncio.to_thread(
            draw, d, self.avatar, self.tab, self.style, self.period, self.page
        )
        if self.tab == 0:

            def mark(key):
                return f"{self.icons[key]} " if key in self.icons else ""

            timers = "　·　".join(
                f"{mark('ready') if status == 'доступно' else ''}**/{cmd}** {status}"
                for cmd, status in zip(("work", "daily"), d["availability"])
            )
            parts = [
                mark("buff") + d["buffs"] if d["buffs"] else "",
                timers,
                mark(d["kind"]) + d["info"] if d["info"] else "",
            ]
        elif self.tab == 1:
            parts = []
        elif self.tab == 2:
            parts = ["Доступные награды можно выбрать в оформлении."]
        else:
            parts = [note or "Предпросмотр · Сохраните изменения, чтобы применить их."]
            if self.style["Титул"] == "Машина":
                parts.append(f"Шкала «Машина» · В фонд {fmt(d['fund'])} / 250 000")
            if d.get("locked") and self.field in ("Фон", "Акцент", "Рамка", "Пресет"):
                parts.append(
                    "**Как открыть остальные цвета**\n" + "\n".join(d["locked"])
                )
        self.clear_items()
        self.add_item(
            discord.ui.MediaGallery(
                discord.MediaGalleryItem(media="attachment://profile.png")
            )
        )
        if any(parts):
            self.add_item(discord.ui.TextDisplay("\n".join(filter(None, parts))))
        self.build()
        for index in (0, 3, 1, 2):
            if self.rows[index].children:
                self.add_item(self.rows[index])
        return discord.File(io.BytesIO(raw), filename="profile.png")

    async def change(self, i, key, value=None):
        if self.lock.locked():
            return await i.response.defer()
        async with self.lock:
            await i.response.defer()
            note = ""
            if (
                key in ("save", "reset", "field", "choose", "more_styles", 3)
                and i.user.id != self.uid
            ) or i.user.id != self.viewer:
                return
            async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
                if key == "save":
                    await db.execute("BEGIN IMMEDIATE")
                row = await specs.row(
                    db, "SELECT is_invisible FROM users WHERE user_id=?", self.uid
                )
                rev = (await specs.row(db, "SELECT " + pirate.SEASON))[0]
                if (row and row[0] and not self.private) or rev + 1 != self.data[
                    "season"
                ]:
                    self.clear_items()
                    self.add_item(
                        discord.ui.TextDisplay(
                            "Профиль изменился. Откройте /balance снова."
                        )
                    )
                    return await i.edit_original_response(attachments=[], view=self)
                if key == "save":
                    if (
                        self.data.get("admin_style")
                        and not i.user.guild_permissions.administrator
                    ):
                        return await i.followup.send(
                            "Права изменились. Откройте /balance заново.",
                            ephemeral=True,
                        )
                    saved = json.dumps(self.style, ensure_ascii=False)
                    cur = await db.execute(
                        """INSERT INTO profile_style VALUES(?,?,?)
                        ON CONFLICT(guild,uid) DO UPDATE SET settings=excluded.settings WHERE settings IS ?""",
                        (self.guild, self.uid, saved, self.data["saved"]),
                    )
                    await db.commit()
                    if cur.rowcount:
                        self.data["saved"] = saved
                        self.data["style"] = self.style.copy()
                        note = "Оформление сохранено."
                    else:
                        note = "Оформление уже изменено в другом окне. Откройте /balance заново."
            if isinstance(key, int):
                self.tab = key
                self.field = None
                self.style = self.data["style"].copy()
            elif key == "more_styles":
                self.chunk += 1
            elif key == "field":
                self.chunk = 0
                self.field = value
            elif key == "choose" and self.field:
                options = self.data["options"]
                if (
                    value
                    not in options["Фон" if self.field == "Пресет" else self.field]
                ):
                    return
                if self.field == "Пресет":
                    self.style = preset(value)
                else:
                    self.style[self.field] = value
            elif key == "reset":
                self.style = preset("Классика")
            elif key in ("Сутки", "Неделя", "Месяц"):
                self.data["span"] = key
            elif key == "period":
                self.period = PERIODS.index(value)
            elif key in ("prev", "next"):
                self.page = max(
                    0,
                    min(
                        (len(self.data["badges"]) - 1) // 6,
                        self.page + (1 if key == "next" else -1),
                    ),
                )
            file = await self.render(note)
            await i.edit_original_response(attachments=[file], view=self)


PERIODS = ("За сезон", "За 7 дней", "Сегодня")


async def setup(bot):
    await bot.add_cog(Profile(bot))
