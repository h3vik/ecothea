"""One-time template upgrade. Existing assigned quests keep their values and IDs."""

from core.quest_catalog import BASE, CATALOG, LIMITS


async def migrate(db, legacy):
    await db.execute("BEGIN IMMEDIATE")
    for table, additions in {
        "user_quests": {"rarity": "INTEGER DEFAULT 0", "q_title": "TEXT", "q_description": "TEXT"},
        "quest_templates": {"built_in": "INTEGER DEFAULT 0", "enabled": "INTEGER DEFAULT 1"},
    }.items():
        existing = {r[1] for r in await db.execute_fetchall(f"PRAGMA table_info({table})")}
        for name, spec in additions.items():
            if name not in existing:
                await db.execute(f"ALTER TABLE {table} ADD COLUMN {name} {spec}")
    for sql in (
        "CREATE TABLE IF NOT EXISTS quest_versions(version INTEGER PRIMARY KEY)",
        "CREATE TABLE IF NOT EXISTS quest_resets(user_id INTEGER PRIMARY KEY,revision INTEGER)",
        "CREATE TABLE IF NOT EXISTS quest_state(user_id INTEGER PRIMARY KEY, payload TEXT NOT NULL)",
        """CREATE TABLE IF NOT EXISTS quest_goals(
            guild INTEGER, week TEXT, kind TEXT, target INTEGER NOT NULL,
            progress INTEGER DEFAULT 0, boost_until INTEGER DEFAULT 0,
            PRIMARY KEY(guild,week,kind))""",
        """CREATE TABLE IF NOT EXISTS quest_contributions(
            guild INTEGER, week TEXT, kind TEXT, user_id INTEGER, points INTEGER DEFAULT 0,
            paid INTEGER DEFAULT 0, PRIMARY KEY(guild,week,kind,user_id))""",
        """CREATE INDEX IF NOT EXISTS idx_contribution_top
            ON quest_contributions(guild,week,kind,points DESC,user_id)""",
        "CREATE INDEX IF NOT EXISTS idx_quest_ref ON user_quests(template_id) WHERE q_title IS NULL",
        "CREATE INDEX IF NOT EXISTS idx_quest_inventory ON inventory(user_id,item_id)",
        "CREATE INDEX IF NOT EXISTS idx_quest_case ON case_items(case_id)",
        """CREATE TABLE IF NOT EXISTS quest_rules(guild INTEGER PRIMARY KEY,
            work INTEGER NOT NULL, chat_paid INTEGER NOT NULL)""",
    ):
        await db.execute(sql)
    # Freeze legacy display text only if an administrator changes a referenced template.
    for event in ("UPDATE", "DELETE"):
        await db.execute(f"""CREATE TRIGGER IF NOT EXISTS quest_snapshot_{event}
            BEFORE {event} ON quest_templates BEGIN
              UPDATE user_quests SET q_title=OLD.title, q_description=OLD.description
              WHERE template_id=OLD.id AND q_title IS NULL;
            END""")
    if not (await db.execute("INSERT OR IGNORE INTO quest_versions VALUES(2)")).rowcount:
        return
    # Retain exact old defaults for their existing references only. Custom edits survive.
    await db.executemany(
        """UPDATE quest_templates SET enabled=0,built_in=-1
        WHERE quest_type=? AND title=? AND description=? AND min_target=? AND max_target=?
        AND reward_min=? AND reward_max=? AND period=? AND reward_role_id IS NULL
        AND channel_id IS NULL""",
        legacy,
    )
    rows = []
    for kind, (group, title, description, *values) in CATALOG.items():
        factor = {"Игры": 65, "Банк": 80, "Предметы": 85}.get(group, 100)
        for period, target in zip(LIMITS, values):
            if not target:
                continue
            base = BASE[period] * factor // 100
            rows.append(
                (
                    kind,
                    title,
                    description,
                    max(1, target * 4 // 5),
                    target,
                    base * 9 // 10,
                    base * 11 // 10,
                    period,
                )
            )
    await db.executemany(
        """INSERT INTO quest_templates
        (quest_type,title,description,min_target,max_target,reward_min,reward_max,period,built_in)
        VALUES(?,?,?,?,?,?,?,?,1)""",
        rows,
    )
