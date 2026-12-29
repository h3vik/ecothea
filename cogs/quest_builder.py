"""Quest template library and weekly server settings. All changes target future rolls."""

import aiosqlite
import discord
from discord import app_commands
from discord.ext import commands

from core.config import DB_PATH, DB_TIMEOUT
from core.quest_catalog import CATALOG, LIMITS, LUCK, NAMES, BASE, UNIQUE

GROUPS = sorted({v[0] for k, v in CATALOG.items() if k not in LUCK})
PAGE = 6


def connection():
    return aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT)


def bounds(value, floor=1, ceiling=100000000):
    numbers = [int(x.strip()) for x in value.split(",")]
    if len(numbers) not in (1, 2) or not floor <= numbers[0] <= numbers[-1] <= ceiling:
        raise ValueError
    return numbers[0], numbers[-1]


class Template(discord.ui.Modal):
    def __init__(self, kind, period, row=None):
        _, title, description, *targets = CATALOG[kind]
        super().__init__(title=f"{NAMES[period]} · {title}"[:45])
        self.kind, self.period, self.tid = kind, period, row[0] if row else None
        target = targets[list(LIMITS).index(period)] or 1
        reward = str(BASE[period])
        channel = ""
        if row:
            _, _, title, description, lo, hi, rlo, rhi, role, ch, _, _ = row
            target = f"{lo},{hi}"
            reward = f"роль {role}" if role else f"{rlo},{rhi}"
            channel = str(ch or "")
        self.name_field = discord.ui.TextInput(label="Название", default=title[:50], max_length=50)
        self.desc = discord.ui.TextInput(
            label="Описание с {target} и {channel}",
            style=discord.TextStyle.paragraph,
            default=description[:160],
            max_length=160,
        )
        self.target = discord.ui.TextInput(
            label="Цель или интервал, например 2,5", default=str(target), max_length=23
        )
        self.reward = discord.ui.TextInput(
            label="Монеты, диапазон или «роль ID»", default=reward, max_length=26
        )
        for field in (self.name_field, self.desc, self.target, self.reward):
            self.add_item(field)
        if kind == "chat":
            self.channel = discord.ui.TextInput(
                label="ID канала · пусто для всех", required=False, default=channel, max_length=20
            )
            self.add_item(self.channel)

    async def on_submit(self, i):
        try:
            k, p = self.kind, self.period
            lo, hi = bounds(self.target.value)
            if k in UNIQUE and hi > 64:
                raise ValueError("Для разных объектов максимум 64.")
            days = {"daily": 1, "weekly": 7, "monthly": 31}[p]
            if (k.endswith(("_days", "_streak")) or k == "daily") and hi > days:
                raise ValueError("Цель больше числа дней в периоде.")
            if k == "social_mix" and (lo, hi) != (2, 2):
                raise ValueError("Для двух форматов укажите цель 2.")
            if hi > {"game_modes": 6, "earn_unique_sources": 5}.get(k, 100000000):
                raise ValueError("Столько разных источников или режимов нет.")
            reward = self.reward.value.strip().lower()
            role = channel = None
            if reward.startswith("роль "):
                role = int(reward.split(maxsplit=1)[1])
                obj = i.guild.get_role(role)
                if not obj or not obj.is_assignable():
                    raise ValueError("Бот не может выдать эту роль.")
                rlo = rhi = 0
            else:
                rlo, rhi = bounds(reward, 1, 1000000)
            if k == "chat" and self.channel.value.strip():
                channel = int(self.channel.value)
                if not isinstance(i.guild.get_channel(channel), discord.TextChannel):
                    raise ValueError("Проверьте ID текстового канала.")
            if not self.name_field.value.strip() or not self.desc.value.strip():
                raise ValueError("Задайте название и описание.")
        except (ValueError, IndexError) as err:
            reason = (
                str(err)
                if str(err) and not str(err).startswith("invalid literal")
                else "Проверьте положительные целые числа и порядок границ."
            )
            await i.response.send_message(reason, ephemeral=True)
            return
        args = (self.name_field.value.strip(), self.desc.value.strip(), lo, hi, rlo, rhi, role, channel)
        async with connection() as db:
            if self.tid:
                cur = await db.execute(
                    """UPDATE quest_templates SET title=?,description=?,min_target=?,max_target=?,
                    reward_min=?,reward_max=?,reward_role_id=?,channel_id=?,built_in=0
                    WHERE id=? AND quest_type=? AND period=?""",
                    (*args, self.tid, k, p),
                )
            else:
                cur = await db.execute(
                    """INSERT INTO quest_templates(title,description,min_target,max_target,
                    reward_min,reward_max,reward_role_id,channel_id,quest_type,period)
                    VALUES(?,?,?,?,?,?,?,?,?,?)""",
                    (*args, k, p),
                )
            await db.commit()
            text = (
                f"Сохранён шаблон №{self.tid or cur.lastrowid}. Уже выданные задания не меняются."
                if cur.rowcount
                else "Шаблон уже удалён."
            )
        await i.response.send_message(text, ephemeral=True)


