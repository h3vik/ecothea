"""Build only missing slots, using cached Discord objects and the current SQLite transaction."""

from random import Random
from core.season import LONG_RATES, TARGETS
from typing import NamedTuple
from collections import Counter

from core.quest_catalog import CATALOG, EFFORT, LIMITS, LUCK, RATES, WEIGHTS, deadlines
from parasite_system import PARASITE_ROLE_ID

RNG = Random()


class Template(NamedTuple):
    tid: int
    kind: str
    title: str
    description: str
    low: int
    high: int
    rlow: int
    rhigh: int
    role: int | None
    period: str
    channel: int | None
    builtin: int


async def one(db, sql, args=()):
    async with db.execute(sql, args) as cur:
        row = await cur.fetchone()
        return dict(zip((c[0] for c in cur.description), row)) if row else {}


def metric(kind, channel):
    return f"chat:{channel}" if kind == "chat" and channel else kind


async def capabilities(db, uid, member, now):
    u = await one(db, "SELECT * FROM users WHERE user_id=?", (uid,))
    settings = await one(db, "SELECT * FROM settings WHERE id=1")
    roles = getattr(member, "roles", ())
    guild = getattr(member, "guild", None)
    beggar = any("Нищий" in getattr(r, "name", "") for r in roles)
    wallet = max(0, u["balance"] or 0)
    cash = wallet + max(0, u["bank_balance"] or 0)
    timestamp = now.timestamp()
    channels = set()
    voice = False
    if guild:
        for c in getattr(guild, "text_channels", ()):
            access = c.permissions_for(member)
            if access.send_messages and access.view_channel:
                channels.add(c.id)
        voice = any(
            c != getattr(guild, "afk_channel", None)
            and c.permissions_for(member).connect
            and c.permissions_for(member).view_channel
            for c in getattr(guild, "voice_channels", ())
        )
    inv = await db.execute_fetchall(
        """SELECT s.id,s.name,s.is_key,count(*)
        FROM inventory i JOIN shop_items s ON s.id=i.item_id WHERE i.user_id=? GROUP BY s.id""",
        (uid,),
    )
    keys = {i: n for i, _, key, n in inv if key}
    boxes = {name: n for _, name, _, n in inv if name and name.startswith("Кейс: ")}
    consumable = sum(n for _, name, key, n in inv if not key and name not in boxes)
    cases = await db.execute_fetchall("""SELECT id,price,req_key_id FROM cases c
        WHERE EXISTS(SELECT 1 FROM case_items WHERE case_id=c.id AND weight>0)""")
    keyed, paid = [], []
    for cid, price, key in cases:
        if key:
            count = min(keys.get(key, 0), boxes.get(f"Кейс: {cid}", 0))
            if count:
                keyed.append(count)
        elif price is not None and 0 <= price <= cash:
            paid.append(price)
    shop = await db.execute_fetchall(
        """SELECT price,role_id FROM shop_items WHERE price>0 AND price<=?
        AND (stock IS NULL OR stock>0) AND (expires_at IS NULL OR expires_at>?) ORDER BY price""",
        (cash, timestamp),
    )
    shop = [p for p, r in shop if not r or (guild and guild.get_role(r) and guild.get_role(r) not in roles)]
    slots = {}
    for mode in ("bj", "ttt", "coinflip", "roulette", "bj_pvp", "ttt_pvp"):
        col = "ttt_wins_today" if mode == "ttt" else mode + "_plays_today"
        used = u[col] if u["last_" + mode + "_date"] == now.date().isoformat() else 0
        limit = settings[mode + "_daily_limit"] or 0
        if mode.endswith("_pvp") and (getattr(guild, "member_count", 0) or 0) < 2:
            continue
        if not beggar and cash >= (settings[mode + "_min_bet"] or 1) and limit > 0:
            slots[mode] = (limit, used or 0)
    return dict(
        user=u,
        settings=settings,
        channels=channels,
        voice=voice,
        guild=guild,
        cash=cash,
        beggar=beggar,
        parasite=any(r.id == PARASITE_ROLE_ID for r in roles),
        slots=slots,
        keyed=keyed,
        paid=paid,
        shop=shop,
        consumable=consumable,
    )


