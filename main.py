import asyncio
import re
import sqlite3
import discord
import logging
import os
import webserver
from datetime import datetime, timedelta, timezone
from discord.ext import commands
from dotenv import load_dotenv

# --- 1. SETUP & SECURITY ---
load_dotenv()
webserver.keep_alive()
token = os.getenv("DISCORD_TOKEN")

# Logging helps you see what's happening in discord.log
handler = logging.FileHandler(filename='discord.log', encoding='utf-8', mode='w')

intents = discord.Intents.default()
intents.message_content = True  # To read times like 16:54
intents.members = True  # To find users by name for !remov and !tz

bot = commands.Bot(command_prefix='!', intents=intents)

# --- 2. DATABASE (SQLite) ---
conn = sqlite3.connect('bot_data.db')
cursor = conn.cursor()
cursor.execute('''
    CREATE TABLE IF NOT EXISTS user_timezones (
        user_id INTEGER PRIMARY KEY,
        utc_offset TEXT
    )
''')
conn.commit()


# --- 3. COMMAND: !UTC (Register Timezone) ---
@bot.command(name="utc")
async def set_utc(ctx, offset: str):
    # Ensure it starts with + or -
    if not offset.startswith(('+', '-')):
        if offset.replace('.', '', 1).isdigit():
            offset = f"+{offset}"
        else:
            await ctx.send("❌ Use a number like `+3` or `-5.5`.")
            return

    try:
        val = float(offset)
        # Rule: Only solid numbers or .5 decimals allowed
        if not (val * 2).is_integer():
            await ctx.send("❌ Timezones must be whole numbers (e.g. `+5`) or half-hours (e.g. `+5.5`).")
            return
        # Boundary Check: Earth's real limits
        if val < -12 or val > 14:
            await ctx.send("❌ Nice try! Please use a real timezone between -12 and +14.")
            return
    except ValueError:
        await ctx.send("❌ That's not a valid number.")
        return

    user_id = ctx.author.id
    cursor.execute('''
        INSERT INTO user_timezones (user_id, utc_offset) 
        VALUES (?, ?) 
        ON CONFLICT(user_id) DO UPDATE SET utc_offset = excluded.utc_offset
    ''', (user_id, offset))
    conn.commit()
    await ctx.send(f"✅ Got it, {ctx.author.mention}! Registered as UTC {offset}.")


# --- 4. THE AUTOMATED TIME CONVERTER (Tupperbox & Multi-Color List Ready) ---
@bot.event
async def on_message(message):
    # Track non-bot users to help identify Tupper owners
    if not message.author.bot:
        cursor.execute('SELECT utc_offset FROM user_timezones WHERE user_id = ?', (message.author.id,))
        result = cursor.fetchone()
        if result:
            if not hasattr(bot, 'recent_users'):
                bot.recent_users = {}
            bot.recent_users[message.channel.id] = {
                "offset": float(result[0]),
                "timestamp": discord.utils.utcnow()
            }

    # Ignore standard bots, allow Webhooks (Tuppers)
    if message.author.bot and not message.webhook_id:
        return

    # Look for HH:MM format
    time_matches = re.findall(r'\b([01]?[0-9]|2[0-3]):([0-5][0-9])\b', message.content)

    if time_matches:
        offset_hours = None
        if not message.author.bot:
            cursor.execute('SELECT utc_offset FROM user_timezones WHERE user_id = ?', (message.author.id,))
            result = cursor.fetchone()
            if result: offset_hours = float(result[0])
        elif message.webhook_id:
            recent = getattr(bot, 'recent_users', {}).get(message.channel.id)
            if recent and (discord.utils.utcnow() - recent['timestamp']).total_seconds() < 5:
                offset_hours = recent['offset']

        if offset_hours is not None:
            # Tupperbox delay logic
            if not message.author.bot:
                await asyncio.sleep(1.2)
                try:
                    await message.channel.fetch_message(message.id)
                except discord.NotFound:
                    return  # Tupperbox already replaced it

            new_content = message.content
            now_utc = datetime.now(timezone.utc)

            for hour_str, minute_str in time_matches:
                user_time = now_utc.replace(hour=int(hour_str), minute=int(minute_str), second=0, microsecond=0)
                actual_utc_time = user_time - timedelta(hours=offset_hours)
                unix_ts = int(actual_utc_time.timestamp())
                new_content = new_content.replace(f"{hour_str}:{minute_str}", f"<t:{unix_ts}:t>")

            # Send replacement via Webhook
            webhooks = await message.channel.webhooks()
            webhook = discord.utils.get(webhooks, name="ChronoConverter")
            if not webhook:
                webhook = await message.channel.create_webhook(name="ChronoConverter")

            await webhook.send(
                content=new_content,
                username=message.author.display_name,
                avatar_url=message.author.display_avatar.url
            )
            try:
                await message.delete()
            except:
                pass

    await bot.process_commands(message)


