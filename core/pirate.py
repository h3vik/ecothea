"""Independent draws per eligible action. Writes use the caller's transaction."""
import sqlite3
import secrets
import time
from dataclasses import dataclass
from core import specs

DAY = 86400
DURATION = DAY * 7
SEASON = "coalesce((SELECT revision FROM quest_resets WHERE user_id=-1),0)"


# Exact winning tickets per draw. Each standard tier doubles the odds.
SCALE = 137_500
WORK = 1
DAILY = 10
CASES = {1: 1, 2: 2, 3: 4, 4: 8, 5: 16, 6: 10, 7: 10, 8: 10}


async def init(db):
    # Serialize repairs with other writers. Never commit a caller's transaction.
    own = not db.in_transaction
    if own:
        await db.execute("BEGIN IMMEDIATE")
    try:
        await _schema(db)
        if own:
            await db.commit()
    except BaseException:
        if own:
            await db.rollback()
        raise


async def _schema(db):
    tables = {r[0] for r in await db.execute_fetchall(
        "SELECT name FROM sqlite_master WHERE type='table' AND name IN ('pirate_tokens','old_pirate_tokens','pirate_claims')")}
    if "pirate_tokens" not in tables and "old_pirate_tokens" in tables:
        await db.execute("ALTER TABLE old_pirate_tokens RENAME TO pirate_tokens")
    saved = "pirate_claims" in tables
    legacy = any(r[1] == "unlock" for r in await db.execute_fetchall("PRAGMA table_info(pirate_tokens)"))
    if legacy and saved:
        await db.execute("CREATE TEMP TABLE saved_claims AS SELECT token,sku FROM pirate_claims")
        await db.execute("DROP TABLE pirate_claims")
    if legacy:
        await db.execute("ALTER TABLE pirate_tokens RENAME TO old_pirate_tokens")
    await db.execute("""CREATE TABLE IF NOT EXISTS pirate_tokens(
        id INTEGER PRIMARY KEY AUTOINCREMENT, guild INTEGER NOT NULL, season INTEGER NOT NULL,
        uid INTEGER NOT NULL, source TEXT, won REAL, activated REAL)""")
    if legacy:
        await db.execute("""INSERT INTO pirate_tokens(id,guild,season,uid,source,won,activated)
            SELECT id,guild,season,uid,source,won,activated FROM old_pirate_tokens WHERE uid IS NOT NULL""")
        await db.execute("DROP TABLE old_pirate_tokens")
    await db.execute("""CREATE TABLE IF NOT EXISTS pirate_attempts(
        guild INTEGER, season INTEGER, source TEXT, attempts INTEGER NOT NULL,
        PRIMARY KEY(guild,season,source))""")
    await db.execute("CREATE INDEX IF NOT EXISTS pirate_owner ON pirate_tokens(guild,uid,activated)")
    await db.execute("""CREATE TABLE IF NOT EXISTS pirate_claims(
        token INTEGER NOT NULL REFERENCES pirate_tokens(id), sku TEXT NOT NULL,
        PRIMARY KEY(token,sku))""")
    await db.execute("""CREATE TABLE IF NOT EXISTS pirate_shifts(
        guild INTEGER NOT NULL, uid INTEGER NOT NULL, stamp REAL NOT NULL,
        PRIMARY KEY(guild,uid))""")
    if "pirate_tokens" not in tables and "old_pirate_tokens" not in tables:
        # Never reuse a lost token ID still referenced by purchases.
        high = (await db.execute_fetchall("SELECT max(token) FROM pirate_claims"))[0][0] or 0
        if any(r[1] == "pirate_token" for r in await db.execute_fetchall("PRAGMA table_info(inventory)")):
            high = max(high, (await db.execute_fetchall("SELECT max(pirate_token) FROM inventory"))[0][0] or 0)
        if high:
            await db.execute("INSERT INTO sqlite_sequence(name,seq) VALUES('pirate_tokens',?)", (high,))
    if legacy and saved:
        await db.execute("INSERT INTO pirate_claims SELECT token,sku FROM saved_claims")
        await db.execute("DROP TABLE saved_claims")


async def new_season(db, guild):
    await db.execute("DELETE FROM pirate_shifts WHERE guild=?", (guild,))


async def roll(db, interaction, source, now, *, case_id=None):
    guild = getattr(getattr(interaction, "guild", None), "id", None)
    if not isinstance(guild, int) or source not in ("daily", "case", "work"):
        return False
    uid = interaction.user.id
    scale = SCALE
    chance = DAILY
    if source == "case":
        if not isinstance(case_id, int):
            return False
        chance = CASES.get(case_id, CASES[1])
        source = f"case:{case_id}"
    if source == "work":
        scale = 34_000
        chance = WORK
        shift = await db.execute("""INSERT INTO pirate_shifts VALUES(?,?,?)
            ON CONFLICT(guild,uid) DO UPDATE SET stamp=excluded.stamp
            WHERE excluded.stamp-pirate_shifts.stamp >= 3600""", (guild, uid, now))
        if not shift.rowcount:
            return False
    await db.execute(f"""INSERT INTO pirate_attempts VALUES(?,{SEASON},?,1)
        ON CONFLICT(guild,season,source) DO UPDATE SET attempts=attempts+1""", (guild,source))
    if secrets.randbelow(scale) >= chance:
        return False
    await db.execute(f"""INSERT INTO pirate_tokens(guild,season,uid,source,won)
        VALUES(?,{SEASON},?,?,?)""", (guild,uid,source,now))
    return True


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
    try:
        return await _active(db, guild, uid, now)
    except sqlite3.OperationalError as exc:
        if str(exc) not in ("no such table: pirate_tokens", "no such table: pirate_claims"):
            raise
        await init(db)
        return await _active(db, guild, uid, now)


async def _active(db, guild, uid, now):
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
