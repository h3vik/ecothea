"""Shared weekly goals. Work and rewarded chat already run in economy transactions."""

from datetime import timedelta
from core.quest_catalog import periods

GOALS = {"work": "🏗️ Смены", "chat_paid": "💬 Награды за чат"}
POOL = 40000
MAX_SHARE = 1500
BOOST = 10
HOURS = 6


async def ensure_goals(db, guild, now):
    week = periods(now)["weekly"]
    gid = guild.id
    if await db.execute_fetchall("SELECT 1 FROM quest_goals WHERE guild=? AND week=? LIMIT 1", (gid, week)):
        return
    rules = await db.execute_fetchall("SELECT work,chat_paid FROM quest_rules WHERE guild=?", (gid,))
    targets = list(rules[0]) if rules else [250, 1800]
    if not rules:
        last, older = (periods(now - timedelta(days=d))["weekly"] for d in (7, 14))
        for i, k in enumerate(GOALS):
            data = await db.execute_fetchall(
                """SELECT target FROM quest_goals
                WHERE guild=? AND week=? AND kind=?""",
                (gid, last, k),
            )
            if not data:
                continue
            base = data[0][0]
            weeks = await db.execute_fetchall(
                """SELECT n FROM eco_weeks WHERE guild=?
                AND week IN (?,?) AND kind=?""",
                (gid, last, older, k),
            )
            targets[i] = base
            if len(weeks) == 2:
                average = sum(n for (n,) in weeks) / 2
                targets[i] = max((base * 85 + 99) // 100, min(base * 115 // 100, round(average * 0.9)))
    await db.executemany("INSERT OR IGNORE INTO eco_weeks VALUES (?,?,?,0)", [(gid, week, k) for k in GOALS])
    await db.executemany(
        "INSERT OR IGNORE INTO quest_goals(guild,week,kind,target) VALUES (?,?,?,?)",
        [(gid, week, k, goal) for k, goal in zip(GOALS, targets)],
    )
    # Keep one week of grace to collect rewards. Week keys sort by Monday.
    oldest = periods(now - timedelta(days=7))["weekly"]
    for table in ("quest_contributions", "quest_goals"):
        await db.execute(f"DELETE FROM {table} WHERE guild=? AND week<?", (gid, oldest))


async def contribute(db, guild, uid, kind, now):
    if not guild or kind not in GOALS:
        return
    keys = (guild.id, periods(now)["weekly"], kind)
    result = await db.execute_fetchall(
        "SELECT progress,target FROM quest_goals WHERE guild=? AND week=? AND kind=?", keys
    )
    if not result:
        await ensure_goals(db, guild, now)
        result = await db.execute_fetchall(
            "SELECT progress,target FROM quest_goals WHERE guild=? AND week=? AND kind=?", keys
        )
    if kind == "work":
        change = await db.execute(
            """INSERT INTO eco_team VALUES(?,?,?,1)
             ON CONFLICT(guild,day,uid) DO UPDATE SET n=n+1 WHERE n<15""",
            (guild.id, now.date().isoformat(), uid),
        )
        if not change.rowcount:
            return
    await db.execute(
        """INSERT INTO eco_weeks VALUES(?,?,?,1)
         ON CONFLICT(guild,week,kind) DO UPDATE SET n=n+1""",
        keys,
    )
    count, target = result[0]
    if count >= target:
        return
    end = int(now.timestamp()) + 3600 * HOURS if count + 1 == target else 0
    await db.execute(
        "UPDATE quest_goals SET progress=progress+1,boost_until=? WHERE guild=? AND week=? AND kind=?",
        (end, *keys),
    )
    await db.execute(
        """INSERT INTO quest_contributions(guild,week,kind,user_id,points) VALUES (?,?,?,?,1)
        ON CONFLICT(guild,week,kind,user_id) DO UPDATE SET points=points+1""",
        (*keys, uid),
    )


def share(points, target):
    return min(MAX_SHARE, POOL * points // target)


async def dashboard(db, guild, uid, now):
    await ensure_goals(db, guild, now)
    week = periods(now)["weekly"]
    rows = await db.execute_fetchall(
        """SELECT g.week,g.kind,g.progress,g.target,g.boost_until,
            COALESCE(c.points,0),COALESCE(c.paid,0)
        FROM quest_goals g LEFT JOIN quest_contributions c
        ON (g.guild,g.week,g.kind)=(c.guild,c.week,c.kind) AND c.user_id=?
        WHERE g.guild=? AND (g.week=? OR (g.progress>=g.target AND c.points>0 AND c.paid=0))
        ORDER BY g.week DESC,g.kind""",
        (uid, guild.id, week),
    )
    result = []
    for stamp, kind, done, goal, end, mine, paid in rows:
        top = await db.execute_fetchall(
            """SELECT c.user_id, c.points, u.is_invisible
            FROM quest_contributions c JOIN users u ON u.user_id=c.user_id
            WHERE guild=? AND week=? AND kind=? ORDER BY points DESC,c.user_id LIMIT 3""",
            (guild.id, stamp, kind),
        )
        result.append((stamp, kind, done, goal, end, mine, paid, top))
    return result


async def collect(db, guild, uid, now):
    total = 0
    for week, kind, done, goal, _, points, paid, _ in await dashboard(db, guild, uid, now):
        if paid or not points or done < goal:
            continue
        changed = await db.execute(
            """UPDATE quest_contributions SET paid=1
            WHERE guild=? AND week=? AND kind=? AND user_id=? AND paid=0""",
            (guild.id, week, kind, uid),
        )
        if changed.rowcount:
            total += share(points, goal)
    if total:
        await db.execute(
            "UPDATE users SET eco_source='quest',balance=balance+? WHERE user_id=?", (total, uid)
        )
    return total
