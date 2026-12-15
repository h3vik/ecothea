import discord
from discord.ext import commands
from discord import app_commands
import aiosqlite
import time
from core.config import DB_PATH, DB_TIMEOUT
from parasite_system import is_parasite_item, parasite_manager, PARASITE_ROLE_ID


async def inventory_autocomplete(interaction: discord.Interaction, current: str):
    async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
        async with db.execute("""
            SELECT DISTINCT s.name
            FROM inventory i
            JOIN shop_items s ON i.item_id = s.id
            WHERE i.user_id = ? AND s.name LIKE ?
        """, (interaction.user.id, f"%{current}%")) as cursor:
            items = await cursor.fetchall()

    return [app_commands.Choice(name=item[0], value=item[0]) for item in items[:25]]


async def _has_role_id_column(db) -> bool:
    async with db.execute("PRAGMA table_info(shop_items)") as cursor:
        cols = await cursor.fetchall()
    return any(col[1] == "role_id" for col in cols)


def _find_role_for_item(guild: discord.Guild | None, item_name: str, role_id: int | None) -> discord.Role | None:
    if not guild:
        return None

    if role_id:
        role = guild.get_role(int(role_id))
        if role:
            return role

    clean_name = item_name.strip().lower()
    for role in guild.roles:
        if role.name.strip().lower() == clean_name:
            return role

    return None


