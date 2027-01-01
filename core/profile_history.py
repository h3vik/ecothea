"""One-time, season-scoped lower bounds. Never edit payouts, cooldowns or quest progress."""

import json
from collections import defaultdict


async def recover(db):
    # Caller holds the startup migration's write lock.
    await db.execute("""CREATE TABLE IF NOT EXISTS profile_recovery(
        version INTEGER PRIMARY KEY,season INTEGER NOT NULL)""")
    marker = await db.execute("""INSERT OR IGNORE INTO profile_recovery
        VALUES(1,coalesce((SELECT revision FROM quest_resets WHERE user_id=-1),0))""")
    if marker.rowcount != 1:
        return
    season = (
        await db.execute_fetchall("SELECT season FROM profile_recovery WHERE version=1")
    )[0][0]
    await db.execute("""CREATE TABLE IF NOT EXISTS profile_daily_history(
        uid INTEGER, season INTEGER, extra INTEGER NOT NULL, PRIMARY KEY(uid,season)) WITHOUT ROWID""")
    # These are overlapping sources. Never sum counts across sources or periods.
    counts = defaultdict(lambda: [0, 0, 0])

    def remember(uid, work=0, contracts=0, daily=0):
        old = counts[uid]
        for j, n in enumerate((work, contracts, daily)):
            if isinstance(n, int) and n > old[j]:
                old[j] = n

    async with db.execute("SELECT user_id,payload FROM quest_state") as cursor:
        async for uid, payload in cursor:
            try:
                state = json.loads(payload)
            except (TypeError, ValueError):
                continue
            if not isinstance(state, dict) or state.get("season", 0) != season:
                continue
            for key in ("daily", "weekly", "monthly"):
                bucket = state.get(key) or {}
                values = bucket.get("counts") or {}
                remember(uid, values.get("work"), daily=values.get("daily"))
    for query in (
        "SELECT uid,sum(shifts) FROM eco_day GROUP BY uid",
        "SELECT user_id,max(progress) FROM user_quests WHERE quest_type='work' GROUP BY user_id",
        "SELECT user_id,sum(points) FROM quest_contributions WHERE kind='work' GROUP BY user_id",
        "SELECT uid,n FROM careers WHERE kind='luck'",
        """SELECT user_id,1 FROM users WHERE last_work>0 AND NOT EXISTS
            (SELECT 1 FROM work_choices WHERE uid=users.user_id)""",
    ):
        for uid, n in await db.execute_fetchall(query):
            remember(uid, n)
    # A positive contract flow proves at least one claim that day. Exclude deposits.
    for uid, w, c, d in await db.execute_fetchall("""SELECT uid,
        count(distinct CASE WHEN source IN ('work','beggar') THEN day END),
        count(distinct CASE WHEN source='contract' THEN day END),
        count(distinct CASE WHEN source='daily' THEN day END)
        FROM eco_flows WHERE income>0 AND source IN ('work','beggar','contract','daily') GROUP BY uid"""):
        remember(uid, w, c, d)
    await db.executemany(
        """INSERT INTO profile_counts(uid,season,shifts,contracts) VALUES(?,?,?,?)
        ON CONFLICT(uid,season) DO UPDATE SET shifts=max(shifts,excluded.shifts),
        contracts=max(contracts,excluded.contracts)""",
        [(u, season, w, c) for u, (w, c, _) in counts.items() if w or c],
    )
    # Display only. The actual daily_total drives rewards and must stay untouched.
    extra = []
    for uid, last, total in await db.execute_fetchall(
        "SELECT user_id,last_daily,daily_total FROM users WHERE last_daily>0"
    ):
        delta = max(1, counts[uid][2]) - (total or 0)
        if delta > 0:
            extra.append((uid, season, delta))
    await db.executemany("INSERT INTO profile_daily_history VALUES(?,?,?)", extra)
