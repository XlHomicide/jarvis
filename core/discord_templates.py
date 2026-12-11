"""Source templates for generated Discord bots (discord.py 2.x and discord.js v14).

Every feature is a self-contained module that is loaded dynamically, uses a small JSON store for persistence, and
reads the bot token only from the DISCORD_TOKEN environment variable (never from a file). Prefix commands and slash
commands share one implementation (hybrid commands in Python; slash + prefix handlers in JavaScript).
"""

FEATURES = {
    "moderation": "Kick, ban, unban, timeout, clear messages, warnings",
    "admin": "Server info, user info, say, slowmode",
    "tickets": "Private support ticket channels",
    "giveaways": "Timed giveaways with reaction entry",
    "economy": "Balance, daily, work, give, leaderboard",
    "welcome": "Welcome message for new members",
    "logging": "Log deleted/edited messages and joins/leaves",
    "verification": "Button-based role verification",
    "roles": "Add / remove / list roles",
    "custom_commands": "Owner-defined text commands",
    "scheduled": "Recurring scheduled announcements",
}

# ====================================================================== PYTHON
PY_REQUIREMENTS = "discord.py>=2.3,<3\n"

PY_MAIN = '''import asyncio
import json
import logging
import os
import sys

import discord
from discord.ext import commands

CONFIG = json.load(open(os.path.join(os.path.dirname(__file__), "config.json"), encoding="utf-8"))
TOKEN = os.environ.get("DISCORD_TOKEN")
if not TOKEN:
    sys.exit("DISCORD_TOKEN is not set. Start this bot from JARVIS (it supplies the token securely) "
             "or export DISCORD_TOKEN in your shell.")

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
intents = discord.Intents.default()
intents.message_content = True
intents.members = True
bot = commands.Bot(command_prefix=CONFIG.get("prefix", "!"), intents=intents,
                   description=CONFIG.get("description", ""))


@bot.event
async def on_ready():
    synced = await bot.tree.sync()
    logging.info("Logged in as %s (%s); %d slash commands synced", bot.user, bot.user.id, len(synced))


@bot.event
async def on_command_error(ctx, error):
    if isinstance(error, commands.MissingPermissions):
        await ctx.reply("You do not have permission to do that.", ephemeral=True)
    elif isinstance(error, commands.CommandNotFound):
        return
    else:
        logging.exception("Command error", exc_info=error)
        await ctx.reply(f"Error: {error}", ephemeral=True)


async def main():
    async with bot:
        cogs = os.path.join(os.path.dirname(__file__), "cogs")
        for name in sorted(os.listdir(cogs)):
            if name.endswith(".py") and not name.startswith("_"):
                await bot.load_extension(f"cogs.{name[:-3]}")
        await bot.start(TOKEN)


asyncio.run(main())
'''

PY_STORE = '''import json
import os
import threading

_PATH = os.path.join(os.path.dirname(__file__), "data.json")
_LOCK = threading.Lock()


def load() -> dict:
    with _LOCK:
        if not os.path.exists(_PATH):
            return {}
        with open(_PATH, encoding="utf-8") as fh:
            return json.load(fh)


def save(data: dict) -> None:
    with _LOCK:
        tmp = _PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2)
        os.replace(tmp, _PATH)


def section(name: str) -> dict:
    return load().setdefault(name, {})


def update(name: str, fn) -> None:
    data = load()
    fn(data.setdefault(name, {}))
    save(data)
'''

PY_COGS = {}

PY_COGS["core"] = '''import discord
from discord.ext import commands


class Core(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.hybrid_command(description="Check the bot's latency")
    async def ping(self, ctx):
        await ctx.reply(f"Pong! {round(self.bot.latency * 1000)} ms")

    @commands.hybrid_command(description="About this bot")
    async def about(self, ctx):
        e = discord.Embed(title=self.bot.user.name, description=self.bot.description or "A Discord bot.")
        e.add_field(name="Servers", value=str(len(self.bot.guilds)))
        await ctx.reply(embed=e)


async def setup(bot):
    await bot.add_cog(Core(bot))
'''

PY_COGS["moderation"] = '''import datetime

import discord
from discord.ext import commands

import store


class Moderation(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.hybrid_command(description="Kick a member")
    @commands.has_permissions(kick_members=True)
    @commands.guild_only()
    async def kick(self, ctx, member: discord.Member, *, reason: str = "No reason given"):
        await member.kick(reason=f"{ctx.author}: {reason}")
        await ctx.reply(f"Kicked {member} - {reason}")

    @commands.hybrid_command(description="Ban a member")
    @commands.has_permissions(ban_members=True)
    @commands.guild_only()
    async def ban(self, ctx, member: discord.Member, *, reason: str = "No reason given"):
        await member.ban(reason=f"{ctx.author}: {reason}")
        await ctx.reply(f"Banned {member} - {reason}")

    @commands.hybrid_command(description="Unban a user by ID")
    @commands.has_permissions(ban_members=True)
    @commands.guild_only()
    async def unban(self, ctx, user_id: str):
        user = await self.bot.fetch_user(int(user_id))
        await ctx.guild.unban(user)
        await ctx.reply(f"Unbanned {user}")

    @commands.hybrid_command(description="Time a member out for N minutes")
    @commands.has_permissions(moderate_members=True)
    @commands.guild_only()
    async def timeout(self, ctx, member: discord.Member, minutes: int, *, reason: str = "No reason given"):
        await member.timeout(datetime.timedelta(minutes=minutes), reason=f"{ctx.author}: {reason}")
        await ctx.reply(f"Timed out {member} for {minutes} min")

    @commands.hybrid_command(description="Delete the last N messages")
    @commands.has_permissions(manage_messages=True)
    @commands.guild_only()
    async def clear(self, ctx, amount: int):
        await ctx.defer(ephemeral=True)
        deleted = await ctx.channel.purge(limit=max(1, min(amount, 200)))
        await ctx.send(f"Deleted {len(deleted)} messages", ephemeral=True, delete_after=5)

    @commands.hybrid_command(description="Warn a member")
    @commands.has_permissions(moderate_members=True)
    @commands.guild_only()
    async def warn(self, ctx, member: discord.Member, *, reason: str):
        def add(s):
            s.setdefault(str(member.id), []).append({"by": ctx.author.id, "reason": reason})
        store.update("warnings", add)
        await ctx.reply(f"Warned {member}: {reason}")

    @commands.hybrid_command(description="Show a member's warnings")
    @commands.has_permissions(moderate_members=True)
    @commands.guild_only()
    async def warnings(self, ctx, member: discord.Member):
        items = store.section("warnings").get(str(member.id), [])
        if not items:
            return await ctx.reply(f"{member} has no warnings.")
        await ctx.reply("\\n".join(f"{i + 1}. {w['reason']}" for i, w in enumerate(items)))


async def setup(bot):
    await bot.add_cog(Moderation(bot))
'''