# --- 5. COMMAND: !TZ (3-in-1 Roster & Reactions) ---
@bot.command(name="tz")
async def check_tz(ctx, *, arg: str = None):
    # SCENARIO A: Pinged a user -> React with emojis
    if ctx.message.mentions:
        target = ctx.message.mentions[0]
        cursor.execute('SELECT utc_offset FROM user_timezones WHERE user_id = ?', (target.id,))
        result = cursor.fetchone()
        if not result:
            await ctx.send(f"❌ {target.display_name} hasn't registered yet.")
            return

        offset = result[0]
        emojis = ['➕'] if not offset.startswith('-') else ['➖']
        num_part = offset.lstrip('+-')

        if num_part == '10':
            emojis.append('🔟')
        elif num_part == '11':
            e11 = discord.utils.get(ctx.guild.emojis, name="eleven")
            emojis.append(e11 if e11 else '❓')
        else:
            n_map = {'0': '0️⃣', '1': '1️⃣', '2': '2️⃣', '3': '3️⃣', '4': '4️⃣', '5': '5️⃣', '6': '6️⃣', '7': '7️⃣',
                     '8': '8️⃣', '9': '9️⃣', '.': '⏺️'}
            for char in num_part: emojis.append(n_map.get(char, ''))

        for e in emojis:
            try:
                await ctx.message.add_reaction(e)
            except:
                pass
        return

    # SCENARIO B: Show Full Roster with Rainbow ANSI
    if arg is None:
        cursor.execute('SELECT user_id, utc_offset FROM user_timezones')
        data = cursor.fetchall()
        if not data:
            await ctx.send("Database is empty!")
            return

        groups = {}
        for uid, off in data:
            mem = ctx.guild.get_member(uid)
            if mem:
                if off not in groups: groups[off] = []
                groups[off].append(mem.display_name)

        # Colors: Red, Orange(Yellowish), Green, Cyan, Blue, Pink, White
        ansi_colors = ["[0;31m", "[0;33m", "[0;32m", "[0;36m", "[0;34m", "[0;35m", "[0;37m"]
        sorted_keys = sorted(groups.keys(), key=lambda x: float(x))

        msg = "```ansi\n[1;37m🌍 Chrono-Bot Timezone Roster[0m\n"
        idx = 0
        for off in sorted_keys:
            colored_names = []
            for n in groups[off]:
                colored_names.append(f"{ansi_colors[idx % 7]}{n}[0m")
                idx += 1
            msg += f"[1;30mUTC {off}:[0m {', '.join(colored_names)}\n"
        msg += "```"
        await ctx.send(msg)
        return

    # SCENARIO C: Specific Offset (!tz +3)
    cursor.execute('SELECT user_id FROM user_timezones WHERE utc_offset = ?', (arg,))
    res = cursor.fetchall()
    if not res:
        await ctx.send(f"No one in UTC {arg}.")
    else:
        names = [ctx.guild.get_member(r[0]).display_name for r in res if ctx.guild.get_member(r[0])]
        await ctx.send(f"**Users in UTC {arg}:**\n" + "\n".join([f"• {n}" for n in names]))


# --- 6. COMMAND: !REMOV (Admin Tool) ---
@bot.command(name="remov")
async def remove_tz(ctx, *, member: discord.Member):
    cursor.execute('DELETE FROM user_timezones WHERE user_id = ?', (member.id,))
    if cursor.rowcount > 0:
        conn.commit()
        await ctx.send(f"🗑️ Removed {member.display_name} from the database.")
    else:
        await ctx.send("User wasn't registered.")


# --- 7. RUN ---
@bot.event
async def on_ready():
    print(f'Logged in as {bot.user} (2026 Edition)')


if __name__ == "__main__":
    bot.run(token, log_handler=handler)