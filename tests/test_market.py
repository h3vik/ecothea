"""Offline flows on a disposable bot database."""

import asyncio
import io
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch, AsyncMock
import aiosqlite
from PIL import Image
from core import db as schema, exchange as ex
from ui import exchange_views as views, market_art as art
from cogs import cases, inventory


def person(uid):
    return NS(id=uid, display_name=f"Игрок {uid}", bot=False, roles=[], mention=f"<@{uid}>")


def interaction(uid):
    return NS(
        user=person(uid),
        guild=NS(get_role=lambda rid: None),
        response=AsyncMock(),
        followup=AsyncMock(),
        edit_original_response=AsyncMock(),
    )


class Market(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "test.db"
        for mod in (schema, cases, inventory):
            self.enterContext(patch.object(mod, "DB_PATH", self.path))
        await schema.init_db()
        self.db = await aiosqlite.connect(self.path)
        self.addAsyncCleanup(self.db.close)
        self.q = self.db.execute_fetchall
        await self.db.executescript("""
        INSERT INTO users(user_id,balance) VALUES(1,10000),(2,12000);
        INSERT INTO cases(id,price,name) VALUES (8,2500,'Горничная'),(5,60000,'Легендарный');
        INSERT INTO shop_items(id,name,price,role_id) VALUES(41,'Вип-Клиент',700000,101),(42,'Егич на час',0,NULL);
        INSERT INTO case_items(case_id,item_type,item_id,weight) VALUES (8,'item',42,1);
        INSERT INTO case_items(case_id,item_type,role_id,weight) VALUES (5,'role',101,3);
        UPDATE settings SET jackpot_chance=0;
        """)
        await ex.grant(self.db, 1, 41, 5)
        await ex.grant(self.db, 2, 42, 8)
        await self.db.commit()
        (self.a,) = await ex.bag(self.db, 1)
        (self.b,) = await ex.bag(self.db, 2)
        self.offers = (ex.Offer((self.a,), 2000), ex.Offer((self.b,), 1000))

    async def balances(self):
        return await self.q("SELECT balance FROM users WHERE user_id IN (1,2) ORDER BY user_id")

    async def test_pricing_and_idempotence(self):
        await schema.init_db()
        self.assertEqual((self.a.quote, self.b.quote), (350000, 1250))
        await self.db.execute("INSERT INTO inventory(user_id,item_id) VALUES(1,41)")
        await self.db.commit()
        bought = (await ex.bag(self.db, 1))[0]
        self.assertEqual(bought.quote, 0)
        with self.assertRaises(ex.Changed):
            await ex.sell(self.db, 1, bought)
        await self.db.execute("UPDATE shop_items SET price=120000 WHERE id=41")
        await self.db.commit()
        with self.assertRaises(ex.Changed):
            await ex.sell(self.db, 1, self.a)
        self.assertEqual(len(await ex.bag(self.db, 1)), 2)
        self.assertEqual(await self.balances(), [(10000,), (12000,)])

    async def test_sell_twice(self):
        async def sale():
            async with aiosqlite.connect(self.path) as db:
                try:
                    return await ex.sell(db, 1, self.a)
                except ex.Changed:
                    return 0

        self.assertEqual(sum(await asyncio.gather(sale(), sale())), 350000)
        self.assertEqual(await self.balances(), [(360000,), (12000,)])

    async def test_swap_both_ways(self):
        await ex.settle(self.db, "t", (1, 2), self.offers)
        self.assertEqual(await self.balances(), [(8980,), (12960,)])
        self.assertEqual(await ex.bag(self.db, 1), [self.b])
        self.assertEqual(await ex.bag(self.db, 2), [self.a])
        with self.assertRaises(ex.Changed):
            await ex.settle(self.db, "t", (1, 2), tuple(reversed(self.offers)))
        self.assertEqual(await ex.sell(self.db, 2, self.a), 350000)

    async def test_rollback_after_debit(self):
        await self.db.execute("UPDATE users SET balance=300 WHERE user_id=2")
        await self.db.commit()
        with self.assertRaises(ex.Changed):
            await ex.settle(self.db, "t", (1, 2), self.offers)
        self.assertEqual(await self.balances(), [(10000,), (300,)])
        self.assertEqual(await self.q("SELECT * FROM trade_receipts"), [])
        self.assertEqual(await ex.bag(self.db, 1), [self.a])

    async def test_invalid_offers(self):
        for bad in [
            ex.Offer((self.a, self.a)),
            ex.Offer((self.b,)),
            ex.Offer((), -9),
            ex.Offer((), 50001),
            ex.Offer(),
        ]:
            with self.assertRaises(ex.Changed):
                await ex.settle(self.db, "bad", (1, 2), (bad, self.offers[1]))
        self.assertEqual(await self.balances(), [(10000,), (12000,)])

    async def test_trade_vs_sale(self):
        async def sale():
            async with aiosqlite.connect(self.path) as db:
                try:
                    await ex.sell(db, 1, self.a)
                    return "sale"
                except ex.Changed:
                    return ""

        async def exchange():
            async with aiosqlite.connect(self.path) as db:
                try:
                    await ex.settle(db, "t", (1, 2), self.offers)
                    return "trade"
                except ex.Changed:
                    return ""

        outcomes = await asyncio.gather(sale(), exchange())
        self.assertEqual(outcomes.count(""), 1)
        self.assertEqual(
            await self.balances(), [(360000,), (12000,)] if "sale" in outcomes else [(8980,), (12960,)]
        )

    async def test_changed_charges(self):
        sku = (await self.q("SELECT id FROM season_goods WHERE code='energy'"))[0][0]
        await ex.grant(self.db, 1, sku, 8)
        await self.db.execute("UPDATE users SET last_work=? WHERE user_id=1", (time.time(),))
        await self.db.commit()
        item = (await ex.bag(self.db, 1))[0]
        await inventory.activate(self.db, person(1), None, item.name)
        with self.assertRaises(ex.Changed):
            await ex.settle(self.db, "t", (1, 2), (ex.Offer((item,)), self.offers[1]))
        fresh = (await ex.bag(self.db, 1))[0]
        self.assertEqual((fresh.charges, fresh.quote), (4, 1600))
        await ex.settle(self.db, "t", (1, 2), (ex.Offer((fresh,)), self.offers[1]))
        self.assertIn(fresh, await ex.bag(self.db, 2))

    async def test_trade_ui(self):
        t = views.Trade(person(1), person(2), self.path)
        t.message = AsyncMock()
        text, files = await t.render()
        self.assertIn("<@2>", text)
        self.assertTrue(files)
        self.assertFalse(await t.view.interaction_check(interaction(3)))
        await t.change(1, 0, "accept")
        self.assertTrue(t.pending)
        await t.change(2, 0, "accept")
        self.assertFalse(t.pending)
        await t.change(1, t.version, "items", (self.a,))
        await t.change(2, t.version, "coins", 300)
        old = t.version
        await t.change(1, old, "ready")
        self.assertEqual(t.ready, [True, False])
        await t.change(2, old, "coins", 100)
        self.assertEqual(t.ready, [False, False])
        await t.change(1, old, "ready")
        self.assertEqual(t.ready, [False, False])
        await asyncio.gather(t.change(1, t.version, "ready"), t.change(2, t.version, "ready"))
        self.assertTrue(t.closed)
        self.assertEqual(await self.balances(), [(10098,), (11900,)])
        self.assertEqual(await self.q("SELECT count(*) FROM trade_receipts"), [(1,)])

    async def test_cancel_and_timeout(self):
        for mode in ["cancel", "expire"]:
            t = views.Trade(person(1), person(2), self.path)
            t.message = AsyncMock()
            await t.change(2, 0, "accept")
            if mode == "cancel":
                await t.change(2, t.version, "cancel")
            else:
                t.end = 0
                await t.expire()
            self.assertTrue(t.closed)
            self.assertEqual(await self.balances(), [(10000,), (12000,)])

    async def test_sale_and_picker(self):
        i = interaction(1)
        await inventory.Inventory.inventory.callback(None, i)
        self.assertIsInstance(i.response.send_message.await_args.kwargs["view"], views.SellButton)
        await views.start_sale(i, self.path)
        picker = i.edit_original_response.await_args.kwargs["view"]
        picker.children[0]._values = [str(self.a.id)]
        await picker.children[0].callback(i)
        view = i.response.edit_message.await_args.kwargs["view"]
        await asyncio.gather(view.confirm(i), view.confirm(i))
        self.assertEqual(await self.balances(), [(360000,), (12000,)])

    async def test_case_pool_and_stop(self):
        h = []
        with patch("random.randint", return_value=1):
            await cases._roll_single_case(
                self.db, None, person(1), 8, "*", (0, 0, None), [("item", 0, 0, None, 42, 1)], h
            )
            await cases._roll_single_case(self.db, None, person(1), 5, "*", (100, 6000, 101), [], h)
        self.assertEqual([(x.color, x.icon) for x in h], [(art.GOLD, "maid"), (art.GOLD, "crown")])
        self.assertEqual([x.case for x in await ex.bag(self.db, 1)], [5, 8, 5])
        gif, png = await asyncio.to_thread(
            art.reel, "Кейс Горничной", [art.EMPTY, art.JACK, h[0]], h[:1], 1, "×1"
        )
        anim = Image.open(io.BytesIO(gif))
        self.assertGreater(anim.n_frames, 50)
        self.assertLessEqual(len(gif), 8_000_000)
        self.assertEqual(Image.open(io.BytesIO(png)).size, anim.size)
        anim.seek(anim.n_frames - 1)
        a = anim.convert("RGB")
        expected = art.tile(h[0])
        x, y = 400, 78 + 65
        self.assertLess(sum(abs(l - r) for l, r in zip(a.getpixel((x, y)), expected.getpixel((77, 65)))), 100)

    async def test_gif_failure_no_reroll(self):
        from cogs.economy import Economy

        await Economy(None)._ensure_server_fund(self.db)
        i = interaction(1)
        with (
            patch.object(art, "reel", side_effect=OSError("image error")),
            self.assertLogs("cogs.cases", level="ERROR"),
        ):
            await cases.CaseOpenButton(8, "Горничная", 2500, "*", owner_id=1).callback(i)
        self.assertEqual(await self.q("SELECT cases_opened FROM users WHERE user_id=1"), [(1,)])
        self.assertEqual(i.followup.send.return_value.edit.await_args.kwargs["attachments"], [])

    async def test_offer_editing_and_private_picker(self):
        trade = views.Trade(person(1), person(2), self.path)
        trade.message = AsyncMock()
        await trade.change(2, 0, "accept")
        i = interaction(1)
        await trade.view.items(i)
        picker = i.edit_original_response.await_args.kwargs["view"]
        picker.children[0]._values = [str(self.a.id)]
        await picker.children[0].callback(i)
        await picker.apply(i)
        self.assertEqual(trade.offers[0].items, (self.a,))
        other = interaction(2)
        await trade.view.coins(other)
        modal = other.response.send_modal.await_args.args[0]
        modal.amount._value = "12 000"
        await modal.on_submit(other)
        self.assertEqual(trade.offers[1].net, 11760)
        await trade.change(1, trade.version, "ready")
        await ex.sell(self.db, 1, self.a)
        await trade.change(2, trade.version, "ready")
        self.assertEqual(trade.ready, [False, False])
        self.assertEqual(await self.balances(), [(360000,), (12000,)])

    async def test_gift(self):
        t = views.Trade(person(1), person(2), self.path)
        t.message = AsyncMock()
        await t.change(2, 0, "accept")
        await t.change(1, t.version, "items", (self.a,))
        await t.change(2, t.version, "ready")
        i = interaction(1)
        await t.view.ready(i)
        confirm = i.response.send_message.await_args.kwargs["view"]
        self.assertFalse(await confirm.interaction_check(interaction(2)))
        self.assertFalse(t.ready[0])
        await t.change(1,t.version,"coins",300)
        await confirm.confirm(i)
        self.assertEqual(t.ready,[False,False])
        await t.view.ready(i)
        await i.response.send_message.await_args.kwargs["view"].confirm(i)
        self.assertEqual(t.ready,[True,False])
        await t.change(2,t.version,"ready")
        self.assertTrue(t.closed)
        self.assertIn(self.a,await ex.bag(self.db,2))
        self.assertEqual(await self.balances(),[(9700,),(12294,)])

    async def test_million(self):
        with self.assertRaises(ex.Changed):
            ex.validate((ex.Offer((),50001),ex.Offer()))
        with self.assertRaises(ex.Changed):
            ex.validate((ex.Offer((self.a,)),ex.Offer((),1000001)))
        await self.db.execute("UPDATE users SET balance=1000000 WHERE user_id=2")
        await self.db.commit()
        await ex.settle(self.db,"large",(1,2),(ex.Offer((self.a,)),ex.Offer((),1000000)))
        self.assertEqual(await self.balances(),[(990000,),(0,)])

    async def test_cash_gift_and_emoji(self):
        self.assertEqual(art.clean("❄️ ・ <:Coin:1234> ⭐️ Зимний кейс 🎁"),"Зимний кейс")
        await self.db.execute("UPDATE users SET bank_balance=-12980 WHERE user_id=2")
        await self.db.commit()
        await ex.settle(self.db,"give",(1,2),(ex.Offer((),1000),ex.Offer()),gift_by=1)
        self.assertEqual(await self.balances(),[(9000,),(12980,)])
        self.assertEqual(await self.q("SELECT aid_done FROM users WHERE user_id=2"),[(1,)])