PY_COGS["admin"] = '''import discord
from discord.ext import commands


class Admin(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.hybrid_command(description="Information about this server")
    @commands.guild_only()
    async def serverinfo(self, ctx):
        g = ctx.guild
        e = discord.Embed(title=g.name)
        e.add_field(name="Members", value=str(g.member_count))
        e.add_field(name="Channels", value=str(len(g.channels)))
        e.add_field(name="Roles", value=str(len(g.roles)))
        e.add_field(name="Created", value=discord.utils.format_dt(g.created_at, "D"))
        await ctx.reply(embed=e)

    @commands.hybrid_command(description="Information about a member")
    @commands.guild_only()
    async def userinfo(self, ctx, member: discord.Member = None):
        m = member or ctx.author
        e = discord.Embed(title=str(m))
        e.add_field(name="ID", value=str(m.id))
        e.add_field(name="Joined", value=discord.utils.format_dt(m.joined_at, "D") if m.joined_at else "?")
        e.add_field(name="Top role", value=m.top_role.name)
        await ctx.reply(embed=e)

    @commands.hybrid_command(description="Make the bot say something")
    @commands.has_permissions(administrator=True)
    @commands.guild_only()
    async def say(self, ctx, *, text: str):
        await ctx.send(text, allowed_mentions=discord.AllowedMentions.none())
        if ctx.interaction:
            await ctx.interaction.response.send_message("Sent.", ephemeral=True)

    @commands.hybrid_command(description="Set this channel's slowmode in seconds (0 = off)")
    @commands.has_permissions(manage_channels=True)
    @commands.guild_only()
    async def slowmode(self, ctx, seconds: int):
        await ctx.channel.edit(slowmode_delay=max(0, min(seconds, 21600)))
        await ctx.reply(f"Slowmode set to {seconds}s")


async def setup(bot):
    await bot.add_cog(Admin(bot))
'''

PY_COGS["tickets"] = '''import discord
from discord.ext import commands

import store


class Tickets(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.hybrid_group(description="Support tickets", fallback="open")
    @commands.guild_only()
    async def ticket(self, ctx, *, topic: str = "Support"):
        existing = store.section("tickets").get(str(ctx.author.id))
        if existing and ctx.guild.get_channel(existing):
            return await ctx.reply(f"You already have a ticket: <#{existing}>", ephemeral=True)
        overwrites = {
            ctx.guild.default_role: discord.PermissionOverwrite(view_channel=False),
            ctx.author: discord.PermissionOverwrite(view_channel=True, send_messages=True),
            ctx.guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True, manage_channels=True),
        }
        ch = await ctx.guild.create_text_channel(f"ticket-{ctx.author.name}", overwrites=overwrites, topic=topic)
        store.update("tickets", lambda s: s.__setitem__(str(ctx.author.id), ch.id))
        await ch.send(f"{ctx.author.mention} a team member will be with you shortly.\\nTopic: {topic}")
        await ctx.reply(f"Ticket created: {ch.mention}", ephemeral=True)

    @ticket.command(name="close", description="Close this ticket channel")
    @commands.guild_only()
    async def ticket_close(self, ctx):
        tickets = store.section("tickets")
        owner = next((u for u, c in tickets.items() if c == ctx.channel.id), None)
        if owner is None:
            return await ctx.reply("This is not a ticket channel.", ephemeral=True)
        if str(ctx.author.id) != owner and not ctx.author.guild_permissions.manage_channels:
            return await ctx.reply("Only the ticket owner or a moderator can close it.", ephemeral=True)
        store.update("tickets", lambda s: s.pop(owner, None))
        await ctx.reply("Closing ticket...")
        await ctx.channel.delete()


async def setup(bot):
    await bot.add_cog(Tickets(bot))
'''

PY_COGS["giveaways"] = '''import asyncio
import random

import discord
from discord.ext import commands


class Giveaways(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.hybrid_command(description="Start a giveaway: duration in seconds and prize")
    @commands.has_permissions(manage_guild=True)
    @commands.guild_only()
    async def giveaway(self, ctx, seconds: int, *, prize: str):
        seconds = max(10, min(seconds, 7 * 86400))
        msg = await ctx.channel.send(f"GIVEAWAY: **{prize}**\\nReact with \\N{PARTY POPPER} to enter. Ends in {seconds}s.")
        await msg.add_reaction("\\N{PARTY POPPER}")
        await ctx.reply("Giveaway started.", ephemeral=True)
        await asyncio.sleep(seconds)
        msg = await ctx.channel.fetch_message(msg.id)
        reaction = discord.utils.get(msg.reactions, emoji="\\N{PARTY POPPER}")
        users = [u async for u in reaction.users() if not u.bot] if reaction else []
        if not users:
            return await ctx.channel.send(f"No one entered the giveaway for **{prize}**.")
        winner = random.choice(users)
        await ctx.channel.send(f"Congratulations {winner.mention}! You won **{prize}**!")


async def setup(bot):
    await bot.add_cog(Giveaways(bot))
'''

