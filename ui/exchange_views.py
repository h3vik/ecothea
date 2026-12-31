"""Discord UI for case buyback and short-lived, two-party exchanges."""

import asyncio
import io
import logging
import time
import uuid
from dataclasses import replace

import aiosqlite
import discord

from core import exchange as ex
from core.config import DB_TIMEOUT
from core.season import COIN
from ui.market_art import trade_card, number

log = logging.getLogger(__name__)
Style = discord.ButtonStyle
PAGE = 20
NO_PING = discord.AllowedMentions.none()


def connect(path):
    return aiosqlite.connect(path, timeout=DB_TIMEOUT)


def button(view, label, fn, style=Style.secondary, row=0, disabled=False):
    b = discord.ui.Button(label=label, style=style, row=row, disabled=disabled)
    b.callback = fn
    view.add_item(b)


def display(item):
    return discord.utils.escape_markdown(item.label.replace("\n", " "))[:106]


class OwnerView(discord.ui.View):
    def __init__(self, uid):
        super().__init__(timeout=150)
        self.uid = uid

    async def interaction_check(self, i):
        if i.user.id == self.uid:
            return True
        await i.response.send_message("Откройте свой инвентарь.", ephemeral=True)
        return False


class SellButton(OwnerView):
    def __init__(self, uid, path):
        super().__init__(uid)
        self.path = path
        button(self, "Продать приз", self.open, Style.success)

    async def open(self, i):
        await start_sale(i, self.path)


async def start_sale(i, path):
    await i.response.defer(ephemeral=True, thinking=True)
    async with connect(path) as db:
        prizes = [x for x in await ex.bag(db, i.user.id) if x.quote]
    if not prizes:
        return await i.edit_original_response(
            content="Нет призов для выкупа. Бот принимает предметы и роли из кейсов с известной ценой."
        )
    view = Picker(i.user.id, path, prizes)
    await i.edit_original_response(content=view.title(), view=view)


class Sale(OwnerView):
    def __init__(self, uid, path, item):
        super().__init__(uid)
        self.item, self.path = item, path
        button(self, "Продать за " + number(item.quote), self.confirm, Style.success)
        button(self, "Отмена", self.cancel, Style.secondary)
        self.lock = asyncio.Lock()
        self.closed = False

    async def cancel(self, i):
        async with self.lock:
            if self.closed:
                return await i.response.defer()
            self.closed = True
            self.stop()
            await i.response.edit_message(content="Продажа отменена.", view=None)

    async def confirm(self, i):
        await i.response.defer()
        async with self.lock:
            if self.closed:
                return
            try:
                async with connect(self.path) as db:
                    amount = await ex.sell(db, self.uid, self.item)
                text = f"Продано **{display(self.item)}**. Получено **{number(amount)}** {COIN}."
            except ex.Changed as e:
                text = str(e)
            self.closed = True
            self.stop()
            await i.edit_original_response(content=text, view=None, allowed_mentions=NO_PING)


