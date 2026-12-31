"""One persistent draw per guild and wipe. Writes use the caller's transaction."""
import os
import secrets
import time
from dataclasses import dataclass
from core import specs

DAY = 86400
DURATION = DAY * 7
SEASON = "coalesce((SELECT revision FROM quest_resets WHERE user_id=-1),0)"


async def init(db):
    await db.execute("""CREATE TABLE IF NOT EXISTS pirate_tokens(
        id INTEGER PRIMARY KEY, guild INTEGER NOT NULL, season INTEGER NOT NULL,
        unlock REAL NOT NULL, uid INTEGER, source TEXT, won REAL, activated REAL,
        UNIQUE(guild,season))""")
    await db.execute("CREATE INDEX IF NOT EXISTS pirate_owner ON pirate_tokens(guild,uid,activated)")
    await db.execute("""CREATE TABLE IF NOT EXISTS pirate_claims(
        token INTEGER NOT NULL REFERENCES pirate_tokens(id), sku TEXT NOT NULL,
        PRIMARY KEY(token,sku))""")
    await db.execute("""CREATE TABLE IF NOT EXISTS pirate_shifts(
        guild INTEGER NOT NULL, uid INTEGER NOT NULL, stamp REAL NOT NULL,
        PRIMARY KEY(guild,uid))""")


async def schedule(db, guild, now, after_wipe=False):
    span = 90 * DAY
    if not after_wipe or os.getenv("ECOTHEA_SEASON_END"):
        remaining = specs.cutoff(now) - now
        if remaining > 0:
            span = remaining
    unlock = now + secrets.randbelow(max(1, int(span - min(DURATION, span / 10))))
    await db.execute(f"INSERT OR IGNORE INTO pirate_tokens(guild,season,unlock) VALUES(?,{SEASON},?)",
                     (guild, unlock))


async def new_season(db, guild):
    await db.execute("DELETE FROM pirate_shifts WHERE guild=?", (guild,))
    await schedule(db, guild, time.time(), True)


async def roll(db, interaction, source, now):
    guild = getattr(getattr(interaction, "guild", None), "id", None)
    if not isinstance(guild, int) or source not in ("daily", "case", "work"):
        return False
    uid = interaction.user.id
    row = await specs.row(db, f"SELECT unlock,uid FROM pirate_tokens WHERE guild=? AND season={SEASON}", guild)
    if not row:
        await schedule(db, guild, now)
    elif row[1] is not None:
        return False
    if source == "work":
        shift = await db.execute("""INSERT INTO pirate_shifts VALUES(?,?,?)
            ON CONFLICT(guild,uid) DO UPDATE SET stamp=excluded.stamp
            WHERE excluded.stamp-pirate_shifts.stamp >= 3600""", (guild, uid, now))
        if not shift.rowcount:
            return False
    if row and row[0] > now:
        return False
    result = await db.execute(f"""UPDATE pirate_tokens SET uid=?,source=?,won=?
        WHERE guild=? AND season={SEASON} AND uid IS NULL AND unlock<=?""", (uid,source,now,guild,now))
    return result.rowcount == 1


@dataclass(frozen=True)
class Pass:
    token: int
    until: float
    claimed: frozenset
    day: int = 0

    @property
    def renews(self):
        return self.until - (6 - self.day) * DAY

    def key(self, sku, daily=False):
        # Pre-upgrade purchases count as day one. Lifetime claims keep their keys.
        return f"{sku}@{self.day}" if daily and self.day else str(sku)


async def active(db, guild, uid, now=None):
    now = time.time() if now is None else now
    rec = await specs.row(db, """SELECT id,activated FROM pirate_tokens
        WHERE guild=? AND uid=? AND activated>? AND activated<=? ORDER BY activated DESC LIMIT 1""", guild,uid,now-DURATION,now)
    if rec:
        keys = await db.execute_fetchall("SELECT sku FROM pirate_claims WHERE token=?", (rec[0],))
        return Pass(rec[0], rec[1]+DURATION, frozenset(k for k, in keys), int((now-rec[1])//DAY))


async def pending(db, guild, uid):
    return await db.execute_fetchall("""SELECT id FROM pirate_tokens
        WHERE guild=? AND uid=? AND activated IS NULL ORDER BY id""", (guild,uid))


async def activate(db, guild, uid, token, now):
    result = await db.execute("""UPDATE pirate_tokens SET activated=?
        WHERE id=? AND guild=? AND uid=? AND activated IS NULL AND NOT EXISTS(
        SELECT 1 FROM pirate_tokens WHERE guild=? AND uid=? AND activated>?)""",
        (now,token,guild,uid,guild,uid,now-DURATION))
    return result.rowcount == 1


async def check_quote(db, interaction, quoted, sku, *, daily=False):
    current = await active(db, getattr(interaction.guild, "id", None), interaction.user.id)
    if (current and (current.token, current.day)) != (quoted and (quoted.token, quoted.day)):
        raise ValueError("Условия изменились. Откройте /shop заново. Монеты не списаны.")
    if not current or sku is None:
        return current
    sku = current.key(sku, daily)
    result = await db.execute("INSERT OR IGNORE INTO pirate_claims VALUES(?,?)", (current.token,str(sku)))
    if not result.rowcount:
        raise ValueError("Вы уже забрали этот товар по жетону.")
    return Pass(current.token,current.until,current.claimed | {sku},current.day)
