"""Quest ledger. Callers own the transaction, including commit/rollback.

Only current calendar counters and capped sets are kept. No player polling, event
log replay, Discord API calls or background tasks occur in this module.
"""

import json
from core.season import COIN, bonus, ORDER, VIP
import random
from datetime import datetime, timedelta

from core import quest_guild, specs
from core.quest_catalog import CONTRACTS, LIMITS, LUCK, PRICES, periods
from core.quest_plan import choose, metric, options


class QuestError(Exception):
    pass


def rollover(state, now):
    keys = periods(now)
    for p, stamp in keys.items():
        if state.get(p, {}).get("stamp") != stamp:
            state[p] = {"stamp": stamp, "counts": {}, "unique": {}}
    # Older saves stored the item-backed order in the ordinary contract slot.
    if (state.get("contract") or {}).get("order") and not state.get("order"):
        state["order"] = state.pop("contract")
    for slot in ("contract", "order"):
        contract = state.get(slot)
        if contract and not contract.get("complete") and now.timestamp() >= contract["end"]:
            state["expired_" + slot] = [contract["name"], contract.get("deposit", 0)]
            del state[slot]
    if state.get("last_full") not in (keys["daily"], periods(now - timedelta(days=1))["daily"]):
        state["streak"] = 0


def record(state, now, increments, unique, channel):
    day = state["daily"]["stamp"]
    yesterday = periods(now - timedelta(days=1))["daily"]
    if "work" in increments:
        if increments.get("work_success") and state.get("failed"):
            increments["work_return"] = 1
        state["failed"] = not increments.get("work_success")
    if increments.get("chat") and channel:
        increments[metric("chat", channel)] = increments["chat"]
    if increments and not (set(increments) <= {"earn", "parasite_income"}):
        unique["activity_days"] = day
    for p in LIMITS:
        bucket = state[p]
        counts = bucket["counts"]
        if "voice_seconds" in increments:
            increments["voice_minutes"] = (
                counts.get("voice_seconds", 0) % 60 + increments["voice_seconds"]
            ) // 60
            increments["voice_group"] = (
                counts.get("group_seconds", 0) % 60 + increments.get("group_seconds", 0)
            ) // 60
        for k, delta in increments.items():
            if delta > 0:
                counts[k] = counts.get(k, 0) + int(delta)
        for k, value in unique.items():
            if value is None:
                continue
            seen = bucket["unique"].setdefault(k, [])
            if value not in seen and len(seen) < 64:
                seen.append(value)
                counts[k] = counts.get(k, 0) + 1
        for base in ("work", "daily"):
            if not increments.get(base):
                continue
            streak = base + "_streak"
            run = bucket.setdefault(streak, {})
            if run.get("date") != day:
                run["n"] = run.get("n", 0) + 1 if run.get("date") == yesterday else 1
                run["date"] = day
                counts[streak] = max(counts.get(streak, 0), run["n"])
    for slot in ("contract", "order"):
        contract = state.get(slot)
        if contract and not contract.get("complete"):
            for k, target in contract["goals"].items():
                contract["progress"][k] = min(target, contract["progress"].get(k, 0) + increments.get(k, 0))
            if contract["progress"] == contract["goals"]:
                contract["complete"] = True


def complete_sets(state, rows, now):
    for p, size in LIMITS.items():
        bucket = state[p]
        if bucket.get("bonus") or sum(r["period"] == p and r["is_completed"] > 0 for r in rows) < size:
            continue
        bucket["bonus"] = True
        if p == "daily":
            state["chests"] = state.get("chests", 0) + 1
            prev = periods(now - timedelta(days=1))["daily"]
            state["streak"] = state.get("streak", 0) + 1 if state.get("last_full") == prev else 1
            state["last_full"] = bucket["stamp"]
            if state["streak"] % 7 == 0:
                state["keys"] = state.get("keys", 0) + 1
        elif p == "weekly":
            state["rare"] = state.get("rare", 0) + 1
        else:
            medals = state.setdefault("medals", [])
            if bucket["stamp"] not in medals:
                medals.append(bucket["stamp"])


