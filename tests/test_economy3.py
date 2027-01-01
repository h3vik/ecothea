"""Offline Economy 3 season tests with isolated SQLite files."""

import asyncio
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch, AsyncMock
import aiosqlite
from core.season import event as actual_event
from core import economy3 as eco, db as schema, quest_guild as team, quest_service as qs
from cogs import cases, economy, profile, roulette
from parasite_system import get_parasite_level_config, ParasiteManager
from special_items_common import resolve_item_asset


class EconomyTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.enterContext(patch("core.season.event", return_value="none"))
        self.enterContext(patch.object(cases, "event", return_value="none"))
        self.enterContext(patch.object(economy, "event", return_value="none"))
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "test.db"
        for mod in (schema, economy, profile, roulette, cases):
            self.enterContext(patch.object(mod, "DB_PATH", self.path))
        await schema.init_db()
        self.db = await aiosqlite.connect(self.path)
        self.addAsyncCleanup(self.db.close)
        self.q = self.db.execute_fetchall
        self.now = datetime(2026, 12, 1, 14)
        self.guild = NS(
            id=55,
            roles=[],
            text_channels=[],
            voice_channels=[],
            get_member=lambda mid: None,
            get_role=lambda rid: None,
        )
        self.m = NS(
            mention="<@1>",
            id=1,
            roles=[],
            display_name="T",
            display_avatar=NS(url="https://example.org/a.png"),
            guild=self.guild,
            guild_permissions=NS(administrator=False),
        )
        self.manager = ParasiteManager()
        self.enterContext(patch.object(economy, "parasite_manager", self.manager))
        self.cog = economy.Economy(None)
        await self.cog.cog_load()
        await self.db.execute("INSERT INTO users(user_id,balance) VALUES(1,1000)")
        await self.db.commit()

    def interaction(self):
        return NS(
            channel=None,
            user=self.m,
            guild=self.guild,
            response=AsyncMock(),
            followup=AsyncMock(),
            edit_original_response=AsyncMock(),
        )

    async def test_fund_actual_and_next(self):
        await self.db.execute(
            "UPDATE server_fund SET current_amount=99900,goal_amount=100000,bonus_mult=150,duration_hours=5"
        )
        with patch.object(
            economy.random, "choice", return_value=dict(mult=175, hours=9, goal=120000, label="×1.75")
        ):
            await cases.maid_split(self.db, 8, 2500, "*")
        await self.db.commit()
        fund = await self.cog.get_server_fund()
        self.assertEqual((fund["current"], fund["goal"], fund["active_label"]), (525, 120000, "×1.5"))
        self.assertEqual(await self.cog.get_multiplier(self.m, 0, 100), 150)

    async def test_admin_chat_case(self):
        from cogs import case_admin

        self.enterContext(patch.object(case_admin, "DB_PATH", self.path))
        interaction = self.interaction()
        interaction.client = NS(get_cog=lambda name: self.cog)
        await self.db.execute("INSERT INTO shop_items(id,name,is_key,price) VALUES(13,'key',1,7500)")
        await self.db.execute("INSERT INTO cases(id,price,name,req_key_id) VALUES(6,0,'box',13)")
        await self.db.execute(
            "INSERT INTO case_items(case_id,item_type,weight,amount_min,amount_max) VALUES(6,'money',100,1,1)"
        )
        await self.db.execute("UPDATE settings SET chat_case_id=6,chat_case_chance=.75")
        await self.db.commit()
        view = case_admin.CaseAdminView(None)
        await view.active_case.callback(interaction)
        modal = interaction.response.send_modal.await_args.args[0]
        self.assertEqual((modal.chance.default, modal.case_id.default), ("0.75", "6"))
        for raw, expected in [("101", 0.75), ("0,25", 0.25), ("0", 0)]:
            modal.chance._value = raw
            modal.case_id._value = "6"
            await modal.on_submit(interaction)
            self.assertEqual(await self.q("SELECT chat_case_chance FROM settings"), [(expected,)])

    async def test_daily_calendar_and_art(self):
        from core import season
        from ui.season_cards import event_card

        # Call real date selection, bypassing the neutral test-day patch.
        days = [actual_event(self.now + timedelta(days=n)) for n in range(60)]
        self.assertEqual(len(set(days)), 12)
        self.assertTrue(all(a != b for a, b in zip(days, days[1:])))
        self.assertTrue(all(len(set(season.cycle(i))) == 12 for i in range(100)))
        for key in season.EVENTS:
            self.assertTrue((await asyncio.to_thread(event_card, key, "30.12")).startswith(b"\x89PNG"))
        with patch.object(economy, "event", return_value="gold"):
            i = self.interaction()
            await self.cog.daily_event.callback(self.cog, i)
            self.assertIn(
                "Золотая лихорадка", i.edit_original_response.await_args.kwargs["embed"].description
            )
        with patch.object(economy, "event", return_value="daily"):
            await self.cog.daily.callback(self.cog, self.interaction())
            await self.db.execute("UPDATE users SET last_daily=0")
            await self.db.commit()
            await self.cog.daily.callback(self.cog, self.interaction())
            self.assertEqual(await self.q("SELECT balance FROM users"), [(2800,)])

    async def test_rare_and_diamond(self):
        from collections import Counter

        self.assertEqual(
            Counter(economy.shift_kind(i, 7) for i in range(1, 10001)),
            {"fail": 500, "diamond": 50, "story": 1000, "rare": 1000, "gold": 700, "normal": 6750},
        )
        total_work = 0
        for roll, amt in [(1, 0), (510, 3000), (1800, 1000), (3000, 1500)]:
            await self.db.execute("UPDATE users SET last_work=0,balance=0")
            await self.db.commit()
            with patch("random.randint", return_value=roll), patch("random.uniform", return_value=100):
                await self.cog.work.callback(self.cog, self.interaction())
            total_work += amt
            self.assertEqual(
                await self.q("SELECT coalesce(sum(income),0) FROM eco_flows WHERE source='work'"),
                [(total_work,)],
            )
            interaction = self.interaction()
            await self.cog.work.callback(self.cog, interaction)
            self.assertIn(":R>", interaction.response.send_message.await_args.args[0])

    async def test_story_double_click(self):
        import json

        for button, roll, delta in [(0, 0.2, 1250), (1, 0.9, 250), (2, 0.1, 500), (None, 0.1, 500)]:
            await self.db.execute("UPDATE users SET balance=0,last_work=0")
            await self.db.commit()
            original = self.interaction()
            with patch("random.randint", return_value=850), patch("random.uniform", return_value=100):
                await self.cog.work.callback(self.cog, original)
            view = original.response.send_message.await_args.kwargs["view"]
            self.assertEqual(len(view.children), 3)
            with patch("random.random", return_value=roll):
                if button is None:
                    await view.on_timeout()
                else:
                    await asyncio.gather(
                        *(view.children[button].callback(self.interaction()) for i in range(2))
                    )
            self.assertEqual(await self.q("SELECT balance FROM users"), [(delta,)])
            self.assertEqual(await self.q("SELECT * FROM work_choices"), [])
        state = json.loads((await self.q("SELECT payload FROM quest_state"))[0][0])
        self.assertEqual(state["daily"]["counts"]["work"], 4)
        self.assertEqual(state["daily"]["counts"]["work_income"], 2500)

    async def test_story_restart(self):
        await self.db.execute("INSERT INTO work_choices VALUES(1,1,440,100,10,55)")
        await self.db.commit()
        await self.cog.cog_load()
        await self.cog.cog_load()
        self.assertEqual(await self.q("SELECT balance FROM users"), [(1440,)])
        self.assertEqual(
            await self.q("SELECT progress FROM quest_goals WHERE guild=55 AND kind='work'"), [(1,)]
        )

    async def test_maid_and_role(self):
        from cogs.inventory import activate
        from core.season import MAID, COIN

        await self.db.execute("INSERT INTO cases(id,price) VALUES(8,2500)")
        await self.db.execute("UPDATE settings SET jackpot_chance=0")
        await self.db.execute("UPDATE users SET balance=10000")
        await self.db.execute(
            "INSERT INTO case_items(case_id,item_type,role_id,weight) VALUES(8,'role',333,100)"
        )
        await self.db.commit()
        self.m.add_roles = AsyncMock()
        with patch("asyncio.sleep", new=AsyncMock()):
            for btn in (cases.CaseOpenButton, cases.CaseTripleOpenButton):
                await btn(8, "Горничная", 2500, COIN, owner_id=1).callback(self.interaction())
        self.m.add_roles.assert_not_awaited()
        self.assertEqual(
            await self.q("SELECT user_id,balance FROM users ORDER BY 1"), [(1, 350), (MAID, 2500)]
        )
        self.assertEqual(await self.q("SELECT current_amount FROM server_fund"), [(2500,)])
        self.assertEqual(await self.q("SELECT COUNT(*) FROM inventory"), [(4,)])
        names = await self.q("SELECT name FROM shop_items WHERE role_id=333 AND price=0")
        self.assertEqual(len(names), 1)
        with self.assertRaises(qs.QuestError):
            await activate(self.db, self.m, self.guild, names[0][0])
        await self.db.rollback()
        self.guild.get_role = lambda rid: NS(mention="<@&333>")
        await activate(self.db, self.m, self.guild, names[0][0])
        self.m.add_roles.assert_awaited_once()
        self.assertEqual(await self.q("SELECT COUNT(*) FROM inventory"), [(3,)])

    async def test_case_matching_and_vip(self):
        from cogs import special_items
        from core.season import VIP

        await self.db.execute(
            "INSERT INTO shop_items(id,name,role_id,price) VALUES (9,'VIP',?,700000)", (VIP,)
        )
        await cases._roll_single_case(
            self.db, None, self.m, 4, "*", (0, 0, None), [("role", 0, 0, VIP, None, 100)], []
        )
        await self.db.commit()
        self.assertEqual(await self.q("SELECT item_id FROM inventory"), [(9,)])
        self.guild.get_member = lambda uid: self.m
        bot = NS(guilds=[self.guild], get_guild=lambda i: self.guild)
        with (
            patch.object(special_items, "DB_PATH", self.path),
            patch.object(special_items, "parasite_manager", self.manager),
        ):
            items = special_items.SpecialItems(bot)
            await items.cog_load()
            self.assertEqual(await items._load_user_items(1), [])
            self.m.roles = [NS(id=VIP, name="VIP")]
            data = await items._load_user_items(1)
            self.assertEqual(data[0]["item_id"], "vip_client")
            self.assertTrue(resolve_item_asset("vip_client", 1))
            self.assertEqual(await self.cog.get_multiplier(self.m, 0, 175), 120)
            self.assertEqual(await self.q("SELECT item_id FROM inventory"), [(9,)])

    async def test_active_case_chat(self):
        import discord

        self.m.created_at = discord.utils.utcnow() - timedelta(days=50)
        self.m.bot = False
        msg = NS(guild=self.guild, content="Доброе утро!", author=self.m, channel=NS(id=55, send=AsyncMock()))
        await self.db.execute("INSERT INTO shop_items(id,name,is_key,price) VALUES(13,'Ключ',1,7500)")
        await self.db.execute("INSERT INTO cases(id,price,name,req_key_id) VALUES(6,0,'Актикейс',13)")
        await self.db.execute(
            "INSERT INTO case_items(case_id,item_type,weight,amount_min,amount_max) VALUES(6,'money',100,1,1)"
        )
        await self.db.execute("UPDATE settings SET chat_case_id=6,chat_case_chance=1")
        await self.db.commit()
        with (
            patch.object(self.manager, "record_chat_message", AsyncMock()),
            patch.object(self.manager, "collect_payouts", AsyncMock(return_value=[])),
            patch.object(economy, "event", return_value="active"),
            patch("random.random", return_value=0.015),
        ):
            await self.cog.on_message(msg)
            await self.cog.on_message(msg)
        msg.channel.send.assert_awaited_once()
        self.assertEqual(msg.channel.send.await_args.kwargs["delete_after"], 20)
        self.assertIn(self.m.mention, msg.channel.send.await_args.kwargs["content"])
        self.assertEqual(
            await self.q("SELECT name FROM inventory i JOIN shop_items s ON s.id=i.item_id"), [("Кейс: 6",)]
        )

    async def test_inventory_charges_and_orders(self):
        from cogs.inventory import activate
        from core.season import GOODS

        await self.db.execute("INSERT INTO inventory(user_id,item_id) SELECT 1,id FROM season_goods")
        await self.db.commit()

        async def use(code):
            return await activate(self.db, self.m, self.guild, GOODS[code][0])

        with self.assertRaises(qs.QuestError):
            await use("energy")
        await self.db.rollback()
        for n in range(5, 0, -1):
            self.assertEqual(
                await self.q(
                    "SELECT charges FROM inventory i JOIN season_goods g ON i.item_id=g.id WHERE code='energy'"
                ),
                [(n,)],
            )
            await self.db.execute("UPDATE users SET last_work=strftime('%s','now')")
            await self.db.commit()
            await use("energy")
            self.assertEqual(await self.q("SELECT last_work FROM users"), [(0,)])
        await use("coupon")
        await use("freeze")
        self.assertEqual(await self.q("SELECT skips,swap_tokens FROM users"), [(1, 1)])
        await qs.action(self.db, self.m, "start", datetime.now())
        await self.db.commit()
        await use("order")
        await self.db.execute("INSERT INTO inventory(user_id,item_id) SELECT 1,id FROM season_goods WHERE code='order'")
        await self.db.commit()
        with self.assertRaises(qs.QuestError):
            await use("order")
        await self.db.rollback()
        self.assertEqual(await self.q("SELECT COUNT(*) FROM inventory"), [(1,)])
        state, _, _ = await qs.sync(self.db, 1, self.m, datetime.now() + timedelta(hours=40))
        self.assertNotIn("contract", state)
        self.assertIn("order", state)
        await qs.sync(self.db, 1, self.m, datetime.now() + timedelta(hours=121))
        await self.db.commit()
        await use("order")
        self.assertEqual(await self.q("SELECT COUNT(*) FROM inventory"), [(0,)])
        self.assertEqual(await self.q("SELECT balance FROM users"), [(400,)])

    async def test_daily_atomic(self):
        async def take():
            await self.cog.daily.callback(self.cog, self.interaction())

        await asyncio.gather(take(), take())
        self.assertEqual(await self.q("SELECT balance,series,daily_total FROM users"), [(1750, 1, 1)])
        await self.db.execute("UPDATE users SET last_daily=0")
        await self.db.commit()
        await take()
        self.assertEqual(await self.q("SELECT balance,series FROM users"), [(2500, 1)])
        self.assertEqual(await self.q("SELECT income FROM eco_flows WHERE source='daily'"), [(1500,)])

    async def test_calendar(self):
        for d in range(14):
            n, _, skips, b = await eco.streak(self.db, 1, self.now + timedelta(days=d))
            self.assertEqual(b, eco.DAILY[d % 7])
        self.assertEqual((n, skips), (14, 1))
        self.assertEqual(await eco.streak(self.db, 1, self.now + timedelta(days=15)), (15, 15, 0, 0))
        self.assertEqual(await eco.streak(self.db, 1, self.now + timedelta(days=17)), (1, 16, 0, 0))

    async def test_beggar(self):
        self.m.roles = [NS(id=7, name="Нищий")]
        await self.db.execute("UPDATE users SET bank_balance=-1000000")
        await qs.sync(self.db, 1, self.m)
        await self.db.execute("UPDATE user_quests SET target=99999 WHERE period='daily'")
        await self.db.execute("INSERT INTO eco_day(uid,day,shifts) VALUES(1,date('now','localtime'),14)")
        await self.db.commit()
        with patch("random.uniform", return_value=95):
            await asyncio.gather(*(self.cog.work.callback(self.cog, self.interaction()) for i in range(2)))
        self.assertEqual(
            await self.q("SELECT balance,bank_balance,premiums,has_paid_debt FROM users"),
            [(1044, -993919, 6000, 0)],
        )
        await self.db.execute("UPDATE user_quests SET is_completed=1 WHERE period='daily'")
        for _ in range(2):
            await qs.sync(self.db, 1, self.m, review=True)
        self.assertEqual(await self.q("SELECT premiums FROM users"), [(12000,)])
        await self.db.execute("UPDATE users SET premiums=894000,bank_balance=-8044")
        await eco.premium(self.db, 1, self.now, False, 2)
        await eco.premium(self.db, 1, self.now + timedelta(days=1), False, 2)
        self.assertEqual(
            await self.q("SELECT premiums,bank_balance,has_paid_debt,balance FROM users"),
            [(900000, -2044, 0, 1044)],
        )
        await eco.reset(self.db)
        self.assertEqual(await self.q("SELECT premiums,series,has_paid_debt FROM users"), [(0, 0, 0)])

    async def test_paid_chat(self):
        for n, rate in [(119, 100), (120, 70), (240, 40), (360, 20)]:
            await self.db.execute(
                "INSERT OR REPLACE INTO eco_day(uid,day,chat) VALUES(1,?,?)", (self.now.date().isoformat(), n)
            )
            self.assertEqual(await eco.paid_chat(self.db, 1, self.now), rate)
        self.assertEqual(await eco.paid_chat(self.db, 1, self.now + timedelta(days=1)), 100)

    async def test_parasite(self):
        for i, n in enumerate([0, 15000, 45000, 90000, 150000, 250000, 400000], 1):
            self.assertEqual(get_parasite_level_config(n)["level"], i)
            self.assertTrue(Path(resolve_item_asset("8", i)).exists())
        self.assertEqual(get_parasite_level_config(123364, floor=5)["level"], 5)
        self.assertEqual(get_parasite_level_config(400000, "five_chat")["voice_targets"], 0)

        async def pay(delta, amount=100, voice=False):
            return await eco.parasite(self.db, 1, 2, amount, voice, self.now + timedelta(seconds=delta))

        self.assertEqual(await pay(0, 10000), 10000)
        self.assertEqual(await pay(14), 0)
        self.assertEqual(await pay(15), 50)
        self.assertEqual(await pay(15, 19900, True), 9950)
        self.assertEqual(await pay(16, 100, True), 20)
        self.assertEqual(await pay(86400), 100)

    async def test_voice_payout(self):
        self.guild.get_member = lambda uid: None
        with patch.object(self.manager, "collect_payouts", new=AsyncMock(return_value=[(2, 75)])):
            await self.cog._pay_voice(self.m, NS(guild=self.guild), 250, 600, False)
        self.assertEqual(
            await self.q("SELECT balance,parasite_earned FROM users WHERE user_id=2"), [(75, 75)]
        )
        self.assertEqual(await self.q("SELECT voice_stolen FROM parasite_victims"), [(75,)])

    async def test_jackpot(self):
        await self.db.execute("UPDATE jackpot SET amount=250500")
        for k, remaining in [(1, 225450), (5, 0)]:
            await cases._roll_single_case(self.db, None, self.m, k, "*", (100, 1000, None), [], [])
            self.assertEqual(await self.q("SELECT amount FROM jackpot"), [(remaining,)])
        self.assertEqual(await self.q("SELECT income FROM eco_flows WHERE source='jackpot'"), [(250500,)])
        await self.db.execute("UPDATE jackpot SET amount=900000")
        await cases._roll_single_case(self.db, None, self.m, 5, "*", (100, 1000, None), [], [])
        self.assertEqual(await self.q("SELECT amount FROM jackpot"), [(600000,)])

    async def test_pity(self):
        async def roll(k):
            with patch("random.randint", side_effect=lambda a, b: b):
                _, _, kind = await cases._roll_single_case(
                    self.db, None, self.m, k, "*", (0, 1000, None), [("money", 1, 5, None, None, 10)], []
                )
                return kind

        for _ in range(3):
            self.assertEqual(await roll(2), None)
        self.assertEqual(await roll(1), None)
        self.assertEqual(await roll(2), "money")
        self.assertEqual(await roll(2), None)

    async def test_team_limit_and_growth(self):
        for _ in range(18):
            await team.contribute(self.db, self.guild, 1, "work", self.now)
        self.assertEqual(
            await self.q("SELECT target,progress FROM quest_goals WHERE kind='work'"), [(250, 15)]
        )
        for weeks in (1, 2):
            await team.ensure_goals(self.db, self.guild, self.now + timedelta(weeks=weeks))
        self.assertEqual(
            await self.q("SELECT target FROM quest_goals WHERE kind='work' ORDER BY week DESC LIMIT 1"),
            [(213,)],
        )

    async def test_ledger(self):
        await self.db.execute("UPDATE users SET balance=balance-100,bank_balance=bank_balance+100")
        self.assertEqual(await self.q("SELECT source,income FROM eco_flows"), [("bank", 100)])
        await self.db.execute("UPDATE users SET eco_source='games',balance=balance-50")
        await self.db.execute("UPDATE users SET eco_source='games',balance=balance+100")
        self.assertEqual(await self.q("SELECT income,spent FROM eco_flows WHERE source='games'"), [(100, 50)])
        await self.db.commit()
        i = self.interaction()
        await self.cog.economy_stats.callback(self.cog, i, 7)
        self.assertIn("+50", i.edit_original_response.await_args.kwargs["embed"].title)
        await self.db.execute("UPDATE settings SET work_reward=701")
        await self.db.commit()
        await schema.init_db()
        self.assertEqual(await self.q("SELECT work_reward FROM settings"), [(701,)])

    async def test_real_chat(self):
        import discord

        self.m.created_at = discord.utils.utcnow() - timedelta(days=30)
        self.m.bot = False
        msg = NS(guild=self.guild, content="hello", author=self.m, channel=NS(id=55))
        with (
            patch.object(self.manager, "record_chat_message", AsyncMock()),
            patch.object(self.manager, "collect_payouts", AsyncMock(return_value=[(2, 80)])),
            patch("random.randint", return_value=60),
        ):
            await self.cog.on_message(msg)
            await self.cog.on_message(msg)
        self.assertEqual(
            await self.q("SELECT user_id,balance FROM users ORDER BY user_id"), [(1, 1060), (2, 80)]
        )
        self.assertEqual(await self.q("SELECT sum(chat),sum(parasite) FROM eco_day"), [(1, 80)])
        self.assertEqual(await self.q("SELECT sum(hits) FROM parasite_victims"), [(1,)])

    async def test_items(self):
        from cogs import special_items
        from parasite_system import PARASITE_ROLE_ID

        self.m.roles = [NS(id=PARASITE_ROLE_ID, name="Паразит")]
        self.guild.get_member = lambda uid: self.m if uid == 1 else None
        self.guild.members = [self.m]
        self.m.bot = False
        bot = NS(guilds=[self.guild], get_guild=lambda i: self.guild)
        await self.db.execute("UPDATE users SET parasite_earned=123364,par_floor=5")
        await self.db.commit()
        with (
            patch.object(special_items, "DB_PATH", self.path),
            patch.object(special_items, "parasite_manager", self.manager),
        ):
            items = special_items.SpecialItems(bot)
            await items.cog_load()
            data = await items._load_user_items(1)
            self.assertEqual((data[0]["level"], data[0]["next_level_earned"]), (5, 250000))
            await self.manager.set_l5_mode(self.db, 1, "five_chat")
            await self.db.commit()
            data = await items._load_user_items(1)
            self.assertEqual(data[0]["l5_mode"], "five_chat")

    async def test_profile_navigation(self):
        await self.db.execute("UPDATE users SET balance=600, bank_balance=400")
        await self.db.commit()
        self.m.display_name="Длинное имя игрока"*3
        i=self.interaction()
        cog=profile.Profile(None)
        await cog.balance.callback(cog,i)
        v=i.edit_original_response.await_args.kwargs["view"]
        self.assertEqual(v.data["sources"][0][0],0)
        self.assertEqual(v.data["total"],1000)
        self.assertEqual(v.data["bank"],400)
        for act,val in [(1,None),("period","Сегодня"),(2,None),(3,None),("field","Фон"),
                        ("choose","Сапфир"),("save",None),(0,None)]:
            await v.change(i,act,val)
            self.assertEqual(v.to_components()[0]["type"],12)
            self.assertLessEqual(len(v.to_components()),6)
        await cog.balance.callback(cog,i)
        self.assertEqual(i.edit_original_response.await_args.kwargs["view"].style["Фон"],"Сапфир")
        await self.db.execute("UPDATE users SET is_invisible=1")
        await self.db.commit()
        await v.change(i,1)
        self.assertEqual(i.edit_original_response.await_args.kwargs["attachments"],[])
        other=self.interaction()
        other.user=NS(id=2,guild_permissions=NS(administrator=False))
        self.assertFalse(await v.interaction_check(other))
        await cog.balance.callback(cog,other,self.m)
        other.edit_original_response.assert_not_awaited()
        self.assertTrue(other.response.send_message.await_args.kwargs["ephemeral"])

    async def test_profile_contracts_and_permissions(self):
        self.assertTrue(economy.Economy.reset_donate_cd.default_permissions.administrator)
        self.assertTrue(economy.Economy.reset_donate_cd.guild_only)
        await qs.count_profile(self.db,1,contracts=1)
        await self.db.rollback()
        self.assertFalse(await self.q("SELECT * FROM profile_counts"))
        await qs.count_profile(self.db,1,contracts=1)
        await self.db.execute("INSERT OR REPLACE INTO quest_resets VALUES(-1,1)")
        await qs.count_profile(self.db,1,shifts=2)
        self.assertEqual(await self.q("SELECT shifts,contracts FROM profile_counts ORDER BY season"),[(0,1),(2,0)])

    async def test_work_and_profile(self):
        with patch("random.randint", return_value=5015), patch("random.uniform", return_value=100):
            await self.cog.work.callback(self.cog, self.interaction())
        self.assertEqual(await self.q("SELECT balance FROM users"), [(1500,)])
        i = self.interaction()
        cog = profile.Profile(None)
        await cog.balance.callback(cog, i)
        i.edit_original_response.assert_awaited_once()
        opts=i.edit_original_response.await_args.kwargs
        self.assertEqual(opts["view"].data["work"],1)
        self.assertEqual(opts["attachments"][0].filename,"profile.png")

    async def test_roulette_max(self):
        for bet, role in [(2001, False), (3001, True)]:
            if role:
                self.m.roles = [NS(id=roulette.LUDIK_ROLE_ID)]
            i = self.interaction()
            await roulette.Roulette.roulette.callback(None, i, bet, "3")
            self.assertIn("Максимальная ставка", i.followup.send.await_args.args[0])

    async def test_company(self):
        for size, amount in [(2, 250), (4, 300), (6, 350)]:
            channel = NS(guild=self.guild)
            self.m.voice = NS(channel=channel)
            key = (self.guild.id, 1)
            self.cog.voice_since[key] = (1, 1 if size >= 4 else None, 1 if size >= 6 else None)

            async def finish(*args):
                self.m.voice = None

            with (
                patch.object(self.cog, "_pay_voice", new=AsyncMock(side_effect=finish)) as pay,
                patch("asyncio.sleep", new=AsyncMock()),
            ):
                await self.cog.voice_reward_task(self.m, channel)
                pay.assert_awaited_once_with(self.m, channel, amount, 600, size >= 4)

    async def test_debt_achievement_without_discord_role(self):
        self.m.roles = [NS(id=7, name="Нищий")]
        self.m.add_roles = AsyncMock()
        self.guild.create_role = AsyncMock()
        self.guild.me = NS(guild_permissions=NS(manage_roles=True))
        await self.db.execute("UPDATE users SET bank_balance=-80")
        await self.db.commit()
        await self.cog.work.callback(self.cog, self.interaction())
        i = self.interaction()
        cog = profile.Profile(None)
        await cog.balance.callback(cog, i)
        self.assertIn("Из грязи в князи", i.edit_original_response.await_args.kwargs["view"].data["badges"])
        self.guild.create_role.assert_not_awaited()
        self.m.add_roles.assert_not_awaited()

    async def test_donation(self):
        await self.db.execute("UPDATE users SET balance=25000")
        await self.db.commit()
        with patch("random.choice", return_value=economy.SERVER_FUND_TIERS[0]):
            await self.cog.donate.callback(self.cog, self.interaction(), "20000")
        self.assertEqual(
            await self.q("SELECT balance,donated,donate_boost_mult FROM users"), [(5000, 20000, 175)]
        )

    async def test_zero_disables_aid(self):
        self.m.roles = [NS(id=7, name="Нищий")]
        await self.db.execute("UPDATE users SET balance=1000,bank_balance=-1321")
        await eco.premium(self.db, 1, self.now, False, 2)
        self.assertEqual(await self.q("SELECT premiums,bank_balance,aid_done FROM users"), [(321,-1000,1)])
        await self.db.execute("UPDATE users SET balance=0,beggar_golden_boost_until=9999999999")
        await eco.premium(self.db, 1, self.now + timedelta(days=1), False, 2)
        await self.db.commit()
        with patch("random.uniform", return_value=0):
            await self.cog.work.callback(self.cog,self.interaction())
        self.assertEqual(await self.q("SELECT balance+bank_balance,premiums,aid_done FROM users"), [(-875,321,1)])
        await eco.reset(self.db)
        self.assertEqual(await self.q("SELECT aid_done FROM users"), [(0,)])

    async def test_combined_premium(self):
        await self.db.execute("UPDATE users SET bank_balance=-1000000")
        await self.db.execute(
            "INSERT INTO eco_day(uid,day,shifts) VALUES(1,?,14)", (self.now.date().isoformat(),)
        )
        await eco.premium(self.db, 1, self.now, True, 2)
        await eco.premium(self.db, 1, self.now, False, 2)
        self.assertEqual(await self.q("SELECT premiums FROM users"), [(12000,)])
        for _ in range(15):
            await eco.premium(self.db, 1, self.now, True, 2)
        self.assertEqual(await self.q("SELECT premiums FROM users"), [(18000,)])

    async def buy_spec(self,key):
        from core import specs
        await self.db.execute("UPDATE users SET balance=100000")
        await specs.choose(self.db,self.m,key,self.now.timestamp(),specs.CAT[key][1])
        await self.db.commit()

    async def test_spec_risk(self):
        await self.buy_spec("risk")
        i=self.interaction()
        with patch("random.randint",return_value=9900),patch("random.uniform",return_value=100):
            await self.cog.work.callback(self.cog,i)
        v=i.response.send_message.await_args.kwargs["view"]
        self.assertEqual(len(v.children),2)
        with patch("random.random",return_value=.1):
            await asyncio.gather(*(v.children[0].callback(self.interaction()) for _ in range(2)))
        self.assertEqual(await self.q("SELECT balance FROM users"),[(70000,)])

    async def test_spec_curse(self):
        from core import specs as sp
        await self.buy_spec("curse")
        for day in range(30):
            now=self.now.timestamp()+day*86400
            for _ in range(2):
                await sp.progress(self.db,1,now,{k:t for k,t,_ in sp.TASKS})
        await sp.expire(self.db,now+86400)
        await sp.expire(self.db,now+86400)
        self.assertEqual(await self.q("SELECT balance FROM users"),[(324999,)])
        self.assertEqual(await sp.summary(self.db,1,now),("",True))
        await eco.reset(self.db)
        self.assertEqual(await self.q("SELECT * FROM careers"),[])

    async def test_spec_offline(self):
        from core import specs as sp
        await self.buy_spec("curse")
        await sp.expire(self.db,self.now.timestamp()+30*86400)
        self.assertEqual(await self.q("SELECT balance FROM users"),[(-140001,)])
        with self.assertRaises(ValueError):
            await sp.choose(self.db,self.m,'curse',self.now.timestamp()+31*86400,1)

    async def test_spec_clock(self):
        from core import specs as sp
        await self.buy_spec("clock")
        for hour,n in [(4,4),(8,4),(12,1)]:
            now=self.now.replace(hour=hour).timestamp()+86400
            slots=[await sp.reserve(self.db,1,now,False,'clock') for _ in range(5)]
            self.assertEqual(sum(bool(x) for x in slots),n)
        self.assertEqual(await self.q("SELECT used FROM specs"),[(6,)])

    async def test_spec_shop(self):
        from cogs import shop
        from cogs.shop import StoreView,tagged,SpecBuyButton
        from ui.spec_menu import panel,card
        from core import specs
        self.assertEqual(tagged("⚡ Энергетик"),"⚡ Предмет: Энергетик")
        self.assertEqual(tagged("Роль: Тест",8),"Роль: Тест")
        self.assertEqual(tagged("Егич на час"),"Услуга: Егич на час")
        view=StoreView([(1,"Энергетик",4000,None,0,None,None,None)],"coin",user_balance=100000,owner_id=1)
        self.assertEqual(len([v for v in view.walk_children() if isinstance(v,SpecBuyButton)]),4)
        for k in specs.CAT:self.assertTrue(card(k,"АКТИВНА","За сезон: 0",0,100).startswith(b"GIF"))
        await self.db.execute("UPDATE users SET balance=50000")
        await self.db.commit()
        i=self.interaction()
        i.message=AsyncMock()
        await panel(i,self.path,"luck")
        self.assertIsNone(i.edit_original_response.await_args.kwargs["view"])
        with patch.object(shop,"DB_PATH",self.path):
            button=next(v for v in view.walk_children() if isinstance(v,SpecBuyButton) and v.key=="luck")
            await button.callback(i)
            preview=i.edit_original_response.await_args.kwargs
            self.assertTrue(preview["attachments"][0].fp.read(3)==b"GIF")
            self.assertEqual(await self.q("SELECT balance FROM users"),[(50000,)])
            confirm=preview["view"]
            await confirm.children[0].callback(i)
            await confirm.children[0].callback(i)
        await panel(i,self.path,"luck")
        menu=i.edit_original_response.await_args.kwargs["view"]
        self.assertEqual([o.value for o in menu.children[0].options],["luck"])
        self.assertTrue(next(v for v in view.walk_children() if isinstance(v,SpecBuyButton) and v.key=="luck").disabled)
        self.assertEqual(await self.q("SELECT balance FROM users"),[(5000,)])
        self.assertEqual(await specs.active(self.db,1),"luck")
        self.assertEqual(sum(specs.roll('luck',r,7)[0]=='gold' for r in range(1,10001)),1100)
        with self.assertRaises(ValueError):
            await specs.choose(self.db,self.m,"risk",datetime.now().timestamp(),40000)

    async def test_clock_restore(self):
        await self.buy_spec("clock")
        today=datetime.now()
        await self.db.execute("UPDATE specs SET changed=?",((today-timedelta(days=4)).timestamp(),))
        await self.db.execute("UPDATE users SET daily_date=?,series=1,daily_total=1",((today-timedelta(days=2)).date().isoformat(),))
        await self.db.commit()
        await self.cog.daily.callback(self.cog,self.interaction())
        self.assertEqual(await self.q("SELECT series,daily_total FROM users"),[(3,3)])
        self.assertEqual(await self.q("SELECT total FROM careers"),[(750,)])