PY_COGS["economy"] = '''import random
import time

import discord
from discord.ext import commands

import store

CURRENCY = "coins"


def _acct(s, uid):
    return s.setdefault(str(uid), {"balance": 0, "last_daily": 0, "last_work": 0})


class Economy(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.hybrid_command(description="Show your balance")
    async def balance(self, ctx, member: discord.Member = None):
        m = member or ctx.author
        bal = _acct(store.section("economy"), m.id)["balance"]
        await ctx.reply(f"{m.display_name} has {bal} {CURRENCY}")

    @commands.hybrid_command(description="Claim your daily reward")
    async def daily(self, ctx):
        result = {}

        def go(s):
            a = _acct(s, ctx.author.id)
            if time.time() - a["last_daily"] < 86400:
                result["wait"] = int(86400 - (time.time() - a["last_daily"]))
                return
            a["balance"] += 100
            a["last_daily"] = time.time()
            result["ok"] = a["balance"]
        store.update("economy", go)
        if "wait" in result:
            h, m = divmod(result["wait"] // 60, 60)
            return await ctx.reply(f"Come back in {h}h {m}m.")
        await ctx.reply(f"You claimed 100 {CURRENCY}. Balance: {result['ok']}")

    @commands.hybrid_command(description="Work for some coins (once an hour)")
    async def work(self, ctx):
        result = {}

        def go(s):
            a = _acct(s, ctx.author.id)
            if time.time() - a["last_work"] < 3600:
                result["wait"] = int(3600 - (time.time() - a["last_work"]))
                return
            earned = random.randint(20, 80)
            a["balance"] += earned
            a["last_work"] = time.time()
            result["earned"] = earned
        store.update("economy", go)
        if "wait" in result:
            return await ctx.reply(f"You are tired. Try again in {result['wait'] // 60} minutes.")
        await ctx.reply(f"You worked and earned {result['earned']} {CURRENCY}.")

    @commands.hybrid_command(description="Give coins to another member")
    @commands.guild_only()
    async def give(self, ctx, member: discord.Member, amount: int):
        if amount <= 0 or member.bot or member.id == ctx.author.id:
            return await ctx.reply("Invalid transfer.")
        result = {}

        def go(s):
            src = _acct(s, ctx.author.id)
            if src["balance"] < amount:
                result["short"] = True
                return
            src["balance"] -= amount
            _acct(s, member.id)["balance"] += amount
        store.update("economy", go)
        await ctx.reply("You do not have enough coins." if result else f"Gave {amount} {CURRENCY} to {member.display_name}.")

    @commands.hybrid_command(description="Richest members")
    async def leaderboard(self, ctx):
        top = sorted(store.section("economy").items(), key=lambda kv: kv[1]["balance"], reverse=True)[:10]
        if not top:
            return await ctx.reply("Nobody has any coins yet.")
        await ctx.reply("\\n".join(f"{i + 1}. <@{uid}> - {a['balance']}" for i, (uid, a) in enumerate(top)),
                        allowed_mentions=discord.AllowedMentions.none())


async def setup(bot):
    await bot.add_cog(Economy(bot))
'''

PY_COGS["welcome"] = '''import discord
from discord.ext import commands

import store


class Welcome(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.hybrid_command(description="Set the welcome channel (and optional message with {user} and {server})")
    @commands.has_permissions(manage_guild=True)
    @commands.guild_only()
    async def setwelcome(self, ctx, channel: discord.TextChannel, *, message: str = "Welcome {user} to {server}!"):
        def go(s):
            s[str(ctx.guild.id)] = {"channel": channel.id, "message": message}
        store.update("welcome", go)
        await ctx.reply(f"Welcome messages will be sent in {channel.mention}.")

    @commands.Cog.listener()
    async def on_member_join(self, member):
        cfg = store.section("welcome").get(str(member.guild.id))
        if not cfg:
            return
        ch = member.guild.get_channel(cfg["channel"])
        if ch:
            await ch.send(cfg["message"].replace("{user}", member.mention).replace("{server}", member.guild.name))


async def setup(bot):
    await bot.add_cog(Welcome(bot))
'''

PY_COGS["logging"] = '''import discord
from discord.ext import commands

import store


class Logging(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    async def _send(self, guild, text):
        cid = store.section("logging").get(str(guild.id))
        ch = guild.get_channel(cid) if cid else None
        if ch:
            await ch.send(text[:1900], allowed_mentions=discord.AllowedMentions.none())

    @commands.hybrid_command(description="Set the log channel")
    @commands.has_permissions(manage_guild=True)
    @commands.guild_only()
    async def setlogchannel(self, ctx, channel: discord.TextChannel):
        store.update("logging", lambda s: s.__setitem__(str(ctx.guild.id), channel.id))
        await ctx.reply(f"Logging to {channel.mention}.")

    @commands.Cog.listener()
    async def on_message_delete(self, m):
        if m.guild and not m.author.bot:
            await self._send(m.guild, f"Message by {m.author} deleted in {m.channel.mention}: {m.content}")

    @commands.Cog.listener()
    async def on_message_edit(self, before, after):
        if after.guild and not after.author.bot and before.content != after.content:
            await self._send(after.guild, f"{after.author} edited a message in {after.channel.mention}:\\nBefore: {before.content}\\nAfter: {after.content}")

    @commands.Cog.listener()
    async def on_member_join(self, member):
        await self._send(member.guild, f"{member} joined.")

    @commands.Cog.listener()
    async def on_member_remove(self, member):
        await self._send(member.guild, f"{member} left.")


async def setup(bot):
    await bot.add_cog(Logging(bot))
'''

PY_COGS["verification"] = '''import discord
from discord.ext import commands

import store


class VerifyView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Verify", style=discord.ButtonStyle.success, custom_id="verify:button")
    async def verify(self, interaction: discord.Interaction, button: discord.ui.Button):
        rid = store.section("verification").get(str(interaction.guild.id))
        role = interaction.guild.get_role(rid) if rid else None
        if not role:
            return await interaction.response.send_message("Verification is not configured.", ephemeral=True)
        try:
            await interaction.user.add_roles(role, reason="Verified via button")
        except discord.Forbidden:
            return await interaction.response.send_message("I cannot assign that role (check my role position).", ephemeral=True)
        await interaction.response.send_message("You are verified!", ephemeral=True)


class Verification(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    async def cog_load(self):
        self.bot.add_view(VerifyView())

    @commands.hybrid_command(description="Post a verification button that grants a role")
    @commands.has_permissions(manage_roles=True)
    @commands.guild_only()
    async def verifypanel(self, ctx, role: discord.Role):
        store.update("verification", lambda s: s.__setitem__(str(ctx.guild.id), role.id))
        await ctx.channel.send(f"Click the button to verify and receive **{role.name}**.", view=VerifyView())
        await ctx.reply("Verification panel posted.", ephemeral=True)


async def setup(bot):
    await bot.add_cog(Verification(bot))
'''

PY_COGS["roles"] = '''import discord
from discord.ext import commands


class Roles(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.hybrid_command(description="Give a role to a member")
    @commands.has_permissions(manage_roles=True)
    @commands.guild_only()
    async def addrole(self, ctx, member: discord.Member, role: discord.Role):
        await member.add_roles(role)
        await ctx.reply(f"Gave {role.name} to {member.display_name}")

    @commands.hybrid_command(description="Remove a role from a member")
    @commands.has_permissions(manage_roles=True)
    @commands.guild_only()
    async def removerole(self, ctx, member: discord.Member, role: discord.Role):
        await member.remove_roles(role)
        await ctx.reply(f"Removed {role.name} from {member.display_name}")

    @commands.hybrid_command(description="List the server's roles")
    @commands.guild_only()
    async def roles(self, ctx):
        await ctx.reply(", ".join(r.name for r in reversed(ctx.guild.roles) if r.name != "@everyone")[:1900] or "No roles.")


async def setup(bot):
    await bot.add_cog(Roles(bot))
'''