class Picker(OwnerView):
    """Individual copies remain distinct, including partially used items."""

    def __init__(self, uid, path, items, trade=None):
        super().__init__(uid)
        self.path, self.items, self.trade = path, items, trade
        self.page = 0
        self.chosen = set()
        self.version = None
        if trade:
            self.version = trade.version
            offer = trade.offers[trade.players.index(uid)]
            self.chosen = {x.id for x in items if x in offer.items}
        self.build()

    def title(self):
        page = f"Страница {self.page + 1}/{max(1, (len(self.items) + PAGE - 1) // PAGE)}"
        if not self.trade:
            return f"**Продажа боту** · {page}\nВыберите один приз. В списке уже указана сумма выкупа."
        return (
            f"**Ваши предметы** · {page}\nОтметьте до {ex.MAX_SLOTS} экземпляров и нажмите «Применить». "
            "Чтобы убрать предмет, снимите отметку.\n"
            + (
                "\n".join(f"• {display(x)}  ·  №{abs(x.id)}" for x in self.items if x.id in self.chosen)
                or "Ничего не выбрано."
            )
        )

    def build(self):
        self.clear_items()
        part = self.items[self.page * PAGE : (self.page + 1) * PAGE]
        if part:
            opts = []
            for x in part:
                hint = f"№{abs(x.id)}"
                if x.category == "token":
                    hint += " · не активирован, сохраняется после вайпа"
                elif not self.trade:
                    hint += f" · выкуп за {number(x.quote)} мон."
                elif x.quote:
                    hint += f" · приз из кейса, выкуп {number(x.quote)} мон."
                opts.append(
                    discord.SelectOption(
                        label=x.label[:100],
                        description=hint[:100],
                        value=str(x.id),
                        default=x.id in self.chosen,
                    )
                )
            sel = discord.ui.Select(
                placeholder="Выберите предметы" if self.trade else "Какой приз продать?",
                options=opts,
                min_values=0 if self.trade else 1,
                max_values=min(ex.MAX_SLOTS, len(opts)) if self.trade else 1,
                row=0,
            )

            async def select(i):
                values = set(map(int, sel.values))
                if not self.trade:
                    item = next(x for x in part if x.id in values)
                    basis = "цены в магазине" if item.price > 0 else "цены исходного кейса"
                    extra = " с учётом оставшихся зарядов" if item.code == "energy" else ""
                    self.stop()
                    return await i.response.edit_message(
                        content=f"Продать **{display(item)}** (№{item.id}) за **{number(item.quote)}** {COIN}?\nЭто половина {basis}{extra}. Продажа окончательная.",
                        view=Sale(self.uid, self.path, item),
                        allowed_mentions=NO_PING,
                    )
                updated = (self.chosen - {x.id for x in part}) | values
                if len(updated) > ex.MAX_SLOTS:
                    return await i.response.send_message(
                        "Сначала уберите лишние предметы. Всего доступно 6 мест.", ephemeral=True
                    )
                self.chosen = updated
                await self.refresh(i)

            sel.callback = select
            self.add_item(sel)
        if len(self.items) > PAGE:
            button(self, "Назад", self.prev, row=1, disabled=self.page == 0)
            button(self, "Далее", self.next, row=1, disabled=(self.page + 1) * PAGE >= len(self.items))
        if self.trade:
            button(self, "Применить", self.apply, Style.success, 2)
            button(self, "Убрать все", self.clear, Style.secondary, 2)

    async def refresh(self, i):
        self.build()
        await i.response.edit_message(content=self.title(), view=self, allowed_mentions=NO_PING)

    async def prev(self, i):
        self.page = max(0, self.page - 1)
        await self.refresh(i)

    async def next(self, i):
        self.page = min((len(self.items) - 1) // PAGE, self.page + 1)
        await self.refresh(i)

    async def clear(self, i):
        self.chosen.clear()
        await self.refresh(i)

    async def apply(self, i):
        await i.response.defer()
        offer = tuple(x for x in self.items if x.id in self.chosen)
        text = await self.trade.change(i.user.id, self.version, "items", offer)
        self.stop()
        await i.edit_original_response(content=text, view=None)


class Coins(discord.ui.Modal, title="Монеты для обмена"):
    def __init__(self, trade, side):
        super().__init__(timeout=120)
        self.trade, self.side, self.version = trade, side, trade.version
        self.amount = discord.ui.TextInput(
            label="Сумма от 0 до 1 000 000 · комиссия 2%",
            max_length=9,
            default=str(trade.offers[side].coins),
            placeholder="0 убирает монеты из предложения",
        )
        self.add_item(self.amount)

    async def on_submit(self, i):
        text = "".join(self.amount.value.split())
        if not text.isdecimal() or int(text) > ex.MAX_COINS:
            return await i.response.send_message("Введите целое число от 0 до 1 000 000.", ephemeral=True)
        await i.response.defer(ephemeral=True, thinking=True)
        msg = await self.trade.change(i.user.id, self.version, "coins", int(text))
        await i.edit_original_response(content=msg)


class GiftConfirm(OwnerView):
    def __init__(self, trade, uid, version):
        super().__init__(uid)
        self.trade, self.version = trade, version
        button(self, "Да, подарить", self.confirm, Style.danger)
        button(self, "Вернуться", self.back)

    async def confirm(self, i):
        await i.response.defer()
        msg = await self.trade.change(i.user.id, self.version, "gift")
        self.stop()
        await i.edit_original_response(content=msg, view=None)

    async def back(self, i):
        self.stop()
        await i.response.edit_message(content="Вы не подтвердили подарок.", view=None)


class TradeView(discord.ui.View):
    def __init__(self, trade):
        super().__init__(timeout=310)
        self.trade, self.version = trade, trade.version
        if trade.pending:
            button(self, "Принять приглашение", self.accept, Style.success)
            button(self, "Отказаться", self.cancel, Style.danger)
        else:
            button(self, "Предметы", self.items, Style.primary)
            button(self, "Монеты", self.coins, Style.primary)
            button(self, "Готов / не готов", self.ready, Style.success)
            button(self, "Отменить обмен", self.cancel, Style.danger)

    async def interaction_check(self, i):
        if i.user.id not in self.trade.players:
            await i.response.send_message("Только участники могут менять этот обмен.", ephemeral=True)
            return False
        return True

    async def items(self, i):
        await i.response.defer(thinking=True, ephemeral=True)
        t = self.trade
        async with connect(t.path) as db:
            items = await ex.bag(db, i.user.id, guild=t.guild)
        if self.version != t.version or t.closed:
            return await i.edit_original_response(content="Обмен изменился. Откройте новый список.")
        if not items and not t.offers[t.players.index(i.user.id)].items:
            return await i.edit_original_response(content="Инвентарь пуст. Вы можете предложить монеты.")
        picker = Picker(i.user.id, t.path, items, t)
        await i.edit_original_response(content=picker.title(), view=picker, allowed_mentions=NO_PING)

    async def coins(self, i):
        await i.response.send_modal(Coins(self.trade, self.trade.players.index(i.user.id)))

    async def action(self, i, op):
        await i.response.defer()
        msg = await self.trade.change(i.user.id, self.version, op)
        if msg and msg != "Предложение обновлено.":
            await i.followup.send(msg, ephemeral=True)

    async def ready(self, i):
        t = self.trade
        side = t.players.index(i.user.id)
        if self.version == t.version and ex.donor(t.offers) == side and not t.ready[side]:
            try:
                ex.validate(t.offers)
            except ex.Changed as e:
                return await i.response.send_message(str(e), ephemeral=True)
            o = t.offers[side]
            details = [display(x) for x in o.items]
            if o.coins:
                details.append(f"{number(o.coins)} {COIN} (после комиссии {number(o.net)})")
            return await i.response.send_message(
                f"⚠️ **Подарок без оплаты**\nВы отдаёте <@{t.players[1-side]}> " + ", ".join(details)
                + ".\n**Взамен вы ничего не получите.** После подтверждения обоих игроков отменить передачу нельзя. Подарить?",
                view=GiftConfirm(t, i.user.id, self.version), ephemeral=True, allowed_mentions=NO_PING)
        await self.action(i, "ready")

    async def cancel(self, i):
        await self.action(i, "cancel")

    async def accept(self, i):
        await self.action(i, "accept")


class Trade:
    def __init__(self, first, second, path, guild=None):
        self.guild = guild
        self.path = path
        self.players = (first.id, second.id)
        self.names = (first.display_name, second.display_name)
        self.token = uuid.uuid4().hex
        self.offers = [ex.Offer(), ex.Offer()]
        self.ready = [False, False]
        self.gift_by = None
        self.pending = True
        self.closed = False
        self.version = 0
        self.lock = asyncio.Lock()
        self.end = int(time.time()) + 300
        self.view = self.timer = self.message = None

    async def render(self, status=None):
        status = status or ("Приглашение" if self.pending else "Предложение")
        a, b = self.players
        text = f"<@{a}> ⇄ <@{b}>"
        if not self.closed:
            text += f"  ·  до <t:{self.end}:R>"
            if self.pending:
                text += "\nПримите приглашение, чтобы выбрать предметы и монеты."
            else:
                text += "\nОба нажмите «Готов» для обмена. Любая правка сбросит подтверждения. Комиссия с монет 2%."
                text += "\nБез предметов до 50 000, с предметом до 1 000 000 на игрока."
                if ex.donor(self.offers) is not None:
                    text += "\n🎁 Если оставить одну сторону пустой, это будет подарок."
        else:
            text += "  ·  **" + ("Обмен завершён" if status == "Готово" else status) + "**"
        if not self.pending and status not in ("Отменён", "Срок истёк"):
            for uid, offer, ok in zip(self.players, self.offers, self.ready):
                labels = ", ".join(display(x) for x in offer.items)
                money = (
                    f"{number(offer.coins)} {COIN} (получателю {number(offer.net)})" if offer.coins else ""
                )
                detail = " + ".join(x for x in (labels, money) if x) or "пока пусто"
                text += f"\n{'✅' if ok else '▫️'} <@{uid}>  ·  {detail}"
        try:
            raw = await asyncio.to_thread(
                trade_card, self.names, tuple(self.offers), tuple(self.ready), status
            )
            files = [discord.File(io.BytesIO(raw), filename="trade.png")]
        except Exception:
            log.exception("Не удалось создать карточку обмена")
            files = []
        if self.view:
            self.view.stop()
        self.view = None if self.closed else TradeView(self)
        return text, files

    async def update(self, status=None):
        text, files = await self.render(status)
        try:
            await self.message.edit(content=text, attachments=files, view=self.view, allowed_mentions=NO_PING)
        except discord.HTTPException:
            try:
                await self.message.edit(
                    content=text, attachments=[], view=self.view, allowed_mentions=NO_PING
                )
            except discord.HTTPException:
                log.exception("Не удалось обновить обмен %s", self.token)
                return False
        return True

    async def expire(self):
        await asyncio.sleep(max(0, self.end - time.time()))
        async with self.lock:
            if not self.closed:
                self.closed = True
                self.ready = [False, False]
                await self.update("Срок истёк")

    async def change(self, uid, version, op, value=None):
        async with self.lock:
            if self.closed or time.time() >= self.end:
                return "Обмен закрыт."
            if uid not in self.players:
                return "Вы не участвуете в обмене."
            if self.version != version:
                return "Предложение изменилось. Проверьте карточку и повторите действие."
            side = self.players.index(uid)
            status = None
            try:
                if op == "cancel":
                    status = "Отменён"
                    self.closed = True
                    self.ready = [False, False]
                elif self.pending:
                    if op != "accept" or side != 1:
                        return "Принять приглашение может только второй игрок."
                    self.pending = False
                    self.version += 1
                elif op in ("items", "coins"):
                    if op == "coins" and (type(value) != int or not 0 <= value <= ex.MAX_COINS):
                        raise ex.Changed("Введите от 0 до 1 000 000 монет.")
                    if op == "items" and len(value) > ex.MAX_SLOTS:
                        raise ex.Changed("До 6 предметов на игрока.")
                    updated = replace(self.offers[side], **{op: value})
                    async with connect(self.path) as db:
                        await ex.check(db, uid, updated.items, guild=self.guild)
                        balance = await db.execute_fetchall(
                            "SELECT balance FROM users WHERE user_id=?", (uid,)
                        )
                        if updated.coins and updated.coins > (balance[0][0] if balance else 0):
                            raise ex.Changed("Недостаточно монет в кошельке.")
                    if updated == self.offers[side]:
                        return "Предложение не изменилось."
                    if op == "coins" and value > ex.CASH_LIMIT and not any(o.items for o in self.offers):
                        raise ex.Changed("Сначала добавьте предмет с любой стороны, затем укажите сумму выше 50 000.")
                    self.gift_by = None
                    self.offers[side] = updated
                    self.ready = [False, False]
                    self.version += 1
                elif op in ("ready", "gift"):
                    ex.validate(self.offers)
                    if ex.donor(self.offers) == side:
                        if op == "gift" and not self.ready[side]:
                            self.gift_by = uid
                        elif op == "ready" and self.ready[side]:
                            self.gift_by = None
                        else:
                            return "Подтвердите подарок в отдельном окне."
                        self.version += 1
                    elif op == "gift":
                        return "Предложение изменилось."
                    self.ready[side] = not self.ready[side]
                    if all(self.ready):
                        async with connect(self.path) as db:
                            await ex.settle(db, self.token, self.players, self.offers, gift_by=self.gift_by, guild=self.guild)
                        self.closed = True
                        status = "Готово"
                else:
                    return "Эта кнопка больше недоступна."
            except ex.Changed as e:
                if op in ("ready", "gift") and all(self.ready):
                    self.gift_by = None
                    self.ready = [False, False]
                    self.version += 1
                    await self.update()
                return str(e)
            if self.closed and self.timer:
                self.timer.cancel()
            if not await self.update(status):
                self.closed = True
                return (
                    "Обмен завершён. Проверьте /inventory."
                    if status == "Готово"
                    else "Обмен закрыт без списаний."
                )
            return "Предложение обновлено."


async def invite(i, member, path):
    if i.user.id == member.id or member.bot:
        return await i.response.send_message("Выберите другого игрока.", ephemeral=True)
    trade = Trade(i.user, member, path, getattr(i, "guild_id", None))
    await i.response.defer()
    text, files = await trade.render()
    trade.message = await i.edit_original_response(
        content=text,
        attachments=files,
        view=trade.view,
        allowed_mentions=discord.AllowedMentions(users=[member], roles=False, everyone=False),
    )
    trade.timer = asyncio.create_task(trade.expire())
