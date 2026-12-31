"""Inventory provenance, quotes and atomic settlement. No Discord calls during writes."""

from dataclasses import dataclass

MAX_SLOTS = 6
CASH_LIMIT = 50_000
MAX_COINS = 1_000_000


class Changed(Exception):
    """Offer cannot be executed as displayed."""


async def migrate(db):
    await db.execute("BEGIN IMMEDIATE")
    if "pirate_token" not in {r[1] for r in await db.execute_fetchall("PRAGMA table_info(inventory)")}:
        await db.execute("ALTER TABLE inventory ADD COLUMN pirate_token INTEGER")
    if await db.execute_fetchall("SELECT 1 FROM sqlite_master WHERE name='trade_receipts'"):
        return
    await db.execute("ALTER TABLE inventory ADD COLUMN prize_case INTEGER")
    await db.execute("ALTER TABLE inventory ADD COLUMN case_value INTEGER NOT NULL DEFAULT 0")
    await db.execute("CREATE INDEX IF NOT EXISTS idx_bag_owner ON inventory(user_id,id)")
    await db.execute("""CREATE TABLE trade_receipts(token TEXT PRIMARY KEY, player_a INTEGER,player_b INTEGER,
        coins_a INTEGER,coins_b INTEGER,finished INTEGER)""")
    # In 3.1 the shop granted roles directly. Also recover prizes never offered
    # for sale. A paid inventory item without provenance stays unmarked.
    await db.execute("""UPDATE inventory AS i SET prize_case=(
        SELECT c.id FROM shop_items s JOIN case_items r ON
        (r.item_type='item' AND r.item_id=s.id OR r.item_type='role' AND r.role_id=s.role_id)
        JOIN cases c ON c.id=r.case_id WHERE s.id=i.item_id AND (s.role_id>0 OR (s.price=0 AND s.name NOT LIKE 'Кейс: %'))
        ORDER BY c.price,c.id LIMIT 1)""")
    await db.execute("""UPDATE inventory SET case_value=coalesce((SELECT price FROM cases WHERE id=prize_case),0)
        WHERE prize_case IS NOT NULL""")


async def grant(db, uid, item_id, case_id):
    await db.execute(
        """INSERT INTO inventory(user_id,item_id,prize_case,case_value)
        VALUES(?,?,?,coalesce((SELECT price FROM cases WHERE id=?),0))""",
        (uid, item_id, case_id, case_id),
    )