PY_COGS["custom_commands"] = '''import discord
from discord.ext import commands

import store


class CustomCommands(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.hybrid_command(description="Create a custom text command")
    @commands.has_permissions(manage_guild=True)
    @commands.guild_only()
    async def addcmd(self, ctx, name: str, *, response: str):
        name = name.lower().lstrip(ctx.prefix or "")
        if self.bot.get_command(name):
            return await ctx.reply("That name is used by a built-in command.")
        store.update("custom", lambda s: s.setdefault(str(ctx.guild.id), {}).__setitem__(name, response))
        await ctx.reply(f"Created `{name}`.")

    @commands.hybrid_command(description="Delete a custom command")
    @commands.has_permissions(manage_guild=True)
    @commands.guild_only()
    async def delcmd(self, ctx, name: str):
        store.update("custom", lambda s: s.setdefault(str(ctx.guild.id), {}).pop(name.lower(), None))
        await ctx.reply(f"Deleted `{name}`.")

    @commands.hybrid_command(description="List custom commands")
    @commands.guild_only()
    async def listcmds(self, ctx):
        cmds = store.section("custom").get(str(ctx.guild.id), {})
        await ctx.reply(", ".join(sorted(cmds)) or "No custom commands.")

    @commands.Cog.listener()
    async def on_message(self, message):
        if message.author.bot or not message.guild:
            return
        prefix = self.bot.command_prefix
        if isinstance(prefix, str) and message.content.startswith(prefix):
            name = message.content[len(prefix):].split(" ", 1)[0].lower()
            resp = store.section("custom").get(str(message.guild.id), {}).get(name)
            if resp:
                await message.channel.send(resp, allowed_mentions=discord.AllowedMentions.none())


async def setup(bot):
    await bot.add_cog(CustomCommands(bot))
'''

PY_COGS["scheduled"] = '''import time

import discord
from discord.ext import commands, tasks

import store


class Scheduled(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.loop.start()

    def cog_unload(self):
        self.loop.cancel()

    @commands.hybrid_command(description="Post a message in a channel every N minutes")
    @commands.has_permissions(manage_guild=True)
    @commands.guild_only()
    async def schedule(self, ctx, channel: discord.TextChannel, minutes: int, *, message: str):
        minutes = max(1, minutes)

        def add(s):
            s.setdefault("jobs", []).append({"channel": channel.id, "every": minutes * 60, "message": message,
                                              "next": time.time() + minutes * 60})
        store.update("scheduled", add)
        await ctx.reply(f"Scheduled in {channel.mention} every {minutes} min.")

    @commands.hybrid_command(description="List scheduled messages")
    @commands.guild_only()
    async def schedules(self, ctx):
        jobs = store.section("scheduled").get("jobs", [])
        await ctx.reply("\\n".join(f"{i}. <#{j['channel']}> every {j['every'] // 60} min: {j['message']}"
                                   for i, j in enumerate(jobs)) or "Nothing scheduled.")

    @commands.hybrid_command(description="Remove a scheduled message by number")
    @commands.has_permissions(manage_guild=True)
    @commands.guild_only()
    async def unschedule(self, ctx, index: int):
        def rm(s):
            jobs = s.setdefault("jobs", [])
            if 0 <= index < len(jobs):
                jobs.pop(index)
        store.update("scheduled", rm)
        await ctx.reply("Removed.")

    @tasks.loop(seconds=20)
    async def loop(self):
        due = []

        def go(s):
            for j in s.get("jobs", []):
                if j["next"] <= time.time():
                    due.append(dict(j))
                    j["next"] = time.time() + j["every"]
        store.update("scheduled", go)
        for j in due:
            ch = self.bot.get_channel(j["channel"])
            if ch:
                await ch.send(j["message"], allowed_mentions=discord.AllowedMentions.none())

    @loop.before_loop
    async def _wait(self):
        await self.bot.wait_until_ready()


async def setup(bot):
    await bot.add_cog(Scheduled(bot))
'''

# ====================================================================== JAVASCRIPT
JS_PACKAGE = '''{
  "name": "%NAME%",
  "version": "1.0.0",
  "description": "%DESCRIPTION%",
  "main": "index.js",
  "scripts": { "start": "node index.js" },
  "dependencies": { "discord.js": "^14.14.1" }
}
'''

JS_INDEX = '''const fs = require("fs");
const path = require("path");
const { Client, GatewayIntentBits, Collection, REST, Routes, Partials } = require("discord.js");

const config = JSON.parse(fs.readFileSync(path.join(__dirname, "config.json"), "utf8"));
const TOKEN = process.env.DISCORD_TOKEN;
if (!TOKEN) {
  console.error("DISCORD_TOKEN is not set. Start this bot from JARVIS (it supplies the token securely) or export DISCORD_TOKEN.");
  process.exit(1);
}

const client = new Client({
  intents: [GatewayIntentBits.Guilds, GatewayIntentBits.GuildMembers, GatewayIntentBits.GuildMessages,
            GatewayIntentBits.MessageContent, GatewayIntentBits.GuildMessageReactions],
  partials: [Partials.Message, Partials.Channel, Partials.Reaction],
});
client.commands = new Collection();
client.listeners = [];
client.timers = [];

for (const file of fs.readdirSync(path.join(__dirname, "features")).filter((f) => f.endsWith(".js"))) {
  const mod = require(path.join(__dirname, "features", file));
  for (const c of mod.commands || []) client.commands.set(c.name, c);
  for (const l of mod.listeners || []) client.on(l.event, (...args) => l.run(client, ...args).catch((e) => console.error(`[${file}] ${l.event}:`, e)));
  if (mod.init) mod.init(client);
}

client.once("clientReady", async () => {
  console.log(`Logged in as ${client.user.tag}`);
  const body = [...client.commands.values()].map((c) => c.data.toJSON());
  await new REST({ version: "10" }).setToken(TOKEN).put(Routes.applicationCommands(client.user.id), { body });
  console.log(`${body.length} slash commands registered`);
});

async function respond(ctx, content) { return ctx.reply(typeof content === "string" ? { content, allowedMentions: { parse: [] } } : content); }

client.on("interactionCreate", async (i) => {
  if (i.isButton()) {
    for (const c of client.commands.values()) if (c.button && (await c.button(i))) return;
    return;
  }
  if (!i.isChatInputCommand()) return;
  const cmd = client.commands.get(i.commandName);
  if (!cmd) return;
  try { await cmd.execute(i, { source: "slash", client }); }
  catch (e) { console.error(e); const m = { content: `Error: ${e.message}`, ephemeral: true }; i.replied || i.deferred ? i.followUp(m) : i.reply(m); }
});

// prefix commands: "!name arg1 arg2" -> same handlers, fed through a small adapter that looks like an interaction
client.on("messageCreate", async (msg) => {
  if (msg.author.bot || !msg.content.startsWith(config.prefix || "!")) return;
  const [name, ...rest] = msg.content.slice((config.prefix || "!").length).trim().split(/\\s+/);
  const cmd = client.commands.get(name.toLowerCase());
  if (!cmd || !cmd.prefix) return;
  try { await cmd.prefix(msg, rest, { client }); }
  catch (e) { console.error(e); msg.reply(`Error: ${e.message}`).catch(() => {}); }
});

client.login(TOKEN);
'''

