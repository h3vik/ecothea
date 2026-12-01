import discord
from discord.ext import commands
from discord import app_commands
import aiosqlite
import time
from core.config import DB_PATH

# Функция для автодополнения (подсказок при вводе)
async def inventory_autocomplete(interaction: discord.Interaction, current: str):
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute("""
            SELECT DISTINCT s.name 
            FROM inventory i
            JOIN shop_items s ON i.item_id = s.id
            WHERE i.user_id = ? AND s.name LIKE ?
        """, (interaction.user.id, f"%{current}%")) as cursor:
            items = await cursor.fetchall()
    
    return [app_commands.Choice(name=item[0], value=item[0]) for item in items[:25]]

class Inventory(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="inventory", description="Посмотреть свой инвентарь")
    async def inventory(self, interaction: discord.Interaction):
        async with aiosqlite.connect(DB_PATH) as db:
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
                desc += f"\n*Используйте `/use` для активации.*"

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
        async with aiosqlite.connect(DB_PATH) as db:
            # 1. Достаем флаг невидимости
            async with db.execute("SELECT is_invisible FROM users WHERE user_id = ?", (interaction.user.id,)) as cursor:
                u_row = await cursor.fetchone()
                is_inv = u_row[0] if u_row else 0

            # 2. Ищем предмет в инвентаре
            async with db.execute("""
                SELECT i.id, s.add_balance, s.message, s.is_key 
                FROM inventory i
                JOIN shop_items s ON i.item_id = s.id
                WHERE i.user_id = ? AND s.name = ?
            """, (interaction.user.id, item_name)) as cursor:
                inv_item = await cursor.fetchone()

            if not inv_item:
                await interaction.response.send_message("❌ У вас нет такого предмета!", ephemeral=True)
                return

            inv_id, add_balance, message, is_key = inv_item

            # Защита от ключей и кейсов
            if is_key:
                await interaction.response.send_message("❌ Это ключ! Его нельзя использовать здесь. Открывайте кейсы через меню `/cases`.", ephemeral=True)
                return
            
            if "Кейс:" in item_name:
                await interaction.response.send_message("❌ Это кейс! Его нельзя использовать здесь. Открывайте кейсы через меню `/cases`.", ephemeral=True)
                return

            # --- ЛОГИКА ЭЛИКСИРА (УМНАЯ ПРОВЕРКА) ---
            if "эликсир" in item_name.lower():
                boost_dur = 3600 # 1 час
                new_boost_until = time.time() + boost_dur
                
                # Ставим бафф (берем максимальное значение, если бафф уже есть)
                await db.execute("UPDATE users SET donate_boost_until = MAX(donate_boost_until, ?) WHERE user_id = ?", (new_boost_until, interaction.user.id))
                
                # Удаляем предмет
                await db.execute("DELETE FROM inventory WHERE id = ?", (inv_id,))
                await db.commit()

                embed = discord.Embed(
                    title="🧪 Эликсир выпит!",
                    description=f"Вы чувствуете невероятный прилив сил.\n"
                                f"Ваш заработок увеличен **(x2.0)** на **1 час**!",
                    color=discord.Color.purple()
                )
                # Отправляем эфемерно, если невидимка
                await interaction.response.send_message(embed=embed, ephemeral=(is_inv == 1))
                return
            # ------------------------------

            # 3. Активация обычного предмета (деньги / текст)
            if add_balance:
                async with db.execute("SELECT balance FROM users WHERE user_id = ?", (interaction.user.id,)) as cursor:
                    row = await cursor.fetchone()
                    curr_bal = row[0] if row else 0
                
                new_bal = curr_bal + add_balance
                await db.execute("UPDATE users SET balance = ? WHERE user_id = ?", (new_bal, interaction.user.id))

            # Удаляем из инвентаря
            await db.execute("DELETE FROM inventory WHERE id = ?", (inv_id,))
            await db.commit()

        embed = discord.Embed(title="✨ Предмет активирован!", color=discord.Color.gold())
        text = f"Вы использовали **{item_name}**."
        if message:
            text += f"\n\n{message}"
        if add_balance:
            text += f"\n\nВаш баланс изменен на **{add_balance:+,}**."
        
        embed.description = text

        is_text_item = (not add_balance) and bool(message and message.strip())
        is_ephemeral = False if is_text_item else (is_inv == 1)

        await interaction.response.send_message(embed=embed, ephemeral=is_ephemeral)

async def setup(bot):
    await bot.add_cog(Inventory(bot))