async def save(db, uid, state):
    await db.execute(
        """INSERT INTO quest_state VALUES(?,?)
        ON CONFLICT(user_id) DO UPDATE SET payload=excluded.payload""",
        (uid, json.dumps(state, ensure_ascii=False, separators=(",", ":"))),
    )


async def load(db, uid, now):
    if not db.in_transaction:
        await db.execute("BEGIN IMMEDIATE")
    payload, revision, season = (
        await db.execute_fetchall(
            """SELECT
        (SELECT payload FROM quest_state WHERE user_id=?),
        (SELECT COALESCE(SUM(revision),0) FROM quest_resets WHERE user_id IN (0,?)),
        COALESCE((SELECT revision FROM quest_resets WHERE user_id=-1),0)""",
            (uid, uid),
        )
    )[0]
    state = json.loads(payload) if payload else {}
    if state.get("season", 0) != season:
        # Keep permanently earned trophies through a season reset.
        state = {"medals": state.get("medals", []), "season": season}
    first = not payload
    reset = revision != state.get("revision", 0)
    state["revision"] = revision
    if first:
        await db.execute("INSERT OR IGNORE INTO users(user_id) VALUES (?)", (uid,))
    rollover(state, now)
    if reset:
        await db.execute("DELETE FROM user_quests WHERE user_id=? AND is_completed=0", (uid,))
        for p in LIMITS:
            state[p].pop("checked", None)
    async with db.execute(
        """SELECT id,template_id,(SELECT built_in FROM quest_templates WHERE id=q.template_id) AS builtin,period,quest_type,progress,target,is_completed,reward,
            reward_role_id,channel_id,last_reset,COALESCE(q.rarity,0) AS tier,is_golden,
            COALESCE(q_title,(SELECT title FROM quest_templates WHERE id=q.template_id),quest_type) AS name,
            COALESCE(q_description,(SELECT description FROM quest_templates WHERE id=q.template_id),'Цель — {target}') AS text
            FROM user_quests q WHERE user_id=? ORDER BY id""",
        (uid,),
    ) as cur:
        columns = [c[0] for c in cur.description]
        records = [dict(zip(columns, r)) for r in await cur.fetchall()]
    rows, obsolete = [], []
    for r in records:
        p = r["period"]
        if p not in LIMITS:
            continue
        stamp = state[p]["stamp"]
        if r["last_reset"] != stamp:
            if p == "weekly" and r["last_reset"] == now.strftime("%Y-W%W"):
                await db.execute("UPDATE user_quests SET last_reset=? WHERE id=?", (stamp, r["id"]))
                r["last_reset"] = stamp
            else:
                obsolete.append((r["id"],))
                continue
        rows.append(r)
        if first:
            key = metric(r["quest_type"], r["channel_id"])
            counts = state[p]["counts"]
            counts[key] = max(counts.get(key, 0), r["progress"] or 0)
    if obsolete:
        await db.executemany("DELETE FROM user_quests WHERE id=?", obsolete)
    return state, rows, first