@dataclass(frozen=True)
class Item:
    id: int
    sku: int
    name: str
    role: int | None
    charges: int
    code: str | None
    price: int
    case: int | None
    fallback: int
    category: str
    effect: int
    message: str | None

    @property
    def label(self):
        return self.name + (f" · {self.charges}/5" if self.code == "energy" else "")

    @property
    def quote(self):
        if self.case is None:
            return 0
        base = self.price if self.price > 0 else self.fallback
        return max(0, base * self.charges // 10 if self.code == "energy" else base // 2)


async def bag(db, uid, ids=None, *, guild=None):
    if ids is not None and not ids:
        return []
    sql = """SELECT i.id,s.id,coalesce(c.name,s.name),s.role_id,i.charges,g.code,coalesce(s.price,0),
         i.prize_case,i.case_value,CASE WHEN s.role_id>0 THEN 'role' WHEN s.is_key THEN 'key'
         WHEN c.id IS NOT NULL THEN 'case' ELSE 'item' END,coalesce(s.add_balance,0),s.message
         FROM inventory i JOIN shop_items s ON s.id=i.item_id
         LEFT JOIN season_goods g ON g.id=s.id LEFT JOIN cases c ON s.name='Кейс: '||c.id
         WHERE i.user_id=? AND i.pirate_token IS NULL"""
    args = [uid]
    if ids is not None:
        sql += " AND i.id IN (" + ",".join("?" for _ in ids) + ")"
        args.extend(ids)
    items = [Item(*r) for r in await db.execute_fetchall(sql + " ORDER BY i.id DESC", args)]
    if isinstance(guild, int) and (ids is None or any(i < 0 for i in ids)):
        # Negative IDs isolate token rows from inventory autoincrement IDs.
        from core.pirate import pending
        tokens = [Item(-tid, 0, "Пиратский жетон · 7 дней", None, 1, None, 0, None, 0,
                       "token", 0, None) for tid, in await pending(db, guild, uid)
                  if ids is None or -tid in ids]
        return tokens + items
    return items


async def check(db, uid, items, *, guild=None):
    by_id = {x.id: x for x in items}
    if len(by_id) != len(items) or {x.id: x for x in await bag(db, uid, by_id, guild=guild)} != by_id:
        raise Changed("Инвентарь изменился. Проверьте предметы и составьте предложение заново.")


async def sell(db, uid, item):
    await db.execute("BEGIN IMMEDIATE")
    try:
        await check(db, uid, [item])
        amount = item.quote
        if not amount:
            raise Changed("У этого предмета нет цены выкупа.")
        await db.execute("INSERT OR IGNORE INTO users(user_id) VALUES(?)", (uid,))
        await db.execute("DELETE FROM inventory WHERE id=? AND user_id=?", (item.id, uid))
        await db.execute(
            "UPDATE users SET eco_source='buyback',balance=balance+? WHERE user_id=?", (amount, uid)
        )
        await db.commit()
        return amount
    except BaseException:
        await db.rollback()
        raise


@dataclass(frozen=True)
class Offer:
    items: tuple[Item, ...] = ()
    coins: int = 0

    @property
    def fee(self):
        return self.coins * 2 // 100

    @property
    def net(self):
        return self.coins - self.fee


def donor(offers):
    active = [i for i, o in enumerate(offers) if o.items or o.coins]
    return active[0] if len(active) == 1 else None


def validate(offers):
    if len(offers) != 2 or not any(o.items or o.coins for o in offers):
        raise Changed("Добавьте предметы или монеты.")
    if not any(o.items for o in offers) and any(o.coins > CASH_LIMIT for o in offers):
        raise Changed("Для суммы свыше 50 000 нужен хотя бы один предмет в обмене.")
    for o in offers:
        if len(o.items) > MAX_SLOTS or type(o.coins) != int or not 0 <= o.coins <= MAX_COINS:
            raise Changed("Проверьте количество предметов и сумму.")


async def settle(db, token, players, offers, *, gift_by=None, guild=None):
    validate(offers)
    giver = donor(offers)
    if giver is not None and players[giver] != gift_by:
        raise Changed("Даритель должен подтвердить передачу без оплаты.")
    if len(set(players)) != 2:
        raise Changed("Нужны два разных игрока.")
    await db.execute("BEGIN IMMEDIATE")
    try:
        receipt = await db.execute(
            """INSERT OR IGNORE INTO trade_receipts VALUES(?,?,?,?,?,strftime('%s','now'))""",
            (token, *players, offers[0].coins, offers[1].coins),
        )
        if not receipt.rowcount:
            raise Changed("Этот обмен уже проведён.")
        for uid, o in zip(players, offers):
            await check(db, uid, o.items, guild=guild)
            await db.execute("INSERT OR IGNORE INTO users(user_id) VALUES(?)", (uid,))
            if o.coins:
                debit = await db.execute(
                    """UPDATE users SET balance=balance-?,eco_source='transfer'
                     WHERE user_id=? AND balance>=?""",
                    (o.coins, uid, o.coins),
                )
                if not debit.rowcount:
                    raise Changed("У одного из участников недостаточно монет в кошельке.")
        for side, o in enumerate(offers):
            other = players[1 - side]
            for item in o.items:
                if item.category == "token":
                    changed = await db.execute(
                        """UPDATE pirate_tokens SET uid=? WHERE id=? AND guild=?
                           AND uid=? AND activated IS NULL""", (other, -item.id, guild, players[side])
                    )
                else:
                    changed = await db.execute(
                        "UPDATE inventory SET user_id=? WHERE id=? AND user_id=?", (other, item.id, players[side])
                    )
                if not changed.rowcount:
                    raise Changed("Один из предметов уже недоступен.")
            if o.net:
                await db.execute(
                    "UPDATE users SET balance=balance+?,eco_source='transfer' WHERE user_id=?", (o.net, other)
                )
        await db.commit()
    except BaseException:
        await db.rollback()
        raise