JS_STORE = '''const fs = require("fs");
const path = require("path");
const FILE = path.join(__dirname, "data.json");
function load() { try { return JSON.parse(fs.readFileSync(FILE, "utf8")); } catch { return {}; } }
function save(d) { const t = FILE + ".tmp"; fs.writeFileSync(t, JSON.stringify(d, null, 2)); fs.renameSync(t, FILE); }
function section(name) { return load()[name] || {}; }
function update(name, fn) { const d = load(); d[name] = d[name] || {}; fn(d[name]); save(d); }
module.exports = { load, save, section, update };
'''

JS_FEATURES = {}

JS_FEATURES["core"] = '''const { SlashCommandBuilder } = require("discord.js");
module.exports = { commands: [
  { name: "ping", data: new SlashCommandBuilder().setName("ping").setDescription("Check the bot's latency"),
    execute: (i, { client }) => i.reply(`Pong! ${client.ws.ping} ms`),
    prefix: (m, a, { client }) => m.reply(`Pong! ${client.ws.ping} ms`) },
  { name: "about", data: new SlashCommandBuilder().setName("about").setDescription("About this bot"),
    execute: (i, { client }) => i.reply(`${client.user.username} - in ${client.guilds.cache.size} servers`),
    prefix: (m, a, { client }) => m.reply(`${client.user.username} - in ${client.guilds.cache.size} servers`) },
] };
'''

JS_FEATURES["moderation"] = '''const { SlashCommandBuilder, PermissionFlagsBits } = require("discord.js");
const store = require("../store");
const P = PermissionFlagsBits;
const reason = (o) => o.getString("reason") || "No reason given";
module.exports = { commands: [
  { name: "kick", data: new SlashCommandBuilder().setName("kick").setDescription("Kick a member").setDefaultMemberPermissions(P.KickMembers).setDMPermission(false)
      .addUserOption((o) => o.setName("member").setDescription("Member").setRequired(true)).addStringOption((o) => o.setName("reason").setDescription("Reason")),
    execute: async (i) => { const m = await i.guild.members.fetch(i.options.getUser("member").id); await m.kick(reason(i.options)); await i.reply(`Kicked ${m.user.tag}`); } },
  { name: "ban", data: new SlashCommandBuilder().setName("ban").setDescription("Ban a member").setDefaultMemberPermissions(P.BanMembers).setDMPermission(false)
      .addUserOption((o) => o.setName("member").setDescription("Member").setRequired(true)).addStringOption((o) => o.setName("reason").setDescription("Reason")),
    execute: async (i) => { const u = i.options.getUser("member"); await i.guild.members.ban(u, { reason: reason(i.options) }); await i.reply(`Banned ${u.tag}`); } },
  { name: "unban", data: new SlashCommandBuilder().setName("unban").setDescription("Unban a user by ID").setDefaultMemberPermissions(P.BanMembers).setDMPermission(false)
      .addStringOption((o) => o.setName("user_id").setDescription("User ID").setRequired(true)),
    execute: async (i) => { await i.guild.members.unban(i.options.getString("user_id")); await i.reply("Unbanned."); } },
  { name: "timeout", data: new SlashCommandBuilder().setName("timeout").setDescription("Time a member out").setDefaultMemberPermissions(P.ModerateMembers).setDMPermission(false)
      .addUserOption((o) => o.setName("member").setDescription("Member").setRequired(true)).addIntegerOption((o) => o.setName("minutes").setDescription("Minutes").setRequired(true).setMinValue(1).setMaxValue(40320)),
    execute: async (i) => { const m = await i.guild.members.fetch(i.options.getUser("member").id); await m.timeout(i.options.getInteger("minutes") * 60000); await i.reply(`Timed out ${m.user.tag}`); } },
  { name: "clear", data: new SlashCommandBuilder().setName("clear").setDescription("Delete the last N messages").setDefaultMemberPermissions(P.ManageMessages).setDMPermission(false)
      .addIntegerOption((o) => o.setName("amount").setDescription("1-100").setRequired(true).setMinValue(1).setMaxValue(100)),
    execute: async (i) => { const d = await i.channel.bulkDelete(i.options.getInteger("amount"), true); await i.reply({ content: `Deleted ${d.size} messages`, ephemeral: true }); } },
  { name: "warn", data: new SlashCommandBuilder().setName("warn").setDescription("Warn a member").setDefaultMemberPermissions(P.ModerateMembers).setDMPermission(false)
      .addUserOption((o) => o.setName("member").setDescription("Member").setRequired(true)).addStringOption((o) => o.setName("reason").setDescription("Reason").setRequired(true)),
    execute: async (i) => { const u = i.options.getUser("member"); store.update("warnings", (s) => { (s[u.id] = s[u.id] || []).push({ by: i.user.id, reason: i.options.getString("reason") }); }); await i.reply(`Warned ${u.tag}`); } },
  { name: "warnings", data: new SlashCommandBuilder().setName("warnings").setDescription("Show a member's warnings").setDefaultMemberPermissions(P.ModerateMembers).setDMPermission(false)
      .addUserOption((o) => o.setName("member").setDescription("Member").setRequired(true)),
    execute: async (i) => { const w = store.section("warnings")[i.options.getUser("member").id] || []; await i.reply(w.length ? w.map((x, n) => `${n + 1}. ${x.reason}`).join("\\n") : "No warnings."); } },
] };
'''

