"""Private, live Discord Components V2 quest board."""

import logging
from core.season import COIN, bonus
from contextlib import closing
from pathlib import Path
from datetime import datetime

import aiosqlite
import discord
from discord import app_commands
from discord.ext import commands

from core import quest_guild as team
from core import quest_service as service
from core.config import DB_PATH, DB_TIMEOUT
from core.quest_catalog import (
    CATALOG,
    CONTRACTS,
    LIMITS,
    PRICES,
    RARITY,
    RATES,
    WEIGHTS,
    deadlines,
    describe,
    periods,
)

log = logging.getLogger(__name__)
STYLE = discord.ButtonStyle
Text = discord.ui.TextDisplay
Row = discord.ui.ActionRow


def number(n):
    return f"{n:,}".replace(",", " ")


def meter(n, total):
    filled = min(10, n * 10 // max(1, total))
    return "🟩" * filled + "⬜" * (10 - filled)


class Button(discord.ui.Button):
    def __init__(self, label, op, *args, style=STYLE.secondary, disabled=False):
        super().__init__(label=label, style=style, disabled=disabled)
        self.action = (op, *args)

    async def callback(self, interaction):
        await self.view.handle(interaction, *self.action)


class Menu(discord.ui.Select):
    def __init__(self, op, title, choices, quote=None):
        super().__init__(placeholder=title, options=choices)
        self.op, self.quote = op, quote

    async def callback(self, interaction):
        await self.view.handle(interaction, self.op, self.values[0], self.quote)


ASSETS = Path(__file__).resolve().parents[1] / "assets"
PERIODS = {
    "daily": "📅 Ежедневные",
    "weekly": "📆 Еженедельные",
    "monthly": "🗓️ Ежемесячные",
}
PAGES = {
    **PERIODS,
    "contracts": "📜 Контракты",
    "team": "🌍 Сервер",
    "vault": "🎁 Бонусы",
    "details": "📖 Правила",
}
COLORS = {
    "daily": 0x4981E9,
    "weekly": 0x9664EA,
    "monthly": 0xED4948,
    "contracts": 0xF09A32,
    "team": 0x26A875,
    "vault": 0xDB5099,
    "details": 0x22A6B4,
}
EMOJI = {
    "Работа": "💼",
    "Доход": "💰",
    "Игры": "🎲",
    "Предметы": "📦",
    "Общение": "💬",
    "Банк": "🏦",
}
SIGNS = {
    "daily": "🎁",
    "donate": "❤️",
    "voice_income": "🎙️",
    "voice_minutes": "🎙️",
    "casino": "🎰",
    "parasite_income": "🦠",
    "quest_complete": "📜",
}


LUCK_RULES = {
    "work_lucky": "Получите золотую смену в `/work`.",
    "work_return": "После неудачной смены успешно отработайте следующую.",
    "case_item": "Получите предмет или роль из кейса.",
    "fund_finish": "Сделайте взнос, с которым фонд наберёт нужную сумму.",
    "pvp_win": "Победите другого игрока в PvP.",
    "pvp_draw": "Сыграйте вничью в PvP.",
    "roulette_win": "Выиграйте в рулетке.",
    "bj_21": "Наберите ровно 21 очко в одиночном блэкджеке.",
    "ttt_win": "Победите в одиночной игре в крестики-нолики.",
    "coin_sides": "За один день выиграйте в монетку и за орла, и за решку. Порядок не важен.",
}


def instruction(r):
    k = r["quest_type"]
    n = number(r["target"])

    def quantity(one, few, many):
        count = int(r["target"])
        form = (
            many
            if 11 <= count % 100 <= 14
            else one
            if count % 10 == 1
            else few
            if 2 <= count % 10 <= 4
            else many
        )
        return f"**{n}** {form}"

    channel = f"в <#{r['channel_id']}>" if r["channel_id"] else "на сервере"
    money = f"**{n}** {COIN}"
    labels = {
        "daily": "Заберите награду `/daily`" if n == "1" else f"Получите награду `/daily` за **{n}** дн.",
        "work": f"Отработайте {quantity('смену', 'смены', 'смен')} через `/work`",
        "work_income": f"Заработайте {money} через `/work`",
        "earn": f"Заработайте {money}",
        "chat": f"Напишите {quantity('сообщение', 'сообщения', 'сообщений')} {channel}",
        "case": f"Откройте {quantity('кейс', 'кейса', 'кейсов')} в `/cases`",
        "donate": f"Пожертвуйте в фонд {money}",
        "bank": f"Внесите в банк {money}",
        "work_success": f"Успешно завершите {quantity('смену', 'смены', 'смен')}",
        "casino": f"Сыграйте {quantity('партию', 'партии', 'партий')} в казино",
        "voice_minutes": f"Проведите в голосовых каналах **{n} мин** с собеседником",
        "daily_streak": f"Забирайте `/daily` {quantity('день', 'дня', 'дней')} подряд",
        "work_streak": f"Работайте {quantity('день', 'дня', 'дней')} подряд",
        "chat_income": f"Заработайте в чате {money}",
        "voice_income": f"Заработайте в голосовых каналах {money}",
        "shop_spend": f"Потратьте в магазине {money}",
        "parasite_income": f"Получите от Паразита {money}",
        "chat_paid": f"Получите {quantity('выплату', 'выплаты', 'выплат')} за сообщения",
        "pvp_unique": f"Число разных соперников в PvP - **{n}**",
    }
    text = (
        describe(k, r["target"], r["channel_id"], r["text"])
        .replace(" · ", " - ")
        .replace("—", "-")
        .replace("в в <#", "в <#")
    )
    return (
        labels.get(k, text)
        if r.get("builtin")
        or r.get("template_id", 0) in (4, 8, 10, 11, 12, 13, 14, 15, 16)
        or r["text"] == CATALOG.get(k, (None, None, None))[2]
        or "в {channel}" in (r["text"] or "")
        or k == "work_income"
        else text
    )


class QuestView(discord.ui.LayoutView):
    def __init__(self, uid, page, state, rows, now, symbol, notify, goals, origin=None):
        super().__init__(timeout=600)
        self.user_id, self.page, self.symbol, self.now = uid, page, symbol, now
        self.origin = page if page in LIMITS else origin or "daily"
        key = "daily" if page == "swap" else page
        self.banner = ASSETS / ("quests.webp" if key == "daily" else f"quests_{key}.webp")
        parts = []
        if self.banner.is_file():
            parts.extend(
                [
                    discord.ui.MediaGallery(
                        discord.MediaGalleryItem(media=f"attachment://{self.banner.name}")
                    ),
                    discord.ui.Separator(),
                ]
            )
        if page in LIMITS:
            parts.extend(self.calendar([r for r in rows if r["period"] == page]))
            nav = Row(
                Button(
                    "🔕 Отключить уведомления" if notify else "🔔 Включить уведомления",
                    "notify",
                )
            )
            if page == "daily":
                nav.add_item(Button("🔄 Заменить квест", "page", "swap"))
        else:
            if page == "swap":
                parts.extend(self.swaps(state, rows))
            elif page == "vault":
                parts.extend(self.vault(state))
                parts.append(Row(Button("🍀 Удача дня", "page", "details")))
            elif page == "details":
                parts.extend(self.rules(state))
            elif page == "contracts":
                parts.extend(self.contracts(state))
            elif page == "team":
                parts.extend(self.server(goals))
            nav = Row(Button("← К заданиям", "return", style=STYLE.primary))
            parts.append(discord.ui.Separator())
        choices = [
            discord.SelectOption(
                label=label.split(" ", 1)[1],
                emoji=label.split(" ", 1)[0],
                value=k,
                default=k == page,
            )
            for k, label in PAGES.items()
        ]
        parts.append(Row(Menu("page", "Выберите раздел", choices)))
        if page != "team":
            parts.append(nav)
        accent = COLORS[key]
        self.add_item(discord.ui.Container(*parts, accent_colour=discord.Colour(accent)))

    async def render(self, interaction, previous=None):
        if previous == self.banner:
            await interaction.edit_original_response(view=self)
        elif self.banner.is_file():
            with closing(discord.File(self.banner, filename=self.banner.name)) as banner:
                await interaction.edit_original_response(view=self, attachments=[banner])
        else:
            await interaction.edit_original_response(view=self, attachments=[])

    def calendar(self, rows):
        p = self.page
        seconds = max(0, int((deadlines(self.now)[p] - self.now).total_seconds()))
        days, hours, minutes = (
            seconds // 86400,
            seconds // 3600 % 24,
            seconds // 60 % 60,
        )
        left = f"{days}д {hours}ч" if days else f"{hours}ч {minutes}м" if seconds >= 60 else "меньше минуты"
        parts = [
            Text("## 📜 Квесты\nВыполняйте задания, чтобы получать награды!"),
            discord.ui.Separator(),
            Text(f"### {PERIODS[p]} *(сброс через {left})*"),
        ]
        if not rows:
            parts.append(Text("Пока нет доступных заданий."))
        for r in rows:
            k = r["quest_type"]
            name = r["name"] or "Задание"
            icon = SIGNS.get(k, EMOJI.get(CATALOG.get(k, ("",))[0], "📌"))
            tier = 4 if r["is_golden"] else r["tier"]
            mark = f"  {RARITY[tier]}" if tier else ""
            heading = f"{icon} **{name}**{mark}" if name[0].isalnum() else f"**{name}**{mark}"
            target = max(1, r["target"])
            current = r["progress"]
            status = ["", "  ·  Готово", "  ·  ✅ Получено"][r["is_completed"]]
            payout = (
                f"<@&{r['reward_role_id']}>"
                if r["reward_role_id"]
                else f"**{number(r['reward'])}** {self.symbol}"
            )
            parts.append(
                Text(
                    f"{heading}\n{instruction(r)}\n> {meter(current, target)}\n> {number(current)}/{number(target)}{status}\n> 🎁 Награда - {payout}"
                )
            )
            if r["is_completed"] == 1:
                parts.append(Row(Button("🎁 Забрать награду", "claim", r["id"], style=STYLE.success)))
            parts.append(discord.ui.Separator())
        return parts

    def swaps(self, state, rows):
        prices=(0,*PRICES) if state.get("lucky_spec") else PRICES
        used = state["daily"].get("swaps", 0)
        choices = [
            discord.SelectOption(
                label=r["name"][:100],
                value=str(r["id"]),
                description=RARITY[4 if r["is_golden"] else r["tier"]],
            )
            for r in rows
            if r["period"] == "daily" and not r["is_completed"]
        ]
        parts = [
            Text(
                f"## 🔄 Замена ежедневного квеста\nИспользовано {used}/{len(prices)}. Редкость сохраняется.\n{'Две замены бесплатны' if len(prices)==4 else 'Первая замена бесплатная'}, следующие стоят 2 500 и 5 000 {self.symbol}."
            )
        ]
        coupons = state.get("swap_tokens", 0)
        if coupons:
            parts.append(Text(f"🎟️ Купонов на платные замены - **{coupons}**"))
        if choices and used < len(prices):
            price = prices[used]
            parts.append(
                Row(
                    Menu(
                        "replace",
                        "Заменить бесплатно"
                        if not price
                        else "Использовать купон"
                        if coupons
                        else f"Заменить за {number(price)} монет",
                        choices,
                        price,
                    )
                )
            )
        else:
            parts.append(Text("Лимит исчерпан." if used >= len(prices) else "Нет незавершённых заданий."))
        return parts

    def contracts(self, state):
        def condition(k, t):
            return "`" + describe(k, t).replace("`", "") + "`"

        parts = [
            Text(
                "## 📜 Контракты\nМожно выполнять один обычный контракт и один «Большой заказ» одновременно. Дополнительный контракт запускается через `/use`."
            )
        ]
        if state.get("expired_order"):
            parts.append(Text("Срок большого заказа истёк. Дополнительного списания нет."))
        for slot in ("contract", "order"):
            c = state.get(slot)
            if not c:
                continue
            lines = [
                f"### {c['name']}  ·  {number(c['coins'])} {self.symbol}",
                "✅ Все условия выполнены" if c.get("complete") else f"Срок <t:{c['end']}:R>",
            ]
            if c.get("deposit"):
                lines.append(
                    f"Залог {number(c['deposit'])} {self.symbol} вернётся вместе с наградой. При просрочке он сгорит."
                )
            elif c.get("order"):
                lines.append("Если срок истечёт, заказ сгорит. Дополнительного списания нет.")
            for k, t in c["goals"].items():
                n = c["progress"].get(k, 0)
                lines.append(f"{'✅' if n >= t else '◽'} {condition(k, t)}  **{number(n)}/{number(t)}**")
            parts.extend(
                [
                    Text("\n".join(lines)),
                    Row(
                        Button(
                            "Забрать за заказ" if slot == "order" else "Получить выплату",
                            slot + "_pay",
                            disabled=not c.get("complete"),
                            style=STYLE.success,
                        )
                    ),
                ]
            )
        if not state.get("contract"):
            if state.get("expired_contract"):
                old, fee = state["expired_contract"]
                parts.append(
                    Text(
                        f"Срок «{old}» истёк."
                        + (f" Потерян залог {number(fee)} {self.symbol}." if fee else "")
                    )
                )
            parts.append(
                Text(
                    "При подписании вы оставляете залог. Успеете выполнить все условия - получите награду и залог обратно. Опоздаете - потеряете только залог. Засчитываются действия после подписания."
                )
            )
            for code, (name, hours, pay, goals) in CONTRACTS.items():
                details = "\n".join(f"• {condition(k, t)}" for k, t in goals.items())
                parts.append(
                    discord.ui.Section(
                        Text(
                            f"### {name} · {hours} ч\nНаграда **{number(bonus('deal', pay, self.now))}** {self.symbol} · Залог **{number(pay // 5)}** {self.symbol}\n{details}"
                        ),
                        accessory=Button("Подписать", code, style=STYLE.primary),
                    )
                )
        return parts

    def server(self, goals):
        parts = [
            Text(
                f"## 🌍 Общие цели недели\nЗаполните шкалу вместе до **100%**. Весь сервер получит прибавку **{team.BOOST}% от базовой суммы** за `/daily`, обычные смены и чат на **{team.HOURS} ч**. Два усиления одновременно не складываются.\n"
                f"За каждую цель участники делят **{number(team.POOL)}** {self.symbol} по вкладу. Если ваш вклад 1%, вы получите {team.POOL // 100} {self.symbol}. Максимум на игрока - {number(team.MAX_SHARE)} {self.symbol}."
            )
        ]
        can = False
        for week, k, n, total, end, mine, paid, top in goals:
            prev = " · прошлая неделя" if week != periods(self.now)["weekly"] else ""
            amount = team.share(mine, total)
            can |= bool(not paid and n >= total and mine)
            leaders = (
                " · ".join(
                    f"{'Скрыт' if hidden else f'<@{uid}>'} - {100 * points / total:.2f}%"
                    for uid, points, hidden in top
                )
                or "Ещё нет вкладов"
            )
            buff = f"\n⚡ Усиление до <t:{end}:t>" if end > self.now.timestamp() else ""
            parts.append(
                Text(
                    f"### {team.GOALS[k]}{prev} · {100 * n // total}%\n{meter(n, total)} {number(n)}/{number(total)}\n"
                    f"Ваш вклад - {100 * mine / total:.2f}% · {'получено' if paid else 'доля'} {amount} {self.symbol}{buff}\n"
                    f"🏅 {leaders}"
                )
            )
        parts.append(
            Text(
                "-# До закрытия цели учитываются выплаты за чат и до 15 смен в сутки от каждого игрока. Получить долю можно до конца следующей недели."
            )
        )
        parts.append(Row(Button("Получить долю", "collect", style=STYLE.success, disabled=not can)))
        return parts

    def vault(self, state):
        prizes = state.get("medals", [])
        return [
            Text(
                f"## 🎁 Награды за комплекты\n🔥 Полных дней подряд - {state.get('streak', 0)}\n"
                f"📦 Кейсы дня - {state.get('chests', 0)} · 300–500 {self.symbol}\n"
                f"💎 Редкие за неделю - {state.get('rare', 0)} · 1 200–1 800 {self.symbol}\n"
                f"🔑 Золотые ключи - {state.get('keys', 0)} · каждый 7-й день серии\n"
                "Ключ автоматически добавляет 1 400 к следующему кейсу дня. Кейсы комплектов не влияют на квесты."
            ),
            Row(
                Button(
                    "Открыть один кейс",
                    "open",
                    style=STYLE.success,
                    disabled=not (state.get("chests") or state.get("rare")),
                )
            ),
            Text(
                f"🏅 **Медали месяца · {len(prizes)}**\n"
                + (" · ".join(prizes[-12:]) or "Закройте все три задания месяца.")
            ),
        ]

    def rules(self, state):
        luck = state["daily"].get("luck")
        prize = state["daily"].get("luck_paid", bonus("luck", 700 if state.get("lucky_spec") else 350, self.now))
        status = (
            f"✅ Сегодня вы уже получили **{prize} {self.symbol}**. Следующий бонус доступен завтра."
            if luck
            else f"Выполните **любое одно** условие из списка. Бот сам начислит **{prize} {self.symbol}**."
        )
        events = "\n".join(("✅ " if key == luck else "• ") + label for key, label in LUCK_RULES.items())
        odds = "\n".join(
            f"{name} - шанс {weight}%, награда **{number(10 * rate)}** {self.symbol}"
            for name, weight, rate in zip(RARITY, WEIGHTS, RATES)
        )
        return [
            Text(
                "## 📖 Как получать награды\n"
                "Выполняйте задания, даже если ещё не открывали `/quests`. Прогресс засчитывается автоматически. "
                "Когда задание готово, нажмите **«Забрать награду»** до сброса. Оставшееся время указано над заданиями.\n\n"
                "**Что считается заработком?** В заданиях «Заработайте монеты» учитываются выплаты за "
                "`/work`, `/daily`, общение в чате и голосовых каналах, а также доход от Паразита."
            ),
            discord.ui.Separator(),
            Text(
                "### 🎁 За что дают кейсы и медали?\n"
                "Выполните все задания одного периода. В разделе **«Бонусы»** появится награда за комплект.\n"
                f"• {LIMITS['daily']} за день - кейс дня.\n"
                f"• {LIMITS['weekly']} за неделю - редкий кейс.\n"
                f"• {LIMITS['monthly']} за месяц - медаль.\n"
                "Кейсы открываются кнопкой **«Открыть один кейс»**."
            ),
            discord.ui.Separator(),
            Text(
                f"### 🍀 Удача дня\n{status}\n"
                "Бонус выдаётся **один раз в день**. Для получения кейса или медали он не нужен.\n\n" + events
            ),
            discord.ui.Separator(),
            Text(
                "### ⭐ Как редкость влияет на награду?\n"
                "Когда вы получаете новый квест, бот случайно выбирает его редкость. "
                "Процент показывает, как часто выпадает такая редкость. "
                "Вот сколько монет даст ежедневное задание с базовой наградой **1 000**.\n\n"
                + odds
                + "\n\n**В задании уже указана сумма с учётом редкости. Для недельных и месячных заданий прибавка составляет от 0 до 55%. При позднем старте цель и награда могут уменьшиться.** "
                "Если при получении награды у вас действует усиление за донат или есть роль с повышенным множителем, "
                "бот добавит ещё **25%** один раз. Например, вместо 1 500 монет вы получите **1 875**."
            ),
        ]

    async def interaction_check(self, i):
        if i.user.id == self.user_id:
            return True
        await i.response.send_message("Откройте своё меню через /quests.", ephemeral=True)
        return False

    async def handle(self, i, op, *args):
        await i.response.defer()
        page = self.page
        notice = None
        try:
            if op == "page":
                page = args[0]
            elif op == "return":
                page = self.origin
            elif op == "claim":
                notice = await redeem(i.user, args[0])
            elif op != "refresh":
                async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
                    await db.execute("BEGIN IMMEDIATE")
                    now = datetime.now()
                    if op == "replace":
                        notice = await service.replace(db, i.user, int(args[0]), args[1], now)
                        page = "daily"
                    else:
                        notice = await service.action(db, i.user, op, now)
                    await db.commit()
        except service.QuestError as exc:
            notice = str(exc)
        except discord.HTTPException:
            notice = "Discord не выдал роль. Проверьте права бота и повторите получение."
        view = await load_view(i.user, page, self.origin)
        await view.render(i, self.banner)
        if notice:
            await i.followup.send(notice, ephemeral=True)

    async def on_error(self, i, error, item):
        log.exception("Quest board failure", exc_info=error)
        send = i.followup.send if i.response.is_done() else i.response.send_message
        await send(
            "Не удалось обновить меню. Проверьте состояние через /quests.",
            ephemeral=True,
        )


async def redeem(member, qid):
    role_id = None
    async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
        data = await db.execute_fetchall(
            """SELECT reward_role_id,period,last_reset FROM user_quests
            WHERE id=? AND user_id=? AND is_completed=1""",
            (qid, member.id),
        )
        if not data or periods(datetime.now()).get(data[0][1]) != data[0][2]:
            raise service.QuestError("Получение недоступно. Меню обновлено.")
        role_id = data[0][0] or None
        if role_id:
            role = member.guild.get_role(role_id)
            if not role:
                raise service.QuestError("Роль отсутствует на этом сервере.")
            if role not in member.roles:
                await member.add_roles(role, reason="Получение награды за квест")
        await db.execute("BEGIN IMMEDIATE")
        notice = await service.claim(db, member, qid, datetime.now(), role_id)
        await db.commit()
        return notice


async def load_view(member, page="daily", origin=None):
    async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
        await db.execute("BEGIN IMMEDIATE")
        now = datetime.now()
        state, rows, _ = await service.sync(db, member.id, member, now, review=True)
        symbol, notify = (
            await db.execute_fetchall(
                """SELECT currency_symbol,notify_quests FROM users,settings
            WHERE users.user_id=? AND settings.id=1""",
                (member.id,),
            )
        )[0]
        goals = await team.dashboard(db, member.guild, member.id, now) if page == "team" else []
        from core import specs
        state["lucky_spec"]=await specs.active(db,member.id,member)=="luck"
        if page == "swap":
            state["swap_tokens"] = (
                await db.execute_fetchall("SELECT swap_tokens FROM users WHERE user_id=?", (member.id,))
            )[0][0]
        await db.commit()
    return QuestView(member.id, page, state, rows, now, symbol, notify, goals, origin)


class Quests(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="quests", description="Задания, контракты, общие цели и бонусы")
    @app_commands.guild_only()
    async def quests(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        view = await load_view(interaction.user)
        await view.render(interaction)


async def setup(bot):
    await bot.add_cog(Quests(bot))