class GoalModal(discord.ui.Modal, title="Цели следующей недели"):
    shifts = discord.ui.TextInput(label="Смены /work", placeholder="400", max_length=6)
    chat = discord.ui.TextInput(label="Награды за чат", placeholder="2000", max_length=6)

    async def on_submit(self, i):
        try:
            x, y = int(self.shifts.value), int(self.chat.value)
            if not 1 <= x <= 40000 or not 1 <= y <= 40000:
                raise ValueError
        except ValueError:
            await i.response.send_message("Допустимы числа от 1 до 40 000.", ephemeral=True)
            return
        async with connection() as db:
            await db.execute("INSERT OR REPLACE INTO quest_rules VALUES(?,?,?)", (i.guild.id, x, y))
            await db.commit()
        await i.response.send_message(
            f"При следующей генерации общих целей — {x} смен и {y} наград за чат.", ephemeral=True
        )


class Select(discord.ui.Select):
    def __init__(self, key, row, title, items, selected=None):
        super().__init__(
            row=row,
            placeholder=title,
            options=[
                discord.SelectOption(label=label[:100], value=str(code), default=code == selected)
                for code, label in items
            ],
        )
        self.key = key

    async def callback(self, i):
        val = self.values[0]
        key = self.key
        if key == "manage":
            key, val = val.split(":")
        if key == "new":
            await i.response.send_modal(Template(val, self.view.period))
        elif key == "edit":
            row = next(r for r in self.view.data if r[0] == int(val))
            await i.response.send_modal(Template(row[1], self.view.period, row))
        elif key == "toggle":
            row = next(r for r in self.view.data if r[0] == int(val))
            async with connection() as db:
                await db.execute(
                    "UPDATE quest_templates SET enabled=? WHERE id=?", (int(not row[-1]), row[0])
                )
                await db.commit()
            await self.view.update(i)
        else:
            setattr(self.view, self.key, val)
            self.view.page = 0
            await self.view.update(i)


class Remove(discord.ui.Modal, title="Удалить свой шаблон"):
    item = discord.ui.TextInput(label="ID пользовательского шаблона", max_length=12)

    async def on_submit(self, i):
        if not self.item.value.isdecimal():
            return await i.response.send_message("Укажите ID числом.", ephemeral=True)
        async with connection() as db:
            cur = await db.execute(
                "DELETE FROM quest_templates WHERE id=? AND built_in=0", (int(self.item.value),)
            )
            await db.commit()
        await i.response.send_message(
            "Удалено. Для обновления выберите период заново."
            if cur.rowcount
            else "Нет пользовательского шаблона с таким ID. Встроенные можно отключить.",
            ephemeral=True,
        )