def capacity(ctx, period, now, state):
    counts = state["counts"]
    u, s = ctx["user"], ctx["settings"]
    end = deadlines(now)[period]
    seconds = end.timestamp() - now.timestamp()
    days = (end.date() - now.date()).days
    cash = ctx["cash"]
    current = now.timestamp()

    def attempts(last, cooldown):
        wait = max(0, (last or 0) + cooldown - current)
        return max(0, int((seconds - wait - 1) // cooldown) + 1)

    work = attempts(u["last_work"], 60 if ctx["beggar"] else 3600)
    dailies = max(
        0,
        days
        - int((u["last_daily"] or 0) >= now.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()),
    )
    donations = attempts(u["last_donate"], 86400)
    intervals = int(seconds // max(s["voice_reward_interval"] or 600, 1)) if ctx["voice"] else 0
    can_chat = bool(ctx["channels"]) or ctx["guild"] is None
    chat = attempts(u["last_chat_reward"], max(1, s["chat_cooldown"] or 1)) if can_chat else 0
    slots = {m: max(0, lim * days - used) for m, (lim, used) in ctx["slots"].items()}
    pvp = sum(n for mode, n in slots.items() if mode.endswith("_pvp"))
    paid, keyed = ctx["paid"], ctx["keyed"]
    usable_cash = cash
    possible_cases = max(keyed, default=0)
    distinct_cases = int(bool(keyed))
    if paid:
        possible_cases += cash // min(paid) if min(paid) > 0 else 50
        remaining = cash
        for price in sorted(paid):
            if price > remaining:
                break
            distinct_cases += 1
            remaining -= price
    shop = ctx["shop"]
    affordable = 0
    for price in shop:
        if price > usable_cash:
            break
        usable_cash -= price
        affordable += 1
    caps = {
        "work": work,
        "work_success": work,
        "work_income": work * (125 if ctx["beggar"] else max(1, s["work_reward"] or 150)),
        "work_boost": int(work > 0 and (u["donate_boost_until"] or 0) > current and not ctx["beggar"]),
        "daily": dailies,
        "donate": min(cash, donations * s["donate_max_amount"])
        if donations and cash >= s["donate_min_amount"]
        else 0,
        "donate_days": min(donations, cash // max(1, s["donate_min_amount"])),
        "bank": cash,
        "bank_days": days if cash >= 100 else 0,
        "pay_unique": min(10, cash // 100, max(0, (getattr(ctx["guild"], "member_count", 0) or 0) - 1)),
        "shop_spend": sum(shop[:affordable]),
        "shop_unique_buy": affordable,
        "item_use": ctx["consumable"],
        "key_use": max(keyed, default=0),
        "case_unique": distinct_cases,
        "case": possible_cases,
        "casino": sum(slots.values()),
        "game_modes": sum(n > 0 for n in slots.values()),
        "pvp_finish": pvp,
        "pvp_unique": min(pvp, max(0, (getattr(ctx["guild"], "member_count", 0) or 0) - 1)),
        "voice_minutes": intervals * (s["voice_reward_interval"] or 600) // 60,
        "voice_income": intervals * (s["voice_reward_amount"] or 0),
        "voice_days": min(days, intervals),
        "chat_channels": len(ctx["channels"]),
        "chat_paid": chat,
        "chat_income": chat * (s["chat_min_reward"] or 0),
        "social_mix": 2 if intervals and can_chat else 0,
        "parasite_income": 100000 if ctx["parasite"] else 0,
        "quest_complete": min(120, days * 4),
        "chat": max(1, int(seconds // 10)) if can_chat else 0,
        "earn": max(0, (s["daily_reward"] or 0) * dailies + chat * (s["chat_min_reward"] or 0) + work * 150),
    }
    caps["voice_group"] = caps["voice_minutes"] if (getattr(ctx["guild"], "member_count", 0) or 0) >= 4 else 0
    for k in ("activity_days", "chat_days", "work_days", "work_streak", "daily_streak"):
        caps[k] = min(days, work if k.startswith("work") else dailies if k == "daily_streak" else days)
    # A user joining near reset can still receive credit for earlier events.
    for k in list(caps):
        caps[k] += counts.get(k, 0)
    for k in (
        "activity_days",
        "chat_days",
        "work_days",
        "work_streak",
        "daily_streak",
        "bank_days",
        "donate_days",
        "voice_days",
    ):
        caps[k] = min(caps[k], days + max(0, counts.get(k, 0) - 1))
    caps["social_mix"] = min(2, caps["social_mix"])
    possible = {"work": work, "daily": dailies, "chat": chat, "voice": intervals, "parasite": ctx["parasite"]}
    earned = set(state.get("unique", {}).get("earn_unique_sources", ()))
    caps["earn_unique_sources"] = len(earned | {k for k, v in possible.items() if v})
    if not can_chat:
        caps["chat_days"] = counts.get("chat_days", 0)
    caps["chat_channels"] = max(len(ctx["channels"]), counts.get("chat_channels", 0))
    played = set(state.get("unique", {}).get("game_modes", ()))
    caps["game_modes"] = len(played | {m for m, n in slots.items() if n})
    return caps


async def options(db, uid, member, now):
    ctx = await capabilities(db, uid, member, now)
    raw = await db.execute_fetchall("""SELECT id,quest_type,title,description,min_target,max_target,
        reward_min,reward_max,reward_role_id,period,channel_id,built_in FROM quest_templates
        WHERE enabled=1 AND min_target>=1 AND max_target>=min_target AND reward_min>=0
        AND reward_max>=reward_min ORDER BY built_in""")
    templates = {p: [] for p in LIMITS}
    for row in raw:
        t = Template(*row)
        kind, role, period, channel = t.kind, t.role, t.period, t.channel
        if period not in templates or kind not in CATALOG or kind in LUCK:
            continue
        if channel and channel not in ctx["channels"]:
            continue
        if role:
            obj = ctx["guild"].get_role(role) if ctx["guild"] else None
            if not obj or obj in getattr(member, "roles", ()) or not obj.is_assignable():
                continue
        templates[period].append(t)
    return ctx, templates


def choose(pool, p, now, state, used, number, fixed=None):
    ctx, templates = pool
    counts = state["counts"]
    caps = capacity(ctx, p, now, state)
    groups = Counter(CATALOG[k][0] for k in used if k in CATALOG)
    candidates = {}
    days = max(0, (deadlines(now)[p] - now).total_seconds() / 86400)
    fraction = min(1, days / (6 if p == "weekly" else 25))
    for row in templates[p]:
        k, low, channel, builtin = row.kind, row.low, row.channel, row.builtin
        if k in used or k in state.get("excluded", []):
            continue
        existing = counts.get(metric(k, channel), 0)
        cap = caps.get(k, 0)
        if k == "chat" and channel:
            cap = cap - counts.get(k, 0) + existing
        if p != "daily" and k in TARGETS:
            # Late joins get proportionally smaller goals and payouts.
            normal = TARGETS[k][p == "monthly"]
            cap = min(cap, max(1, round(normal * fraction)) + existing) if fraction < 1 else cap
            if (
                fraction >= 1
                and cap < low
                and k in {"item_use", "key_use", "case", "shop_spend", "pvp_unique", "donate", "donate_days"}
            ):
                continue
            if cap < low and (builtin or k in ("work", "earn", "casino")):
                low = min(low, cap)
        if builtin and k in (
            "work",
            "work_success",
            "work_income",
            "earn",
            "chat",
            "chat_income",
            "chat_paid",
            "daily",
            "voice_minutes",
            "voice_income",
            "activity_days",
        ):
            low = min(low, cap)
        if k == "social_mix" and cap < 2:
            continue
        if low < 1 or low > cap:
            continue
        if k not in candidates or candidates[k][0][0].builtin == builtin:
            candidates.setdefault(k, []).append((row._replace(low=low), cap, existing))
    selected = []
    while candidates and len(selected) < number:

        def weight(k):
            group = CATALOG[k][0]
            bias = 1
            if ctx["cash"] < 1000 and k in ("daily", "chat", "work", "earn"):
                bias *= 3
            if k in ("daily", "work", "chat", "earn") and p == "daily":
                bias *= 2
            return bias / (1 + groups[group]) ** 2

        allowed = [k for k in candidates if CATALOG[k][0] != "Игры" or not groups["Игры"]]
        if not allowed:
            break
        # Prefer variety before allowing two similar tasks in the same set.
        families = (
            {"work", "work_success", "work_income", "work_boost"},
            {"chat", "chat_income", "chat_paid"},
            {"voice_income", "voice_minutes", "voice_group"},
            {"case", "case_unique", "key_use"},
            {"casino", "game_modes", "pvp_finish", "pvp_unique"},
        )
        present = used | {entry[0] for entry in selected}
        diverse = [k for k in allowed if not any(k in f and f & present for f in families)]
        allowed = diverse or allowed
        k = RNG.choices(allowed, [weight(k) for k in allowed])[0]
        template, cap, existing = RNG.choice(candidates.pop(k))
        tid, _, title, desc, low, high, rlow, rhigh, role, _, channel, builtin = template
        tier = fixed if fixed is not None else RNG.choices(range(5), WEIGHTS)[0]
        desired = RNG.randint(low, high)
        if builtin or p != "daily":
            desired = max(low, round(desired * EFFORT[tier] / 100))
        target = min(cap, desired)
        if k == "daily" and p == "daily":
            target = 1
        if k == "social_mix":
            target = 2
        if k == "donate" and builtin and not existing:
            target = max(target, ctx["settings"]["donate_min_amount"])
        rates = RATES if p == "daily" else LONG_RATES
        coins = 0 if role else RNG.randint(rlow, rhigh) * rates[tier] // 100
        if p != "daily" and k in TARGETS:
            typical = TARGETS[k][p == "monthly"]
            coins = round(coins * min(1, target / max(1, round(typical * 0.85))))
        elif builtin and target < desired:
            coins = max(coins // 2, coins * target // desired)
        selected.append((k, title, desc, target, coins, role, channel, tid, tier))
        groups[CATALOG[k][0]] += 1
    return selected