class Inventory(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="inventory", description="Посмотреть свой инвентарь")
    async def inventory(self, interaction: discord.Interaction):
        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            async with db.execute("""
                SELECT s.id, s.name, s.message, s.is_key
                FROM inventory i
                JOIN shop_items s ON i.item_id = s.id
                WHERE i.user_id = ?
            """, (interaction.user.id,)) as cursor:
                items = await cursor.fetchall()

        if not items:
            await interaction.response.send_message("🎒 Ваш инвентарь пуст.", ephemeral=True)
            return

        embed = discord.Embed(title="🎒 Ваш инвентарь", color=discord.Color.blue())

        item_counts = {}
        for item_id, name, message, is_key in items:
            if name in item_counts:
                item_counts[name]["count"] += 1
            else:
                item_counts[name] = {"count": 1, "message": message, "id": item_id, "is_key": is_key}

        for name, data in item_counts.items():
            desc = data["message"] or "Без описания"

            if data["is_key"] or "Кейс:" in name:
                desc += "\n*🔒 Этот предмет нельзя использовать здесь. Он нужен для открытия кейсов в `/cases`.*"
            else:
                desc += "\n*Используйте `/use` для активации.*"

            embed.add_field(
                name=f"{name} (x{data['count']})",
                value=desc,
                inline=False
            )

        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="use", description="Использовать предмет из инвентаря")
    @app_commands.describe(item_name="Начни вводить название, чтобы выбрать предмет")
    @app_commands.autocomplete(item_name=inventory_autocomplete)
    async def use(self, interaction: discord.Interaction, item_name: str):
        async with aiosqlite.connect(DB_PATH, timeout=DB_TIMEOUT) as db:
            has_role_col = await _has_role_id_column(db)

            async with db.execute("SELECT is_invisible FROM users WHERE user_id = ?", (interaction.user.id,)) as cursor:
                u_row = await cursor.fetchone()
                is_inv = u_row[0] if u_row else 0

            if has_role_col:
                query = """
                    SELECT i.id, s.add_balance, s.message, s.is_key, s.role_id, s.id
                    FROM inventory i
                    JOIN shop_items s ON i.item_id = s.id
                    WHERE i.user_id = ? AND s.name = ?
                """
            else:
                query = """
                    SELECT i.id, s.add_balance, s.message, s.is_key, NULL, s.id
                    FROM inventory i
                    JOIN shop_items s ON i.item_id = s.id
                    WHERE i.user_id = ? AND s.name = ?
                """

            async with db.execute(query, (interaction.user.id, item_name)) as cursor:
                inv_item = await cursor.fetchone()

            if not inv_item:
                await interaction.response.send_message("❌ У вас нет такого предмета!", ephemeral=True)
                return

            inv_id, add_balance, message, is_key, role_id, shop_item_id = inv_item

            if is_key:
                await interaction.response.send_message("❌ Это ключ! Его нельзя использовать здесь. Открывайте кейсы через меню `/cases`.", ephemeral=True)
                return

            if "Кейс:" in item_name:
                await interaction.response.send_message("❌ Это кейс! Его нельзя использовать здесь. Открывайте кейсы через меню `/cases`.", ephemeral=True)
                return

            # --- ЛОГИКА ПАРАЗИТА ---
            if is_parasite_item(item_id=shop_item_id, name=item_name):
                parasite_role = interaction.guild.get_role(PARASITE_ROLE_ID) if interaction.guild else None
                member = interaction.user if isinstance(interaction.user, discord.Member) else None
                if not parasite_role or not member:
                    await interaction.response.send_message(
                        "❌ Роль **Паразит** не найдена или команда вызвана вне сервера. Предмет не списан.",
                        ephemeral=True
                    )
                    return
                if parasite_role not in member.roles:
                    try:
                        await member.add_roles(parasite_role, reason=f"Активация предмета {item_name}")
                    except (discord.Forbidden, discord.HTTPException) as e:
                        await interaction.response.send_message(
                            f"❌ Не удалось выдать роль **{parasite_role.name}**: `{e}`. Предмет не списан.",
                            ephemeral=True
                        )
                        return
                await parasite_manager.mark_owner_ready(db, interaction.user.id)
                await db.execute("DELETE FROM inventory WHERE id = ?", (inv_id,))
                await db.commit()
                embed = discord.Embed(
                    title="🦠 Паразит активирован!",
                    description=f"Вам выдана роль {parasite_role.mention}!\nПроверьте прогресс и цели через `/parasite`.",
                    color=discord.Color.dark_green()
                )
                await interaction.response.send_message(embed=embed, ephemeral=(is_inv == 1))
                return

            # --- ЛОГИКА ЭЛИКСИРА ---
            if "эликсир" in item_name.lower():
                boost_dur = 3600
                new_boost_until = time.time() + boost_dur

                await db.execute(
                    "UPDATE users SET donate_boost_until = MAX(donate_boost_until, ?) WHERE user_id = ?",
                    (new_boost_until, interaction.user.id)
                )
                await db.execute("DELETE FROM inventory WHERE id = ?", (inv_id,))
                await db.commit()

                embed = discord.Embed(
                    title="🧪 Эликсир выпит!",
                    description=(
                        "Вы чувствуете невероятный прилив сил.\n"
                        "Ваш заработок увеличен **(x2.0)** на **1 час**!"
                    ),
                    color=discord.Color.purple()
                )
                await interaction.response.send_message(embed=embed, ephemeral=(is_inv == 1))
                return

            # --- ВЫДАЧА РОЛИ (ЕСЛИ ПРИВЯЗАНА ИЛИ СОВПАДАЕТ ПО НАЗВАНИЮ) ---
            role_note = ""
            target_role = _find_role_for_item(interaction.guild, item_name, role_id)
            member = interaction.user if isinstance(interaction.user, discord.Member) else None

            if target_role and member:
                if target_role in member.roles:
                    role_note = f"\n\n🎭 Роль **{target_role.name}** уже есть у вас."
                else:
                    try:
                        await member.add_roles(target_role, reason=f"Активация предмета {item_name}")
                        role_note = f"\n\n🎭 Вам выдана роль **{target_role.name}**!"
                    except discord.Forbidden:
                        await interaction.response.send_message(
                            f"❌ Не удалось выдать роль **{target_role.name}**: проверьте права бота и позицию роли в настройках сервера. Предмет не списан.",
                            ephemeral=True
                        )
                        return
                    except discord.HTTPException as e:
                        await interaction.response.send_message(
                            f"❌ Ошибка Discord при выдаче роли **{target_role.name}**: `{e}`. Предмет не списан.",
                            ephemeral=True
                        )
                        return
            elif role_id or item_name.strip().lower() == "зимние цвета":
                await interaction.response.send_message(
                    f"❌ Роль для предмета **{item_name}** не найдена на сервере или команда вызвана вне сервера. Предмет не списан.",
                    ephemeral=True
                )
                return

            # --- АКТИВАЦИЯ ОБЫЧНОГО ПРЕДМЕТА ---
            if add_balance:
                async with db.execute("SELECT balance FROM users WHERE user_id = ?", (interaction.user.id,)) as cursor:
                    row = await cursor.fetchone()
                    curr_bal = row[0] if row else 0

                new_bal = curr_bal + add_balance
                await db.execute("UPDATE users SET balance = ? WHERE user_id = ?", (new_bal, interaction.user.id))

            await db.execute("DELETE FROM inventory WHERE id = ?", (inv_id,))
            await db.commit()

        embed = discord.Embed(title="✨ Предмет активирован!", color=discord.Color.gold())
        text = f"Вы использовали **{item_name}**."
        if message:
            text += f"\n\n{message}"
        if add_balance:
            text += f"\n\nВаш баланс изменен на **{add_balance:+,}**."
        if role_note:
            text += role_note

        embed.description = text

        is_text_item = (not add_balance) and (not role_note) and bool(message and message.strip())
        is_ephemeral = False if is_text_item else (is_inv == 1)

        await interaction.response.send_message(embed=embed, ephemeral=is_ephemeral)


async def setup(bot):
    await bot.add_cog(Inventory(bot))