JS_FEATURES["admin"] = '''const { SlashCommandBuilder, PermissionFlagsBits } = require("discord.js");
module.exports = { commands: [
  { name: "serverinfo", data: new SlashCommandBuilder().setName("serverinfo").setDescription("Information about this server").setDMPermission(false),
    execute: (i) => i.reply(`**${i.guild.name}** - ${i.guild.memberCount} members, ${i.guild.channels.cache.size} channels, ${i.guild.roles.cache.size} roles`) },
  { name: "userinfo", data: new SlashCommandBuilder().setName("userinfo").setDescription("Information about a member").setDMPermission(false).addUserOption((o) => o.setName("member").setDescription("Member")),
    execute: async (i) => { const u = i.options.getUser("member") || i.user; const m = await i.guild.members.fetch(u.id); await i.reply(`**${u.tag}** (${u.id}) - joined ${m.joinedAt ? m.joinedAt.toDateString() : "?"}, top role ${m.roles.highest.name}`); } },
  { name: "say", data: new SlashCommandBuilder().setName("say").setDescription("Make the bot say something").setDefaultMemberPermissions(PermissionFlagsBits.Administrator).setDMPermission(false).addStringOption((o) => o.setName("text").setDescription("Text").setRequired(true)),
    execute: async (i) => { await i.channel.send({ content: i.options.getString("text"), allowedMentions: { parse: [] } }); await i.reply({ content: "Sent.", ephemeral: true }); } },
  { name: "slowmode", data: new SlashCommandBuilder().setName("slowmode").setDescription("Set slowmode in seconds (0 = off)").setDefaultMemberPermissions(PermissionFlagsBits.ManageChannels).setDMPermission(false).addIntegerOption((o) => o.setName("seconds").setDescription("Seconds").setRequired(true).setMinValue(0).setMaxValue(21600)),
    execute: async (i) => { await i.channel.setRateLimitPerUser(i.options.getInteger("seconds")); await i.reply("Slowmode updated."); } },
] };
'''

JS_FEATURES["tickets"] = '''const { SlashCommandBuilder, PermissionFlagsBits, ChannelType } = require("discord.js");
const store = require("../store");
module.exports = { commands: [
  { name: "ticket", data: new SlashCommandBuilder().setName("ticket").setDescription("Support tickets").setDMPermission(false)
      .addSubcommand((s) => s.setName("open").setDescription("Open a ticket").addStringOption((o) => o.setName("topic").setDescription("Topic")))
      .addSubcommand((s) => s.setName("close").setDescription("Close this ticket")),
    execute: async (i) => {
      if (i.options.getSubcommand() === "open") {
        const ex = store.section("tickets")[i.user.id];
        if (ex && i.guild.channels.cache.get(ex)) return i.reply({ content: `You already have a ticket: <#${ex}>`, ephemeral: true });
        const ch = await i.guild.channels.create({ name: `ticket-${i.user.username}`, type: ChannelType.GuildText, topic: i.options.getString("topic") || "Support",
          permissionOverwrites: [{ id: i.guild.roles.everyone, deny: [PermissionFlagsBits.ViewChannel] },
            { id: i.user.id, allow: [PermissionFlagsBits.ViewChannel, PermissionFlagsBits.SendMessages] },
            { id: i.client.user.id, allow: [PermissionFlagsBits.ViewChannel, PermissionFlagsBits.SendMessages, PermissionFlagsBits.ManageChannels] }] });
        store.update("tickets", (s) => { s[i.user.id] = ch.id; });
        await ch.send(`${i.user} a team member will be with you shortly.`);
        return i.reply({ content: `Ticket created: ${ch}`, ephemeral: true });
      }
      const t = store.section("tickets"); const owner = Object.keys(t).find((u) => t[u] === i.channelId);
      if (!owner) return i.reply({ content: "This is not a ticket channel.", ephemeral: true });
      if (owner !== i.user.id && !i.memberPermissions.has(PermissionFlagsBits.ManageChannels)) return i.reply({ content: "Only the owner or a moderator can close it.", ephemeral: true });
      store.update("tickets", (s) => { delete s[owner]; });
      await i.reply("Closing ticket..."); await i.channel.delete();
    } },
] };
'''

JS_FEATURES["giveaways"] = '''const { SlashCommandBuilder, PermissionFlagsBits } = require("discord.js");
module.exports = { commands: [
  { name: "giveaway", data: new SlashCommandBuilder().setName("giveaway").setDescription("Start a giveaway").setDefaultMemberPermissions(PermissionFlagsBits.ManageGuild).setDMPermission(false)
      .addIntegerOption((o) => o.setName("seconds").setDescription("Duration").setRequired(true).setMinValue(10).setMaxValue(604800))
      .addStringOption((o) => o.setName("prize").setDescription("Prize").setRequired(true)),
    execute: async (i) => {
      const secs = i.options.getInteger("seconds"), prize = i.options.getString("prize");
      const msg = await i.channel.send(`GIVEAWAY: **${prize}**\\nReact with \\u{1F389} to enter. Ends in ${secs}s.`);
      await msg.react("\\u{1F389}");
      await i.reply({ content: "Giveaway started.", ephemeral: true });
      setTimeout(async () => {
        const fresh = await i.channel.messages.fetch(msg.id);
        const users = (await fresh.reactions.cache.get("\\u{1F389}")?.users.fetch())?.filter((u) => !u.bot);
        if (!users || !users.size) return i.channel.send(`No one entered the giveaway for **${prize}**.`);
        const w = users.random(); i.channel.send(`Congratulations ${w}! You won **${prize}**!`);
      }, secs * 1000);
    } },
] };
'''

