"""Pirate shop regression tests: disposable SQLite, no Discord connection."""
import asyncio
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch, AsyncMock

import aiosqlite
from cogs import cases, economy, inventory, shop, season_admin, special_items
from core import db as schema, pirate, exchange, specs
from ui import market_art as art, pirate as panel


class PirateTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "economy.db"
        for module in (schema, cases, economy, shop, season_admin, special_items, inventory):
            self.enterContext(patch.object(module, "DB_PATH", self.path))
        await schema.init_db()
        self.db = await aiosqlite.connect(self.path)
        self.addAsyncCleanup(self.db.close)
        self.q = self.db.execute_fetchall
        await self.db.executescript("""
            INSERT INTO users(user_id,balance) VALUES(1,10000),(2,0);
            INSERT INTO shop_items(id,name,price,stock,add_balance) VALUES(407,'Тест',2500,3,0);
            INSERT INTO cases(id,price,name) VALUES(17,300,'Тест');
            INSERT INTO case_items(case_id,item_type,weight,amount_min,amount_max) VALUES(17,'money',100,50,50);
            UPDATE settings SET jackpot_chance=0;
        """)
        self.now = time.time()
        self.guild = NS(id=55,get_member=lambda uid: None,get_role=lambda rid: None,roles=[],
                        text_channels=[],voice_channels=[],filesize_limit=10485760)
        self.i = self.interaction()
        self.enterContext(patch.object(cases,"event",return_value="none"))

    def interaction(self, uid=1):
        m = NS(id=uid,mention=f"<@{uid}>",display_name="Игрок",roles=[],guild=self.guild,
               guild_permissions=NS(administrator=False),display_avatar=NS(url="https://example.org/a.png"))
        return NS(user=m,guild=self.guild,guild_id=self.guild.id,response=AsyncMock(),followup=AsyncMock(),
                  channel=None,message=AsyncMock(),edit_original_response=AsyncMock())

    async def preset(self, activate=False):
        self.enterContext(patch.object(pirate.secrets,"randbelow",return_value=0))
        if activate:
            self.assertTrue(await pirate.roll(self.db,self.i,"daily",self.now))
            self.assertTrue(await pirate.activate(self.db,55,1,1,self.now))
        await self.db.commit()

    async def menu(self, i):
        await shop.Shop.shop.callback(shop.Shop(None),i)
        opts = i.response.send_message.await_args.kwargs
        self.assertEqual(opts["file"].filename,opts["view"].banner)
        opts["file"].close()
        return opts["view"]

    def item(self, menu):
        return next(v for v in menu.walk_children()
                    if isinstance(v,shop.ItemBuyButton) and v.item_data[0]==407)

    async def test_shop_repairs_missing_schema(self):
        for table in ("pirate_claims","pirate_tokens","pirate_attempts","pirate_shifts"):
            await self.db.execute("DROP TABLE " + table)
        await self.db.commit()
        await self.menu(self.i)
        await self.preset(activate=True)
        self.assertEqual((await pirate.active(self.db,55,1,self.now)).token,1)

    async def test_orphan_claim(self):
        await self.db.executescript("PRAGMA foreign_keys=OFF; DROP TABLE pirate_tokens; INSERT INTO pirate_claims VALUES(4,'407');")
        self.assertIsNone(await pirate.active(self.db,55,1))
        await self.preset()
        await pirate.roll(self.db,self.i,"daily",self.now)
        self.assertEqual(await pirate.pending(self.db,55,1),[(5,)])

    async def test_legacy(self):
        await self.db.executescript("""
            PRAGMA foreign_keys=ON;
            DROP TABLE pirate_tokens;
            CREATE TABLE pirate_tokens(id INTEGER PRIMARY KEY,guild,season,unlock,uid,source,won,activated,UNIQUE(guild,season));
            INSERT INTO pirate_tokens VALUES(5,55,0,0,1,'work',1,2),(6,55,1,0,1,'daily',3,NULL),(7,55,2,4,NULL,NULL,NULL,NULL);
            INSERT INTO pirate_claims VALUES(5,'407');
            BEGIN IMMEDIATE;
        """)
        await pirate.init(self.db)
        await pirate.init(self.db)
        self.assertEqual(await self.q("SELECT id,activated FROM pirate_tokens ORDER BY id"),[(5,2),(6,None)])
        self.assertEqual(await self.q("SELECT * FROM pirate_claims"),[(5,'407')])
        self.assertEqual(await self.q("PRAGMA foreign_key_check"),[])

    async def test_case_rates(self):
        self.assertEqual(pirate.SCALE, 137500)
        self.assertEqual(pirate.CASES, dict(enumerate([1,2,4,8,16,10,10,10], 1)))
        for key,rate in pirate.CASES.items():
            with patch.object(pirate.secrets,"randbelow",side_effect=[rate,rate-1]):
                for expected in (False,True):
                    self.assertEqual(await pirate.roll(self.db,self.i,"case",self.now,case_id=key),expected)
        self.assertEqual(await self.q("SELECT sum(attempts) FROM pirate_attempts"),[(16,)])

    async def test_command_odds(self):
        for source,scale,threshold in (("daily",137500,10),("work",34000,1)):
            with patch.object(pirate.secrets,"randbelow",side_effect=[threshold,threshold-1]) as draw:
                self.assertFalse(await pirate.roll(self.db,self.i,source,self.now))
                self.assertTrue(await pirate.roll(self.db,self.i,source,self.now+86400))
                draw.assert_called_with(scale)

    async def test_clock_and_race(self):
        await self.preset()
        pirate.secrets.randbelow.side_effect = [pirate.WORK,0,0,0]
        self.assertFalse(await pirate.roll(self.db,self.i,"work",self.now))
        self.assertFalse(await pirate.roll(self.db,self.i,"work",self.now+350))
        self.assertFalse(await pirate.roll(self.db,self.i,"quest",self.now+350))
        await self.db.commit()
        await schema.init_db()

        async def submit(uid, source):
            async with aiosqlite.connect(self.path) as db:
                await db.execute("BEGIN IMMEDIATE")
                result = await pirate.roll(db,self.interaction(uid),source,self.now+4000,case_id=1)
                await db.commit()
                return result

        self.assertEqual(sum(await asyncio.gather(submit(1,"work"),submit(2,"case"),submit(1,"daily"))),3)
        self.guild.id = 56
        with patch.object(pirate.secrets,"randbelow",return_value=0):
            self.assertTrue(await pirate.roll(self.db,self.i,"daily",self.now))
        await self.db.rollback()
        self.assertEqual(await self.q("SELECT * FROM pirate_tokens WHERE guild=56"),[])

    async def test_wipe_and_manual_activation(self):
        await self.preset()
        await pirate.roll(self.db,self.i,"daily",self.now)
        await self.db.commit()
        modal = season_admin.ResetSeasonModal()
        modal.confirm_word._value = "RESET"
        await modal.on_submit(self.i)
        self.assertEqual(await self.q("SELECT season,uid FROM pirate_tokens ORDER BY id"),[(0,1)])
        self.assertFalse(await pirate.active(self.db,55,1))
        self.assertFalse(await pirate.activate(self.db,55,2,1,self.now))
        self.assertFalse(await pirate.activate(self.db,77,1,1,self.now))
        await self.db.commit()
        cog = special_items.SpecialItems(None)
        with patch.object(cog,"_load_user_items",return_value=[]):
            await cog.items_cmd.callback(cog,self.i)
        choice = self.i.edit_original_response.await_args.kwargs["view"]
        await choice.later.callback(self.i)
        self.assertEqual(await pirate.pending(self.db,55,1),[(1,)])
        again = await panel.inventory(self.i,self.path)
        await again["view"].use.callback(self.i)
        active = await pirate.active(self.db,55,1)
        self.assertFalse(await pirate.activate(self.db,55,1,1,self.now+5))
        self.assertTrue(await pirate.active(self.db,55,1,active.until-1))
        self.assertFalse(await pirate.active(self.db,55,1,active.until))

    async def test_missing_shop_art(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(shop,"SHOP_ASSETS",Path(tmp)):
            for gold in (False, True):
                if gold:
                    await self.preset(activate=True)
                i = self.interaction()
                await shop.Shop.shop.callback(shop.Shop(None),i)
                opts = i.response.send_message.await_args.kwargs
                self.assertNotIn("file", opts)
                self.assertEqual(opts["ephemeral"], gold)
                view = opts["view"]
                view.build_ui()
                self.assertNotIn("attachment://", str(view.to_components()))
                self.assertEqual(self.item(view).free, gold)
            (Path(tmp)/"shop.webp").write_bytes(b"test")
            self.assertEqual((await self.menu(self.interaction())).banner, "shop.webp")

    async def test_golden_shop(self):
        old = await self.menu(self.i)
        self.assertEqual(old.banner,"shop.webp")
        await self.preset(activate=True)
        await self.item(old).callback(self.i)
        self.assertEqual(await self.q("SELECT COUNT(*) FROM inventory"),[(0,)])
        gold = await self.menu(self.i)
        self.assertEqual(gold.banner,"gold.webp")
        self.assertEqual((await self.menu(self.interaction(2))).banner,"shop.webp")
        button = self.item(gold)
        self.assertEqual(button.label,"Забрать")
        await asyncio.gather(button.callback(self.interaction()),button.callback(self.interaction()))
        self.assertEqual(await self.q("SELECT pirate_token FROM inventory"),[(1,)])
        self.assertEqual(await self.q("SELECT stock FROM shop_items WHERE id=407"),[(2,)])
        self.assertEqual(await exchange.bag(self.db,1),[])
        self.assertEqual(await self.q("SELECT balance FROM users WHERE user_id=1"),[(10000,)])
        await inventory.Inventory.inventory.callback(inventory.Inventory(None),self.i)
        self.assertIn("Личное",self.i.response.send_message.await_args.kwargs["embed"].fields[0].value)
        paid = self.item(await self.menu(self.i))
        self.assertFalse(paid.free)
        await paid.callback(self.i)
        self.assertEqual(len(await exchange.bag(self.db,1)),1)
        self.assertEqual(await self.q("SELECT balance FROM users WHERE user_id=1"),[(7500,)])

    async def test_spec_and_expired_offer(self):
        await self.preset(activate=True)
        menu = await self.menu(self.i)
        menu.page = next(j for j,it in enumerate(menu.items) if it[0]=="spec:luck") // menu.per_page
        menu.build_ui()
        button = next(v for v in menu.walk_children() if isinstance(v,shop.SpecBuyButton) and v.key=="luck")
        with patch("ui.spec_menu.preview_file",new=AsyncMock()):
            await button.callback(self.i)
        confirm = self.i.edit_original_response.await_args.kwargs["view"]
        await confirm.confirm.callback(self.i)
        await confirm.confirm.callback(self.i)
        self.assertEqual(await self.q("SELECT kind,gift FROM careers"),[("luck",1)])
        self.assertFalse(await specs.active(self.db,1))
        await specs.choose(self.db,self.i.user,"luck",self.now,0)
        self.assertEqual(await specs.active(self.db,1),"luck")
        await self.db.execute("UPDATE pirate_tokens SET activated=activated-604801")
        await self.db.commit()
        menu.page = 0
        menu.build_ui()
        await self.item(menu).callback(self.i)
        self.assertEqual(await self.q("SELECT balance FROM users WHERE user_id=1"),[(10000,)])
        self.assertEqual(await self.q("SELECT sku FROM pirate_claims"),[("spec:luck",)])

    async def test_work_and_daily(self):
        cog = economy.Economy(None)
        await cog.cog_load()
        await self.preset()
        with patch("random.randint",return_value=3000),patch.object(economy,"announce",new=AsyncMock()) as notify:
            await cog.work.callback(cog,self.i)
            await cog.work.callback(cog,self.i)
            notify.assert_awaited_once()
            self.assertEqual(await self.q("SELECT source FROM pirate_tokens"),[("work",)])
            await self.db.execute("DELETE FROM pirate_tokens")
            await self.preset()
            await cog.daily.callback(cog,self.i)
            self.assertEqual(await self.q("SELECT source FROM pirate_tokens"),[("daily",)])
            await self.db.execute("DELETE FROM pirate_tokens")
            await self.preset()
            self.i.user.guild_permissions.administrator = True
            await cog.daily.callback(cog,self.i)
            self.assertEqual(await self.q("SELECT source FROM pirate_tokens"),[])
            self.assertEqual(notify.await_count,2)

    async def test_case_order_and_loot(self):
        for count,cls in ((1,cases.CaseOpenButton),(3,cases.CaseTripleOpenButton)):
            await self.db.execute("DELETE FROM pirate_tokens")
            await self.preset()
            order = []

            async def reel(i, case, items, hits, jp, lines):
                self.assertEqual(hits.count(art.TOKEN),count)
                self.assertEqual(len(hits),count)
                order.append("stop")

            async def reveal(i):
                order.append("reveal")

            with patch.object(cases,"show_opening",new=reel),patch.object(cases,"announce",new=reveal):
                await cls(17,"Тест",300,"*",owner_id=1).callback(self.i)
            self.assertEqual(order,["stop","reveal"])
        self.assertEqual(await self.q("SELECT cases_opened,balance FROM users WHERE user_id=1"),[(4,9000)])
        self.assertEqual(art.tile(art.TOKEN).size,(154,144))

    async def test_discord_size_limits(self):
        for limit,name in [(10485760,"drop.gif"),(8000000,"mini.gif")]:
            self.guild.filesize_limit=limit
            await panel.announce(self.i,private=True)
            data = self.i.followup.send.await_args.kwargs
            self.assertTrue(data["ephemeral"])
            self.assertEqual(Path(data["file"].fp.name).name,name)

    async def test_integrated_token_no_second_animation(self):
        await self.preset()
        with patch.object(art, "reel", return_value=(b"GIF89a", b"still")), \
             patch.object(cases, "announce", new=AsyncMock()) as extra, \
             patch.object(cases.asyncio, "sleep", new=AsyncMock()):
            await cases.CaseOpenButton(17, "Тест", 300, "*", owner_id=1).callback(self.i)
        extra.assert_not_awaited()
        edits = self.i.followup.send.return_value.edit.await_args_list
        self.assertEqual(len(edits), 2)
        self.assertEqual(edits[0].kwargs["attachments"][0].filename, "opening.gif")
        self.assertNotIn("attachments", edits[1].kwargs)
        self.assertIn("/items", edits[1].kwargs["embed"].fields[-1].value)

    async def test_daily_items_and_old_buttons(self):
        await self.preset(activate=True)
        self.assertTrue(shop.daily_item(407, "Тест", None))
        self.assertFalse(shop.daily_item(407, "Роль: Тест", None))
        self.assertFalse(shop.daily_item(407, "Услуга: Смена ника", None))
        self.assertFalse(shop.daily_item(407, "Тест", 123))
        await self.db.execute("UPDATE shop_items SET stock=NULL WHERE id=407")
        await self.db.commit()
        for day in range(7):
            with patch("core.pirate.time.time", return_value=self.now+day*86400+1):
                if day:
                    await paid.callback(self.i)
                free = self.item(await self.menu(self.i))
                self.assertTrue(free.free)
                await free.callback(self.i)
                paid = self.item(await self.menu(self.i))
                self.assertFalse(paid.free)
        self.assertEqual(await self.q("SELECT count(*) FROM inventory"), [(7,)])
        self.assertEqual(await self.q("SELECT balance FROM users WHERE user_id=1"), [(10000,)])
        self.assertFalse(await pirate.active(self.db,55,1,self.now+7*86400))

    async def test_token_transfer(self):
        await self.preset()
        await pirate.roll(self.db,self.i,"daily",self.now)
        await self.db.commit()
        token, = await exchange.bag(self.db,1,guild=55)
        self.assertEqual(art.inventory_lot(token),art.TOKEN)
        self.assertFalse(await exchange.bag(self.db,1,guild=56))
        offers = [exchange.Offer((token,)),exchange.Offer(coins=1000)]
        with self.assertRaises(exchange.Changed):
            await exchange.settle(self.db,"poor",(1,2),offers,guild=55)
        await self.db.execute("UPDATE users SET balance=1000 WHERE user_id=2")
        await self.db.commit()
        await exchange.settle(self.db,"sale",(1,2),offers,guild=55)
        self.assertEqual(await pirate.pending(self.db,55,2),[(1,)])
        self.assertEqual(await self.q("SELECT balance FROM users ORDER BY user_id"),[(10980,),(0,)])
        self.assertFalse(await pirate.activate(self.db,55,1,1,self.now))
        self.assertTrue(await pirate.activate(self.db,55,2,1,self.now))
        await self.db.commit()
        self.assertFalse(await exchange.bag(self.db,2,guild=55))
        with self.assertRaises(exchange.Changed):
            await exchange.settle(self.db,"late",(2,1),offers,guild=55)
        self.assertEqual(await self.q("SELECT balance FROM users WHERE user_id=1"),[(10980,)])