async def assign(db, uid, state, rows, p, picks):
    for k, title, desc, target, coins, role, channel, tid, tier in picks:
        stamp = state[p]["stamp"]
        result = await db.execute(
            """INSERT INTO user_quests
            (user_id,quest_type,target,reward,reward_role_id,period,last_reset,channel_id,
             template_id,rarity,is_golden,q_title,q_description) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (uid, k, target, coins, role, p, stamp, channel, tid, tier, int(tier == 4), title, desc),
        )
        rows.append(
            dict(
                id=result.lastrowid,
                template_id=tid,
                period=p,
                quest_type=k,
                progress=0,
                target=target,
                is_completed=0,
                reward=coins,
                reward_role_id=role,
                channel_id=channel,
                last_reset=stamp,
                tier=tier,
                is_golden=tier == 4,
                name=title,
                text=desc,
            )
        )


async def sync(db, uid, member=None, now=None, *, increments=None, unique=None, channel=None, review=False):
    if not db.in_transaction:
        await db.execute("BEGIN IMMEDIATE")
    now = now or datetime.now()
    state, rows, first = await load(db, uid, now)
    inc = dict(increments or {})
    if first or review:
        # A timestamp proves one /daily, never a second claim or historical income.
        last = (await db.execute_fetchall("SELECT last_daily FROM users WHERE user_id=?", (uid,)))[0][0]
        if last and 0 < last <= now.timestamp() + 1:
            date = datetime.fromtimestamp(last)
            for p, stamp in periods(date).items():
                bucket = state[p]
                if bucket["stamp"] != stamp or (inc.get("daily") and date.date() == now.date()):
                    continue
                counts = bucket["counts"]
                counts["daily"] = max(1, counts.get("daily", 0))
                if first:
                    bucket["daily_streak"] = {"date": date.date().isoformat(), "n": 1}
                    counts["daily_streak"] = 1
    if inc or unique:
        record(state, now, inc, dict(unique or {}), channel)
    pool = None
    for p, size in LIMITS.items():
        bucket = state[p]
        current = [r for r in rows if r["period"] == p]
        if len(current) >= size or (bucket.get("checked") and not review):
            continue
        if pool is None:
            pool = await options(db, uid, member, now)
        picks = choose(pool, p, now, bucket, {r["quest_type"] for r in current}, size - len(current))
        await assign(db, uid, state, rows, p, picks)
        bucket["checked"] = True
    changes = []
    finished = set()
    for r in rows:
        if r["is_completed"]:
            continue
        key = metric(r["quest_type"], r["channel_id"])
        value = state[r["period"]]["counts"].get(key, 0)
        if value > r["progress"]:
            r["progress"] = min(value, r["target"])
            r["is_completed"] = int(value >= r["target"])
            changes.append((r["progress"], r["is_completed"], r["id"]))
            if r["is_completed"]:
                finished.add(r["quest_type"])
    if changes:
        await db.executemany(
            "UPDATE user_quests SET progress=?,is_completed=? WHERE id=? AND is_completed=0", changes
        )
    if inc or finished:
        completed_ids={c[2] for c in changes if c[1]}
        await specs.progress(db,uid,now.timestamp(),{**inc,"quests":sum(q["period"]=="daily" and q["id"] in completed_ids for q in rows)})
    complete_sets(state, rows, now)
    if (inc.get("work") or finished or review) and any(
        "Нищий" in getattr(role, "name", "") for role in getattr(member, "roles", ())
    ):
        from core.economy3 import premium

        await premium(
            db,
            uid,
            now,
            bool(inc.get("work")),
            sum(q["period"] == "daily" and q["is_completed"] > 0 for q in rows),
        )
    daily = state["daily"]
    if not daily.get("luck"):
        for k in sorted(LUCK):
            if daily["counts"].get(k, 0) >= (2 if k == "coin_sides" else 1):
                daily["luck"] = k
                daily["luck_paid"] = bonus("luck", 700 if await specs.active(db,uid,member)=="luck" else 350, now)
                await db.execute(
                    "UPDATE users SET eco_source='quest',balance=balance+? WHERE user_id=?",
                    (daily["luck_paid"], uid),
                )
                break
    guild = getattr(member, "guild", None)
    for kind in quest_guild.GOALS:
        if inc.get(kind):
            await quest_guild.contribute(db, guild, uid, kind, now)
    await save(db, uid, state)
    return state, rows, finished


async def ensure_quest_rows(db, user_id, now=None, member=None):
    await sync(db, user_id, member, now, review=True)


async def count_profile(db, uid, shifts=0, contracts=0):
    await db.execute("""INSERT INTO profile_counts VALUES(
        ?,coalesce((SELECT revision FROM quest_resets WHERE user_id=-1),0),?,?)
        ON CONFLICT(uid,season) DO UPDATE SET shifts=shifts+excluded.shifts,
        contracts=contracts+excluded.contracts""", (uid,shifts,contracts))


async def advance(
    db,
    user_id,
    kind,
    amount=1,
    *,
    member=None,
    channel=None,
    earn=0,
    now=None,
    source=None,
    extra=None,
    unique=None,
):
    if kind == "work" and amount > 0:
        await count_profile(db, user_id, shifts=amount)
    inc = dict(extra or {})
    seen = dict(unique or {})
    if amount > 0:
        inc[kind] = amount
    if earn > 0:
        inc["earn"] = earn
    if inc.get("earn") and source:
        seen["earn_unique_sources"] = source
    if not db.in_transaction:
        await db.execute("BEGIN IMMEDIATE")
    now = now or datetime.now()
    day = now.date().isoformat()
    if kind == "work":
        seen["work_days"] = day
        if earn > 0:
            inc.update(work_success=1, work_income=earn)
    elif kind == "bank" and amount >= 100:
        seen["bank_days"] = day
    elif kind == "donate":
        seen["donate_days"] = day
    elif kind == "chat":
        seen.update(chat_days=day, chat_channels=channel, social_mix="text")
    elif kind == "voice_minutes":
        seen.update(voice_days=day, social_mix="voice")
    if not inc and not seen:
        return False
    _, _, finished = await sync(db, user_id, member, now, increments=inc, unique=seen, channel=channel)
    if not finished:
        return False
    return bool(
        (await db.execute_fetchall("SELECT notify_quests FROM users WHERE user_id=?", (user_id,)))[0][0]
    )


async def record_message(db, uid, channel, member=None, amount=1):
    return await advance(db, uid, "chat", amount, member=member, channel=channel)


async def pvp_result(db, p1, p2, winner):
    for member, other in ((p1, p2), (p2, p1)):
        await advance(
            db,
            member.id,
            "pvp_finish",
            member=member,
            unique={"pvp_unique": other.id},
            extra={"pvp_draw": int(winner is None), "pvp_win": int(winner == member.id)},
        )


async def replace(db, member, qid, quote, now):
    uid = member.id
    state, rows, _ = await sync(db, uid, member, now, review=True)
    daily = state["daily"]
    used = daily.get("swaps", 0)
    r = next((r for r in rows if r["id"] == qid and r["period"] == "daily"), None)
    if not r or r["is_completed"]:
        raise QuestError("Заменить можно только незавершённое задание текущего дня.")
    prices=(0,*PRICES) if await specs.active(db,uid,member)=="luck" else PRICES
    if used >= len(prices) or quote != prices[used]:
        raise QuestError("Цена или лимит изменились. Обновите меню.")
    tier = 4 if r["is_golden"] else r["tier"]
    pool = await options(db, uid, member, now)
    current = {row["quest_type"] for row in rows if row["period"] == "daily" and row != r}
    daily.setdefault("excluded", []).append(r["quest_type"])
    picks = choose(pool, "daily", now, daily, current, 1, tier)
    if not picks:
        raise QuestError("Подходящих замен нет. Монеты и попытка сохранены.")
    coupon = False
    if quote:
        coupon = bool(
            (
                await db.execute(
                    "UPDATE users SET swap_tokens=swap_tokens-1 WHERE user_id=? AND swap_tokens>0", (uid,)
                )
            ).rowcount
        )
    if quote and not coupon:
        debit = await db.execute(
            "UPDATE users SET eco_source='swap',balance=balance-? WHERE user_id=? AND balance>=?",
            (quote, uid, quote),
        )
        if not debit.rowcount:
            raise QuestError("В кошельке недостаточно монет.")
    await db.execute("DELETE FROM user_quests WHERE id=?", (qid,))
    daily["swaps"] = used + 1
    await assign(db, uid, state, rows, "daily", picks)
    await save(db, uid, state)
    await sync(db, uid, member, now)
    reason = (
        "Использован купон." if coupon else f"Списано {quote:,} {COIN}." if quote else "Замена бесплатна."
    )
    return f"Новое задание «{picks[0][1]}». {reason}"


async def claim(db, member, qid, now, delivered=None):
    uid = member.id
    state, rows, _ = await sync(db, uid, member, now, review=True)
    r = next((r for r in rows if r["id"] == qid), None)
    if not r or r["is_completed"] != 1:
        raise QuestError("Задание ещё не готово, уже получено или срок истёк.")
    if (r["reward_role_id"] or None) != delivered:
        raise QuestError("Проверьте награду в обновлённом меню.")
    changed = await db.execute(
        "UPDATE user_quests SET is_completed=2 WHERE id=? AND user_id=? AND is_completed=1", (qid, uid)
    )
    if not changed.rowcount:
        raise QuestError("Награда уже выдана.")
    value = r["reward"]
    if value:
        roles = [role.id for role in member.roles]
        marks = ",".join("?" for _ in roles) or "NULL"
        boosted = await db.execute_fetchall(
            f"""SELECT 1 FROM users WHERE user_id=? AND
            (donate_boost_until>? OR EXISTS(SELECT 1 FROM role_multipliers WHERE multiplier>100
             AND role_id IN ({marks})))""",
            (uid, now.timestamp(), *roles),
        )
        if boosted or VIP in roles:
            value = value * 5 // 4
        await db.execute(
            "UPDATE users SET eco_source='quest',balance=balance+? WHERE user_id=?", (value, uid)
        )
    await advance(db, uid, "quest_complete", member=member, now=now)
    return f"Получено {value:,} {COIN}." if value else "Роль выдана."


async def action(db, member, op, now):
    uid = member.id
    state, _, _ = await sync(db, uid, member, now, review=True)
    slot = "order" if op in ("order", "order_pay") else "contract"
    contract = state.get(slot)
    coins = 0
    if op in CONTRACTS or op == "order":
        if contract and slot == "order":
            raise QuestError("Большой заказ уже есть. Завершите его и заберите оплату или дождитесь истечения срока. Предмет сохранён.")
        if contract:
            raise QuestError(
                "Сначала завершите текущий контракт и заберите оплату или дождитесь окончания срока."
            )
        name, hours, base, goals = ORDER if op == "order" else CONTRACTS[op]
        deposit = 0 if op == "order" else base // 5
        if deposit:
            result = await db.execute(
                "UPDATE users SET eco_source='contract',balance=balance-? WHERE user_id=? AND balance>=?",
                (deposit, uid, deposit),
            )
            if not result.rowcount:
                raise QuestError(f"Для залога нужно {deposit:,} {COIN} в кошельке.")
        payout = base if op == "order" else bonus("deal", base, now)
        state.pop("expired_" + slot, None)
        state[slot] = dict(
            name=name,
            goals=goals,
            progress={},
            coins=payout,
            deposit=deposit,
            end=int(now.timestamp()) + hours * 3600,
            order=op == "order",
        )
        text = f"Подписан контракт «{name}». Награда **{payout:,}** {COIN}. Условия в `/quests`."
        if deposit:
            text += f" Залог **{deposit:,}** {COIN} вернётся при выполнении."
    elif op in ("contract_pay", "order_pay"):
        if not contract or not contract.get("complete"):
            raise QuestError("Нет готового контракта.")
        deposit = contract.get("deposit", 0)
        coins = contract["coins"] + deposit
        await count_profile(db, uid, contracts=1)
        del state[slot]
        text = f"Получено **{coins:,}** {COIN}."
        if deposit:
            text += f" В сумму входит возврат залога **{deposit:,}** {COIN}."
    elif op == "open":
        if state.get("chests"):
            state["chests"] -= 1
            coins = random.randint(300, 500)
            if state.get("keys"):
                state["keys"] -= 1
                coins += 1400
                text = f"Золотой ключ усилил кейс. Получено {coins:,} {COIN}."
            else:
                text = f"Кейс дня принёс {coins:,} {COIN}."
        elif state.get("rare"):
            state["rare"] -= 1
            coins = random.randint(1200, 1800)
            text = f"Редкий кейс принёс {coins:,} {COIN}."
        else:
            raise QuestError("Кейсы уже открыты.")
    elif op == "notify":
        await db.execute("UPDATE users SET notify_quests=1-COALESCE(notify_quests,0) WHERE user_id=?", (uid,))
        text = "Настройки уведомлений обновлены."
    elif op == "collect":
        coins_paid = await quest_guild.collect(db, member.guild, uid, now)
        text = f"Начислено за общие цели {coins_paid:,} {COIN}."
    else:
        raise QuestError("Обновите меню.")
    if coins:
        await db.execute(
            "UPDATE users SET eco_source=?,balance=balance+? WHERE user_id=?",
            ("contract" if op in ("contract_pay", "order_pay") else "quest", coins, uid),
        )
    await save(db, uid, state)
    return text