JS_FEATURES["economy"] = '''const { SlashCommandBuilder } = require("discord.js");
const store = require("../store");
const acct = (s, id) => (s[id] = s[id] || { balance: 0, lastDaily: 0, lastWork: 0 });
module.exports = { commands: [
  { name: "balance", data: new SlashCommandBuilder().setName("balance").setDescription("Show a balance").addUserOption((o) => o.setName("member").setDescription("Member")),
    execute: (i) => { const u = i.options.getUser("member") || i.user; const s = store.load().economy || {}; return i.reply(`${u.username} has ${(s[u.id] || { balance: 0 }).balance} coins`); } },
  { name: "daily", data: new SlashCommandBuilder().setName("daily").setDescription("Claim your daily reward"),
    execute: async (i) => { let msg; store.update("economy", (s) => { const a = acct(s, i.user.id); const left = 86400000 - (Date.now() - a.lastDaily);
        if (left > 0) { msg = `Come back in ${Math.floor(left / 3600000)}h ${Math.floor((left % 3600000) / 60000)}m.`; return; }
        a.balance += 100; a.lastDaily = Date.now(); msg = `You claimed 100 coins. Balance: ${a.balance}`; }); await i.reply(msg); } },
  { name: "work", data: new SlashCommandBuilder().setName("work").setDescription("Work for coins (hourly)"),
    execute: async (i) => { let msg; store.update("economy", (s) => { const a = acct(s, i.user.id); const left = 3600000 - (Date.now() - a.lastWork);
        if (left > 0) { msg = `You are tired. Try again in ${Math.ceil(left / 60000)} minutes.`; return; }
        const e = 20 + Math.floor(Math.random() * 61); a.balance += e; a.lastWork = Date.now(); msg = `You worked and earned ${e} coins.`; }); await i.reply(msg); } },
  { name: "give", data: new SlashCommandBuilder().setName("give").setDescription("Give coins").setDMPermission(false)
      .addUserOption((o) => o.setName("member").setDescription("Member").setRequired(true)).addIntegerOption((o) => o.setName("amount").setDescription("Amount").setRequired(true).setMinValue(1)),
    execute: async (i) => { const u = i.options.getUser("member"), n = i.options.getInteger("amount"); let msg = `Gave ${n} coins to ${u.username}.`;
      if (u.bot || u.id === i.user.id) return i.reply("Invalid transfer.");
      store.update("economy", (s) => { const src = acct(s, i.user.id); if (src.balance < n) { msg = "You do not have enough coins."; return; } src.balance -= n; acct(s, u.id).balance += n; }); await i.reply(msg); } },
  { name: "leaderboard", data: new SlashCommandBuilder().setName("leaderboard").setDescription("Richest members"),
    execute: (i) => { const top = Object.entries(store.load().economy || {}).sort((a, b) => b[1].balance - a[1].balance).slice(0, 10);
      return i.reply({ content: top.length ? top.map(([id, a], n) => `${n + 1}. <@${id}> - ${a.balance}`).join("\\n") : "Nobody has any coins yet.", allowedMentions: { parse: [] } }); } },
] };
'''

JS_FEATURES["welcome"] = '''const { SlashCommandBuilder, PermissionFlagsBits, ChannelType } = require("discord.js");
const store = require("../store");
module.exports = {
  commands: [{ name: "setwelcome", data: new SlashCommandBuilder().setName("setwelcome").setDescription("Set the welcome channel").setDefaultMemberPermissions(PermissionFlagsBits.ManageGuild).setDMPermission(false)
      .addChannelOption((o) => o.setName("channel").setDescription("Channel").addChannelTypes(ChannelType.GuildText).setRequired(true))
      .addStringOption((o) => o.setName("message").setDescription("Use {user} and {server}")),
    execute: async (i) => { const ch = i.options.getChannel("channel"); store.update("welcome", (s) => { s[i.guildId] = { channel: ch.id, message: i.options.getString("message") || "Welcome {user} to {server}!" }; }); await i.reply(`Welcome messages will be sent in ${ch}.`); } }],
  listeners: [{ event: "guildMemberAdd", run: async (client, member) => { const c = store.section("welcome")[member.guild.id]; if (!c) return;
    const ch = member.guild.channels.cache.get(c.channel); if (ch) await ch.send(c.message.replace("{user}", `${member}`).replace("{server}", member.guild.name)); } }],
};
'''

JS_FEATURES["logging"] = '''const { SlashCommandBuilder, PermissionFlagsBits, ChannelType } = require("discord.js");
const store = require("../store");
const send = async (guild, text) => { const id = store.section("logging")[guild.id]; const ch = id && guild.channels.cache.get(id); if (ch) await ch.send({ content: text.slice(0, 1900), allowedMentions: { parse: [] } }); };
module.exports = {
  commands: [{ name: "setlogchannel", data: new SlashCommandBuilder().setName("setlogchannel").setDescription("Set the log channel").setDefaultMemberPermissions(PermissionFlagsBits.ManageGuild).setDMPermission(false)
      .addChannelOption((o) => o.setName("channel").setDescription("Channel").addChannelTypes(ChannelType.GuildText).setRequired(true)),
    execute: async (i) => { const ch = i.options.getChannel("channel"); store.update("logging", (s) => { s[i.guildId] = ch.id; }); await i.reply(`Logging to ${ch}.`); } }],
  listeners: [
    { event: "messageDelete", run: async (c, m) => { if (m.guild && m.author && !m.author.bot) await send(m.guild, `Message by ${m.author.tag} deleted in ${m.channel}: ${m.content}`); } },
    { event: "messageUpdate", run: async (c, a, b) => { if (b.guild && b.author && !b.author.bot && a.content !== b.content) await send(b.guild, `${b.author.tag} edited a message in ${b.channel}:\\nBefore: ${a.content}\\nAfter: ${b.content}`); } },
    { event: "guildMemberAdd", run: async (c, m) => send(m.guild, `${m.user.tag} joined.`) },
    { event: "guildMemberRemove", run: async (c, m) => send(m.guild, `${m.user.tag} left.`) },
  ],
};
'''

JS_FEATURES["verification"] = '''const { SlashCommandBuilder, PermissionFlagsBits, ActionRowBuilder, ButtonBuilder, ButtonStyle } = require("discord.js");
const store = require("../store");
module.exports = { commands: [
  { name: "verifypanel", data: new SlashCommandBuilder().setName("verifypanel").setDescription("Post a verification button that grants a role").setDefaultMemberPermissions(PermissionFlagsBits.ManageRoles).setDMPermission(false)
      .addRoleOption((o) => o.setName("role").setDescription("Role to grant").setRequired(true)),
    execute: async (i) => { const role = i.options.getRole("role"); store.update("verification", (s) => { s[i.guildId] = role.id; });
      const row = new ActionRowBuilder().addComponents(new ButtonBuilder().setCustomId("verify:button").setLabel("Verify").setStyle(ButtonStyle.Success));
      await i.channel.send({ content: `Click the button to verify and receive **${role.name}**.`, components: [row] }); await i.reply({ content: "Verification panel posted.", ephemeral: true }); },
    button: async (i) => { if (i.customId !== "verify:button") return false;
      const rid = store.section("verification")[i.guildId]; const role = rid && i.guild.roles.cache.get(rid);
      if (!role) { await i.reply({ content: "Verification is not configured.", ephemeral: true }); return true; }
      try { await i.member.roles.add(role); await i.reply({ content: "You are verified!", ephemeral: true }); }
      catch { await i.reply({ content: "I cannot assign that role (check my role position).", ephemeral: true }); }
      return true; } },
] };
'''

