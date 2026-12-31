"""Offline regression tests. Run python -m unittest discover -s tests."""

import asyncio
import json
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

import aiosqlite

from core import db as schema, quest_guild as team, quest_service as qs
from core.quest_catalog import CATALOG, LIMITS, LUCK, periods
from core.quest_plan import RNG
from cogs import quests, quest_builder, economy, shop, inventory, roulette, cases


def member(uid=1, gid=2):
    perms = NS(view_channel=True, send_messages=True, connect=True)
    channels = [NS(id=i, permissions_for=lambda m: perms) for i in [3, 4, 5]]
    guild = NS(
        id=gid,
        member_count=100,
        text_channels=channels,
        voice_channels=channels,
        roles=[],
        get_role=lambda rid: None,
    )
    return NS(
        id=uid,
        display_name="Example",
        mention="<@1>",
        roles=[],
        guild=guild,
        guild_permissions=NS(administrator=False),
    )


class QuestTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.enterContext(patch("core.season.event", return_value="none"))
        self.enterContext(patch.object(cases, "event", return_value="none"))
        self.enterContext(patch.object(economy, "event", return_value="none"))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "test.db"
        for mod in (
            schema,
            quests,
            economy,
            quest_builder,
            shop,
            inventory,
            roulette,
            cases,
        ):
            self.enterContext(patch.object(mod, "DB_PATH", self.path))
        await schema.init_db()
        self.db = await aiosqlite.connect(self.path)
        self.addAsyncCleanup(self.db.close)
        self.m = member()
        self.now = datetime(2026, 12, 1, 9)
        self.q = self.db.execute_fetchall
        old = RNG.getstate()
        self.addCleanup(RNG.setstate, old)
        RNG.seed(42)

    async def ledger(self, uid=1):
        return json.loads((await self.q("SELECT payload FROM quest_state WHERE user_id=?", (uid,)))[0][0])

    async def test_pricing_and_late_start(self):
        from core.quest_plan import options, choose
        from core.season import COIN

        self.assertIn("1437035174507581552", COIN)
        self.assertEqual(await self.q("SELECT currency_symbol FROM settings"), [(COIN,)])
        await self.db.execute("INSERT INTO users(user_id,balance) VALUES(1,500000)")
        start = datetime(2027, 2, 1, 6)
        end = datetime(2027, 2, 28, 21)
        pool = await options(self.db, 1, self.m, start)
        for period, lo, hi in [("weekly", 8700, 10200), ("monthly", 33000, 40500)]:
            selected = [
                row
                for i in range(50)
                for row in choose(pool, period, start, dict(counts={}), set(), LIMITS[period], fixed=0)
            ]
            self.assertEqual(len(selected), 50 * LIMITS[period])
            self.assertTrue(all(lo <= r[4] <= hi for r in selected))
            late = choose(pool, period, end, dict(counts={}), set(), LIMITS[period], fixed=0)
            self.assertTrue(late)
            self.assertLess(max(r[4] for r in late), lo)
        row = dict(
            quest_type="chat", target=12, template_id=16, channel_id=42, text="Пообщайтесь в {channel}"
        )
        self.assertEqual(quests.instruction(row), "Напишите **12** сообщений в <#42>")
        row.update(quest_type="work_income", target=315)
        self.assertIn(COIN, quests.instruction(row))

    async def test_coupon_and_team(self):
        board = await quests.load_view(self.m, "team")
        body = str(board.to_components())
        self.assertIn("100%", body)
        self.assertNotIn("К заданиям", body)
        await self.db.execute("UPDATE users SET swap_tokens=1,balance=10000")
        for quote, expected in [(0, 1), (2500, 0)]:
            _, rows, _ = await qs.sync(self.db, 1, self.m, self.now)
            rid = next(r["id"] for r in rows if r["period"] == "daily")
            await qs.replace(self.db, self.m, rid, quote, self.now)
            self.assertEqual(await self.q("SELECT swap_tokens,balance FROM users"), [(expected, 10000)])

    async def test_deal_price_locked(self):
        await self.db.execute("INSERT INTO users(user_id,balance) VALUES(1,1000)")
        with patch("core.season.event", return_value="deal"):
            await qs.action(self.db, self.m, "start", self.now)
        state, _, _ = await qs.sync(self.db, 1, self.m, self.now + timedelta(days=1))
        self.assertEqual((state["contract"]["coins"], state["contract"]["deposit"]), (3450, 600))

    async def test_old_daily_and_migration(self):
        db = self.db
        await db.execute(
            "INSERT INTO users(user_id,last_daily,balance) VALUES(1,?,800)",
            (self.now.timestamp(),),
        )
        await db.execute("""INSERT INTO user_quests(user_id,quest_type,target,reward,period,last_reset)
                         VALUES(1,'daily',1,999,'daily','2026-12-01')""")
        await db.commit()
        before = await self.q("SELECT COUNT(*) FROM quest_templates")
        await schema.init_db()
        self.assertEqual(await self.q("SELECT COUNT(*) FROM quest_templates"), before)
        _, rows, _ = await qs.sync(db, 1, self.m, self.now, review=True)
        self.assertEqual((rows[0]["reward"], rows[0]["is_completed"]), (999, 1))
        await db.commit()

        async def take():
            async with aiosqlite.connect(self.path) as c:
                try:
                    await qs.claim(c, self.m, rows[0]["id"], self.now)
                    await c.commit()
                    return 1
                except qs.QuestError:
                    return 0

        self.assertEqual(sum(await asyncio.gather(take(), take())), 1)
        self.assertEqual(await self.q("SELECT balance FROM users"), [(1799,)])

    async def test_live_daily_and_views(self):
        await self.db.execute(
            "UPDATE quest_templates SET enabled=0 WHERE period='daily' AND quest_type!='daily'"
        )
        await self.db.commit()
        e = economy.Economy(None)
        await e.cog_load()
        i = NS(user=self.m, response=AsyncMock(), followup=AsyncMock())
        await e.daily.callback(e, i)
        self.assertEqual(
            await self.q("SELECT progress,is_completed FROM user_quests WHERE period='daily'"),
            [(1, 1)],
        )
        banners = set()
        for page in quests.PAGES:
            board = await quests.load_view(self.m, page)
            self.assertLess(board.content_length(), 4000)
            self.assertTrue(board.to_components())
            self.assertTrue(board.banner.is_file())
            banners.add(board.banner)
            menu = next(c for c in board.walk_children() if isinstance(c, quests.Menu) and c.op == "page")
            self.assertEqual([o.value for o in menu.options if o.default], [page])
            if page in quests.LIMITS:
                self.assertEqual(
                    str(board.to_components()).count("🎁 Награда"),
                    1 if page == "daily" else quests.LIMITS[page],
                )
        self.assertEqual(len(banners), len(quests.PAGES))
        b = quest_builder.Builder()
        for p in LIMITS:
            b.period = p
            for group in quest_builder.GROUPS:
                b.group = group
                await b.render()
                self.assertLessEqual(len(b.to_components()), 5)

    async def test_catalog_and_rollover(self):
        self.assertEqual(len(CATALOG), 48)
        state, rows, _ = await qs.sync(self.db, 1, self.m, self.now)
        for p, n in LIMITS.items():
            items = [r["quest_type"] for r in rows if r["period"] == p]
            self.assertEqual(len(set(items)), n)
            self.assertFalse(
                set(items)
                & (
                    LUCK
                    | {
                        "case",
                        "key_use",
                        "item_use",
                        "parasite_income",
                        "shop_spend",
                        "casino",
                    }
                )
            )
        self.assertEqual(
            periods(datetime(2026, 12, 31))["weekly"],
            periods(datetime(2027, 1, 1))["weekly"],
        )
        sunday = datetime(2027, 1, 3, 23, 50)
        _, rows, _ = await qs.sync(self.db, 1, self.m, sunday)
        self.assertFalse(
            any(
                r["target"] > 1 and r["quest_type"].endswith(("_days", "_streak"))
                for r in rows
                if r["period"] != "monthly"
            )
        )
        _, new, _ = await qs.sync(self.db, 1, self.m, sunday + timedelta(minutes=15))
        self.assertFalse({r["id"] for r in rows if r["period"] != "monthly"} & {r["id"] for r in new})

    async def test_replacements_exact_price(self):
        await self.db.execute("INSERT INTO users(user_id,balance) VALUES (1,10000)")
        excluded = set()
        for quote in (0, 2500, 5000):
            _, rows, _ = await qs.sync(self.db, 1, self.m, self.now)
            old = [r for r in rows if r["period"] == "daily"]
            r = old[0]
            excluded.add(r["quest_type"])
            await qs.replace(self.db, self.m, r["id"], quote, self.now)
            _, rows, _ = await qs.sync(self.db, 1, self.m, self.now)
            new = [r for r in rows if r["period"] == "daily"]
            self.assertEqual(len(new), 5)
            self.assertEqual(new[-1]["tier"], r["tier"])
            self.assertFalse({r["quest_type"] for r in new} & excluded)
        with self.assertRaises(qs.QuestError):
            await qs.replace(self.db, self.m, new[0]["id"], 5000, self.now)
        self.assertEqual(await self.q("SELECT balance FROM users"), [(2500,)])

    async def test_contract_descriptions(self):
        board = await quests.load_view(self.m, "contracts")
        for _, _, _, goals in quests.CONTRACTS.values():
            for kind, target in goals.items():
                description = quests.describe(kind, target).replace("`", "")
                self.assertIn(f"`{description}`", str(board.to_components()))
        await self.db.execute("UPDATE users SET balance=2000")
        await qs.action(self.db, self.m, "start", self.now)
        active = board.contracts(await self.ledger())
        self.assertIn("`" + quests.describe("work", 3).replace("`", "") + "`", active[1].content)

    async def test_legacy_order_parallel_payment(self):
        now = self.now
        await self.db.execute("INSERT OR REPLACE INTO users(user_id,balance) VALUES(1,2000)")
        await qs.action(self.db, self.m, "order", now)
        state = await self.ledger()
        old = state["contract"] = state.pop("order")
        old["progress"] = {"work": 19, "chat_paid": 79, "earn": 29900}
        view = quests.QuestView(1, "contracts", {"order": old}, [], now, "🪙", False, [])
        self.assertIn("Подписать", str(view.to_components()))
        await qs.save(self.db, 1, state)
        await qs.action(self.db, self.m, "start", now)
        state = await self.ledger()
        self.assertEqual(state["order"], old)
        await qs.advance(self.db, 1, "work", member=self.m, now=now, earn=100)
        await qs.advance(self.db, 1, "chat_paid", member=self.m, now=now)
        state = await self.ledger()
        self.assertTrue(state["order"]["complete"])
        self.assertEqual(state["contract"]["progress"]["work"], 1)
        await qs.action(self.db, self.m, "order_pay", now)
        with self.assertRaises(qs.QuestError):
            await qs.action(self.db, self.m, "order_pay", now)
        self.assertIn("contract", await self.ledger())
        self.assertEqual(await self.q("SELECT balance FROM users"), [(23400,)])

    async def test_contract_start_finish_expire(self):
        now = self.now
        await qs.advance(self.db, 1, "work", member=self.m, now=now, earn=150)
        with self.assertRaises(qs.QuestError):
            await qs.action(self.db, self.m, "start", now)
        await self.db.execute("UPDATE users SET balance=2000")
        await qs.action(self.db, self.m, "start", now)
        self.assertEqual(await self.q("SELECT balance FROM users"), [(1400,)])
        with self.assertRaises(qs.QuestError):
            await qs.action(self.db, self.m, "shift", now)
        await qs.advance(self.db, 1, "work", earn=1200, member=self.m, now=now)
        await qs.advance(self.db, 1, "work", earn=1200, member=self.m, now=now)
        await qs.advance(self.db, 1, "chat_paid", 10, member=self.m, channel=3, now=now)
        self.assertFalse((await self.ledger())["contract"].get("complete"))
        await qs.advance(self.db, 1, "work", member=self.m, now=now, earn=150)
        await qs.action(self.db, self.m, "contract_pay", now + timedelta(hours=40))
        self.assertEqual(await self.q("SELECT balance FROM users"), [(5000,)])
        await qs.action(self.db, self.m, "club", now + timedelta(hours=42))
        state, _, _ = await qs.sync(self.db, 1, self.m, now + timedelta(hours=120))
        self.assertNotIn("contract", state)
        self.assertEqual(await self.q("SELECT balance FROM users"), [(3440,)])
        await qs.sync(self.db, 1, self.m, now + timedelta(hours=121))
        self.assertEqual(await self.q("SELECT balance FROM users"), [(3440,)])

    async def test_team_payout_and_scope(self):
        await self.db.execute("INSERT INTO quest_rules VALUES (2,2,10)")
        for uid in [1, 2, 3]:
            await qs.advance(self.db, uid, "work", member=member(uid), now=self.now)
        board = await team.dashboard(self.db, self.m.guild, 3, self.now)
        self.assertEqual(sum(r[5] for r in board), 0)
        self.assertEqual(sum(r[2] for r in board), 2)
        self.assertGreater(max(r[4] for r in board), self.now.timestamp())
        self.assertEqual(await team.collect(self.db, member(1, 3).guild, 1, self.now), 0)
        later = self.now + timedelta(days=7)
        self.assertEqual(await team.collect(self.db, self.m.guild, 1, later), team.MAX_SHARE)
        self.assertEqual(await team.collect(self.db, self.m.guild, 1, later), 0)

    async def test_streak_and_prizes(self):
        for day in range(7):
            now = self.now + timedelta(days=day)
            await qs.sync(self.db, 1, self.m, now)
            await self.db.execute("UPDATE user_quests SET is_completed=1,progress=target")
            for _ in range(2):
                state, _, _ = await qs.sync(self.db, 1, self.m, now)
        self.assertEqual(
            (state["keys"], state["chests"], state["rare"], len(state["medals"])),
            (1, 7, 2, 1),
        )
        await qs.action(self.db, self.m, "open", now)
        self.assertEqual((await self.ledger())["keys"], 0)
        state, _, _ = await qs.sync(self.db, 1, self.m, now + timedelta(days=2))
        self.assertEqual(state["streak"], 0)

    async def test_distinct_and_bonus(self):
        for channel in [3, 3, 4]:
            await qs.advance(self.db, 1, "chat", member=self.m, channel=channel, now=self.now)
        for event in ["bj_21", "roulette_win"]:
            await qs.advance(self.db, 1, event, member=self.m, now=self.now)
        self.assertEqual(await self.q("SELECT balance FROM users"), [(350,)])
        state = await self.ledger()
        for p in LIMITS:
            counts = state[p]["counts"]
            self.assertEqual((counts["chat_channels"], counts["chat:3"], counts["chat"]), (2, 2, 3))

    async def test_parallel_chat(self):
        async def message():
            async with aiosqlite.connect(self.path) as c:
                await qs.record_message(c, 1, 4, self.m)
                await c.commit()

        await asyncio.gather(*(message() for _ in range(8)))
        self.assertEqual((await self.ledger())["daily"]["counts"]["chat"], 8)
        self.assertEqual(await self.q("SELECT COUNT(*) FROM user_quests"), [(12,)])

    async def test_active_only_and_lazy_reset(self):
        await self.db.executemany("INSERT INTO users(user_id) VALUES (?)", [(uid,) for uid in range(1, 401)])
        await qs.advance(self.db, 1, "daily", member=self.m, now=self.now)
        self.assertEqual(await self.q("SELECT COUNT(*) FROM quest_state"), [(1,)])
        await self.db.execute("INSERT INTO quest_resets VALUES (0,1)")
        await qs.sync(self.db, 1, self.m, self.now)
        self.assertEqual((await self.ledger())["daily"]["counts"]["daily"], 1)
        self.assertEqual(await self.q("SELECT COUNT(*) FROM quest_state"), [(1,)])

    def interaction(self):
        return NS(
            user=self.m,
            guild=self.m.guild,
            response=AsyncMock(),
            followup=AsyncMock(),
            edit_original_response=AsyncMock(),
        )

    async def test_shop_and_inventory(self):
        await self.db.execute("INSERT INTO users(user_id,balance) VALUES(1,5000)")
        item = (33, "Чай", 300, None, 50, "Бонус", 1, None)
        await self.db.execute(
            "INSERT INTO shop_items(id,name,price,role_id,add_balance,message,stock,expires_at) VALUES(?,?,?,?,?,?,?,?)",
            item,
        )
        await self.db.commit()
        button = shop.ItemBuyButton(item, "🪙", 1, None, user_balance=5000, owner_id=1)
        await button.callback(self.interaction())
        await button.callback(self.interaction())
        await inventory.Inventory.use.callback(None, self.interaction(), "Чай")
        self.assertEqual(await self.q("SELECT balance FROM users"), [(4750,)])
        counts = (await self.ledger())["daily"]["counts"]
        self.assertEqual(
            (counts["shop_spend"], counts["shop_unique_buy"], counts["item_use"]),
            (300, 1, 1),
        )

    async def test_three_cases(self):
        await self.db.execute("INSERT INTO cases(id,price,req_key_id) VALUES(1,0,9)")
        await self.db.execute("INSERT INTO shop_items(id,name) VALUES(13,'Кейс: 1'),(9,'key')")
        await self.db.executemany("INSERT INTO inventory(user_id,item_id) VALUES(1,?)", [(13,), (9,)] * 3)
        await self.db.execute("UPDATE settings SET jackpot_chance=0")
        await self.db.execute(
            "INSERT INTO case_items(case_id,item_type,amount_min,amount_max,weight) VALUES(1,'money',10,10,100)"
        )
        await self.db.commit()
        with patch("asyncio.sleep", new=AsyncMock()):
            await cases.CaseTripleOpenButton(1, "test", 0, "🪙", 9, owner_id=1).callback(self.interaction())
        self.assertEqual(await self.q("SELECT balance,cases_opened FROM users"), [(30, 3)])
        counts = (await self.ledger())["daily"]["counts"]
        self.assertEqual((counts["case"], counts["key_use"], counts["case_unique"]), (3, 3, 1))

    async def test_rules(self):
        self.assertEqual(set(quests.LUCK_RULES), LUCK)
        board = await quests.load_view(self.m, "details")
        initial = str(board.to_components())
        self.assertIn("любое одно", initial)
        self.assertIn("1 875", initial)
        for event, label in quests.LUCK_RULES.items():
            self.assertIn(label, initial)
            sections = board.rules({"daily": {"luck": event}})
            content = " ".join(c.content for c in sections if isinstance(c, quests.Text))
            self.assertIn("уже получили", content)
            self.assertIn("✅ " + label, content)
            self.assertLess(len(content), 4000)

    async def test_game_and_luck_once(self):
        await self.db.execute("INSERT INTO users(user_id,balance) VALUES(1,500)")
        await self.db.commit()
        with (
            patch("asyncio.sleep", new=AsyncMock()),
            patch("random.randint", return_value=1),
        ):
            for _ in range(2):
                await roulette.Roulette.roulette.callback(None, self.interaction(), 250, "1")
        self.assertEqual(await self.q("SELECT balance FROM users"), [(18350,)])
        day = (await self.ledger())["daily"]
        self.assertEqual(day["luck"], "roulette_win")
        self.assertEqual(day["counts"]["game_modes"], 1)

    async def test_voice_and_pvp(self):
        for _ in range(4):
            await qs.advance(
                self.db,
                1,
                "voice_minutes",
                0,
                earn=20,
                now=self.now,
                member=self.m,
                source="voice",
                extra={"voice_seconds": 45, "group_seconds": 45},
            )
        self.assertEqual((await self.ledger())["weekly"]["counts"]["voice_minutes"], 3)
        await qs.pvp_result(self.db, self.m, member(2), 2)
        await qs.pvp_result(self.db, self.m, member(2), None)
        for uid in (1, 2):
            daily = (await self.ledger(uid))["daily"]["counts"]
            self.assertEqual((daily["pvp_finish"], daily["pvp_unique"], daily["pvp_draw"]), (2, 1, 1))

    async def test_rollback_and_old_button(self):
        await self.db.execute("INSERT INTO users(user_id,balance) VALUES(1,5000)")
        await self.db.commit()
        await qs.advance(self.db, 1, "work", earn=200, member=self.m, now=self.now)
        await self.db.rollback()
        self.assertEqual(await self.q("SELECT count(*) FROM quest_state"), [(0,)])
        self.assertEqual(await self.q("SELECT count(*) FROM quest_goals"), [(0,)])
        _, rows, _ = await qs.sync(self.db, 1, self.m, self.now)
        old = next(r for r in rows if r["period"] == "daily")
        await self.db.execute("UPDATE user_quests SET is_completed=1 WHERE id=?", (old["id"],))
        await self.db.commit()
        with self.assertRaises(qs.QuestError):
            await qs.claim(self.db, self.m, old["id"], self.now + timedelta(days=1))
        self.assertEqual(await self.q("SELECT balance FROM users"), [(5000,)])

    async def test_specific_channel_and_admin(self):
        await self.db.execute("UPDATE quest_templates SET enabled=0 WHERE period='daily'")
        await self.db.execute("""INSERT INTO quest_templates
            (quest_type,title,description,min_target,max_target,reward_min,reward_max,channel_id,period)
            VALUES('chat','Канал','{channel}',2,2,100,100,3,'daily')""")
        for ch in (3, 4, 4):
            await qs.advance(self.db, 1, "chat", channel=ch, member=self.m, now=self.now)
        self.assertEqual(
            await self.q("SELECT progress FROM user_quests WHERE period='daily'"),
            [(1,)],
        )
        await qs.advance(self.db, 1, "chat", channel=3, member=self.m, now=self.now)
        self.assertEqual(
            await self.q("SELECT is_completed FROM user_quests WHERE period='daily'"),
            [(1,)],
        )
        await self.db.commit()
        for kind in set(CATALOG) - LUCK:
            modal = quest_builder.Template(kind, "daily")
            self.assertLessEqual(len(modal.children), 5)
        await quest_builder.Template("work", "daily").on_submit(self.interaction())
        self.assertEqual(
            await self.q("SELECT COUNT(*) FROM quest_templates WHERE quest_type='work' AND built_in=0"),
            [(1,)],
        )

    async def test_real_board_buttons(self):
        view = await quests.load_view(self.m)
        await self.db.execute("UPDATE user_quests SET is_completed=1,progress=target WHERE period='daily'")
        await self.db.commit()
        view = await quests.load_view(self.m)
        buttons = [c for c in view.walk_children() if isinstance(c, quests.Button) and c.action[0] == "claim"]
        self.assertEqual(len({b.action for b in buttons}), 5)
        self.assertLessEqual(view.total_children_count, 40)
        swap = await quests.load_view(self.m, "swap")
        self.assertTrue(swap.to_components())
        interaction = self.interaction()
        await view.handle(interaction, "page", "weekly")
        update = interaction.edit_original_response.await_args.kwargs
        self.assertEqual(update["attachments"][0].filename, "quests_weekly.webp")
        self.assertEqual(update["view"].page, "weekly")
        self.assertTrue(all(b.view is view for b in buttons))
        interaction = self.interaction()
        await buttons[0].callback(interaction)
        interaction.edit_original_response.assert_awaited_once()
        self.assertEqual(
            await self.q("SELECT COUNT(*) FROM user_quests WHERE is_completed=2"),
            [(1,)],
        )
        await buttons[0].callback(self.interaction())
        self.assertEqual(
            await self.q("SELECT COUNT(*) FROM user_quests WHERE is_completed=2"),
            [(1,)],
        )

    async def test_admin_reset_keeps_pending_and_paid(self):
        _, rows, _ = await qs.sync(self.db, 1, self.m, self.now)
        a, b = rows[:2]
        await self.db.execute("UPDATE user_quests SET is_completed=1 WHERE id=?", (a["id"],))
        await self.db.execute("UPDATE user_quests SET is_completed=2 WHERE id=?", (b["id"],))
        await self.db.execute("INSERT INTO quest_resets VALUES(1,1)")
        await qs.sync(self.db, 1, self.m, self.now)
        self.assertEqual(
            await self.q(
                "SELECT is_completed FROM user_quests WHERE id IN (?,?) ORDER BY id",
                (a["id"], b["id"]),
            ),
            [(1,), (2,)],
        )

    async def test_voice_config_and_payment(self):
        e = economy.Economy(None)
        await e.cog_load()
        self.assertEqual(await e.voice_settings(), (250, 600))
        with patch.object(economy.parasite_manager, "collect_payouts", new=AsyncMock(return_value=[])):
            await e._pay_voice(self.m, NS(guild=self.m.guild), 300, 600, True)
        counts = (await self.ledger())["daily"]["counts"]
        self.assertEqual(
            (counts["voice_minutes"], counts["voice_group"], counts["voice_income"]),
            (10, 10, 300),
        )
        self.assertEqual(await self.q("SELECT balance FROM users WHERE user_id=1"), [(300,)])