class Builder(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=600)
        self.period = "daily"
        self.group = "Доход"
        self.page = 0

    async def render(self):
        for item in list(self.children):
            if isinstance(item, Select):
                self.remove_item(item)
        keys = [k for k, v in CATALOG.items() if v[0] == self.group and k not in LUCK]
        async with connection() as db:
            marks = ",".join("?" for _ in keys)
            rows = await db.execute_fetchall(
                f"""SELECT id,quest_type,title,description,min_target,max_target,
                    reward_min,reward_max,reward_role_id,channel_id,built_in,enabled FROM quest_templates
                    WHERE period=? AND built_in>=0 AND quest_type IN ({marks}) ORDER BY id""",
                (self.period, *keys),
            )
        pages = max(1, (len(rows) + PAGE - 1) // PAGE)
        self.page = max(0, min(self.page, pages - 1))
        self.back.disabled = self.page == 0
        self.more.disabled = self.page == pages - 1
        self.data = rows[self.page * PAGE : (self.page + 1) * PAGE]
        self.add_item(Select("period", 0, "Период", NAMES.items(), self.period))
        self.add_item(Select("group", 1, "Раздел", [(g, g) for g in GROUPS], self.group))
        self.add_item(Select("new", 2, "Создать шаблон", [(k, f"{CATALOG[k][1]} · {k}") for k in keys]))
        embed = discord.Embed(
            title=f"Конструктор · {NAMES[self.period]} · {self.group}",
            description="Свои шаблоны имеют приоритет над стандартными того же типа. Цены указаны до редкости и личного бонуса. Изменения действуют при новой выдаче.\n"
            "В списке ниже выберите ✏️ для правки или переключатель для включения и отключения.",
            color=0x638AEA,
        )
        choices = []
        for tid, k, title, desc, lo, hi, rlo, rhi, role, ch, auto, on in self.data:
            label = f"№{tid} · {title}"
            reward = f"<@&{role}>" if role else f"{rlo}–{rhi}"
            embed.add_field(
                name=f"{'🟢' if on else '⏸'} {label} · {'базовый' if auto else 'свой'}",
                value=f"{desc[:160]}\n`{k}` · {lo}–{hi} · 🎁 {reward} " + (f"<#{ch}>" if ch else ""),
                inline=False,
            )
            choices.extend(
                [
                    (f"edit:{tid}", "✏️ " + label),
                    (f"toggle:{tid}", ("⏸ Отключить " if on else "▶ Включить ") + label),
                ]
            )
        if choices:
            self.add_item(Select("manage", 3, "Изменить или переключить шаблон", choices))
        embed.set_footer(
            text=f"Страница {self.page + 1}/{pages} · Шаблонов в разделе {len(rows)} · Удача дня учитывается отдельно"
        )
        return embed

    async def update(self, i):
        await i.response.edit_message(embed=await self.render(), view=self)

    @discord.ui.button(label="Назад", row=4)
    async def back(self, i, button):
        self.page -= 1
        await self.update(i)

    @discord.ui.button(label="Далее", row=4)
    async def more(self, i, button):
        self.page += 1
        await self.update(i)

    @discord.ui.button(label="Цели сервера", row=4, style=discord.ButtonStyle.primary)
    async def goals(self, i, button):
        await i.response.send_modal(GoalModal())

    @discord.ui.button(label="Удалить", row=4, style=discord.ButtonStyle.danger)
    async def delete(self, i, button):
        await i.response.send_modal(Remove())


class QuestBuilder(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="quest_builder", description="Шаблоны заданий и цели сервера")
    @app_commands.default_permissions(administrator=True)
    @app_commands.guild_only()
    async def quest_builder(self, interaction: discord.Interaction):
        view = Builder()
        await interaction.response.send_message(embed=await view.render(), view=view, ephemeral=True)

    @app_commands.command(
        name="resetquests", description="Заменить незавершённые задания без повторной выдачи наград"
    )
    @app_commands.default_permissions(administrator=True)
    @app_commands.guild_only()
    @app_commands.describe(member="Игрок или все игроки общей экономики, если оставить пустым")
    async def resetquests(self, interaction: discord.Interaction, member: discord.Member = None):
        async with connection() as db:
            uid = member.id if member else 0
            await db.execute(
                """INSERT INTO quest_resets VALUES(?,1)
                ON CONFLICT(user_id) DO UPDATE SET revision=revision+1""",
                (uid,),
            )
            await db.commit()
        who = member.mention if member else "все игроки общей экономики"
        await interaction.response.send_message(
            f"При следующей активности обновятся незавершённые задания ({who}). "
            "Прогресс действий, готовые награды, лимиты замен и контракты сохраняются.",
            ephemeral=True,
        )


async def setup(bot):
    await bot.add_cog(QuestBuilder(bot))