JS_FEATURES["roles"] = '''const { SlashCommandBuilder, PermissionFlagsBits } = require("discord.js");
const P = PermissionFlagsBits.ManageRoles;
module.exports = { commands: [
  { name: "addrole", data: new SlashCommandBuilder().setName("addrole").setDescription("Give a role to a member").setDefaultMemberPermissions(P).setDMPermission(false)
      .addUserOption((o) => o.setName("member").setDescription("Member").setRequired(true)).addRoleOption((o) => o.setName("role").setDescription("Role").setRequired(true)),
    execute: async (i) => { const m = await i.guild.members.fetch(i.options.getUser("member").id); await m.roles.add(i.options.getRole("role")); await i.reply("Done."); } },
  { name: "removerole", data: new SlashCommandBuilder().setName("removerole").setDescription("Remove a role from a member").setDefaultMemberPermissions(P).setDMPermission(false)
      .addUserOption((o) => o.setName("member").setDescription("Member").setRequired(true)).addRoleOption((o) => o.setName("role").setDescription("Role").setRequired(true)),
    execute: async (i) => { const m = await i.guild.members.fetch(i.options.getUser("member").id); await m.roles.remove(i.options.getRole("role")); await i.reply("Done."); } },
  { name: "roles", data: new SlashCommandBuilder().setName("roles").setDescription("List the server's roles").setDMPermission(false),
    execute: (i) => i.reply(i.guild.roles.cache.filter((r) => r.name !== "@everyone").map((r) => r.name).join(", ").slice(0, 1900) || "No roles.") },
] };
'''

JS_FEATURES["custom_commands"] = '''const { SlashCommandBuilder, PermissionFlagsBits } = require("discord.js");
const store = require("../store");
const M = PermissionFlagsBits.ManageGuild;
module.exports = {
  commands: [
    { name: "addcmd", data: new SlashCommandBuilder().setName("addcmd").setDescription("Create a custom text command").setDefaultMemberPermissions(M).setDMPermission(false)
        .addStringOption((o) => o.setName("name").setDescription("Name").setRequired(true)).addStringOption((o) => o.setName("response").setDescription("Response").setRequired(true)),
      execute: async (i) => { const n = i.options.getString("name").toLowerCase(); if (i.client.commands.has(n)) return i.reply("That name is used by a built-in command.");
        store.update("custom", (s) => { (s[i.guildId] = s[i.guildId] || {})[n] = i.options.getString("response"); }); await i.reply(`Created \\`${n}\\`.`); } },
    { name: "delcmd", data: new SlashCommandBuilder().setName("delcmd").setDescription("Delete a custom command").setDefaultMemberPermissions(M).setDMPermission(false).addStringOption((o) => o.setName("name").setDescription("Name").setRequired(true)),
      execute: async (i) => { store.update("custom", (s) => { delete (s[i.guildId] || {})[i.options.getString("name").toLowerCase()]; }); await i.reply("Deleted."); } },
    { name: "listcmds", data: new SlashCommandBuilder().setName("listcmds").setDescription("List custom commands").setDMPermission(false),
      execute: (i) => i.reply(Object.keys(store.section("custom")[i.guildId] || {}).sort().join(", ") || "No custom commands.") },
  ],
  listeners: [{ event: "messageCreate", run: async (client, msg) => {
    const cfg = JSON.parse(require("fs").readFileSync(require("path").join(__dirname, "..", "config.json"), "utf8")); const p = cfg.prefix || "!";
    if (msg.author.bot || !msg.guild || !msg.content.startsWith(p)) return;
    const r = (store.section("custom")[msg.guild.id] || {})[msg.content.slice(p.length).split(/\\s+/)[0].toLowerCase()];
    if (r) await msg.channel.send({ content: r, allowedMentions: { parse: [] } }); } }],
};
'''

JS_FEATURES["scheduled"] = '''const { SlashCommandBuilder, PermissionFlagsBits, ChannelType } = require("discord.js");
const store = require("../store");
const M = PermissionFlagsBits.ManageGuild;
module.exports = {
  commands: [
    { name: "schedule", data: new SlashCommandBuilder().setName("schedule").setDescription("Post a message every N minutes").setDefaultMemberPermissions(M).setDMPermission(false)
        .addChannelOption((o) => o.setName("channel").setDescription("Channel").addChannelTypes(ChannelType.GuildText).setRequired(true))
        .addIntegerOption((o) => o.setName("minutes").setDescription("Every N minutes").setRequired(true).setMinValue(1))
        .addStringOption((o) => o.setName("message").setDescription("Message").setRequired(true)),
      execute: async (i) => { const mins = i.options.getInteger("minutes");
        store.update("scheduled", (s) => { (s.jobs = s.jobs || []).push({ channel: i.options.getChannel("channel").id, every: mins * 60, message: i.options.getString("message"), next: Date.now() / 1000 + mins * 60 }); });
        await i.reply(`Scheduled every ${mins} min.`); } },
    { name: "schedules", data: new SlashCommandBuilder().setName("schedules").setDescription("List scheduled messages").setDMPermission(false),
      execute: (i) => i.reply({ content: (store.section("scheduled").jobs || []).map((j, n) => `${n}. <#${j.channel}> every ${j.every / 60} min: ${j.message}`).join("\\n") || "Nothing scheduled.", allowedMentions: { parse: [] } }) },
    { name: "unschedule", data: new SlashCommandBuilder().setName("unschedule").setDescription("Remove a scheduled message").setDefaultMemberPermissions(M).setDMPermission(false).addIntegerOption((o) => o.setName("index").setDescription("Number").setRequired(true).setMinValue(0)),
      execute: async (i) => { store.update("scheduled", (s) => { (s.jobs = s.jobs || []).splice(i.options.getInteger("index"), 1); }); await i.reply("Removed."); } },
  ],
  init: (client) => { setInterval(() => { const due = [];
      store.update("scheduled", (s) => { for (const j of s.jobs || []) if (j.next <= Date.now() / 1000) { due.push({ ...j }); j.next = Date.now() / 1000 + j.every; } });
      for (const j of due) client.channels.cache.get(j.channel)?.send({ content: j.message, allowedMentions: { parse: [] } }).catch(() => {}); }, 20000); },
};
'''
