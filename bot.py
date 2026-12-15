import io
import hmac
import json
import logging
import os
import random
import ssl
import time
from datetime import datetime, timezone

import discord
from aiohttp import web
from discord import app_commands
from discord.ext import commands, tasks
from dotenv import load_dotenv

load_dotenv()

import database
from giveaway_utils import parse_duration


logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger("giveaway-bot")


def required_int(name: str) -> int:
    value = os.getenv(name, "").strip()
    if not value.isdecimal():
        raise RuntimeError(f"{name} must be configured as a numeric Discord ID")
    return int(value)


TOKEN = os.getenv("DISCORD_TOKEN", "").strip()
if not TOKEN:
    raise RuntimeError("DISCORD_TOKEN is required")
MANAGER_ID = required_int("giveaway_manager_id")
GIVEAWAY_CHANNEL_ID = required_int("giveaway_channel_id")
LOG_CHANNEL_ID = required_int("giveaway_log_channel_id")
GUILD_ID = required_int("DISCORD_GUILD_ID")
PING_ID = os.getenv("giveaway_ping_id", "").strip()
if PING_ID and not PING_ID.isdecimal():
    raise RuntimeError("giveaway_ping_id must be a numeric Discord role or user ID")
API_TOKEN = os.getenv("BOT_API_TOKEN", "").strip()
if len(API_TOKEN) < 32:
    raise RuntimeError("BOT_API_TOKEN must contain at least 32 characters")


def make_embed(row: dict, ended: bool = False) -> discord.Embed:
    end_time = int(row["ends_at"])
    embed = discord.Embed(
        title=f"🎉 {row['prize']}",
        description="Klick auf 🎉 um beizutreten!",
        color=discord.Color.gold() if not ended else discord.Color.dark_grey(),
        timestamp=datetime.fromtimestamp(end_time, tz=timezone.utc),
    )
    embed.add_field(name="Gewinner", value=str(row["winner_count"]), inline=True)
    embed.add_field(name="Veranstaltet von", value=f"<@{row['creator_id']}>", inline=True)
    embed.add_field(
        name="Endet" if not ended else "Beendet",
        value=f"<t:{end_time}:R> (<t:{end_time}:f>)",
        inline=False,
    )
    if ended:
        winners = json.loads(row["winners_json"])
        embed.add_field(
            name="Ausgeloste Gewinner",
            value=", ".join(f"<@{user_id}>" for user_id in winners) if winners else "Keine Teilnehmer",
            inline=False,
        )
    embed.set_footer(text=f"Giveaway #{row['id']}")
    return embed


class GiveawayView(discord.ui.View):
    def __init__(self, giveaway_id: int, disabled: bool = False):
        super().__init__(timeout=None)
        self.giveaway_id = giveaway_id
        self.join_button.disabled = disabled
        self.list_button.disabled = disabled
        self.join_button.custom_id = f"giveaway:join:{giveaway_id}"
        self.list_button.custom_id = f"giveaway:list:{giveaway_id}"

    @discord.ui.button(label="🎉 Teilnehmen", style=discord.ButtonStyle.success)
    async def join_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not isinstance(interaction.user, discord.User) or interaction.user.bot:
            await interaction.response.send_message(
                "Bots können nicht an Giveaways teilnehmen.", ephemeral=True
            )
            return
        row = database.get_giveaway(self.giveaway_id)
        if not row or row["status"] != "active" or row["ends_at"] <= int(time.time()):
            await interaction.response.send_message("Dieses Giveaway ist bereits beendet.", ephemeral=True)
            return
        if database.add_entry(self.giveaway_id, interaction.user.id):
            message = "Du nimmst jetzt teil! 🎉"
        else:
            database.remove_entry(self.giveaway_id, interaction.user.id)
            message = "Du bist nicht mehr dabei."
        await interaction.response.send_message(message, ephemeral=True)

    @discord.ui.button(label="Teilnehmerliste", style=discord.ButtonStyle.secondary)
    async def list_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        row = database.get_giveaway(self.giveaway_id)
        if not row:
            await interaction.response.send_message("Giveaway nicht gefunden.", ephemeral=True)
            return
        ids = database.entry_ids(self.giveaway_id)
        shown = ids[:50]
        content = "\n".join(f"• <@{user_id}>" for user_id in shown) or "Noch keine Teilnehmer."
        if len(ids) > len(shown):
            content += f"\n… und {len(ids) - len(shown)} weitere."
        embed = discord.Embed(
            title=f"Teilnehmerliste — {row['prize']}",
            description=content,
            color=discord.Color.blurple(),
        )
        embed.set_footer(text=f"{len(ids)} Teilnehmer")
        await interaction.response.send_message(embed=embed, ephemeral=True)


class GiveawayBot(commands.Bot):
    async def setup_hook(self):
        database.initialize()
        for row in database.active_giveaways():
            if row["message_id"]:
                self.add_view(GiveawayView(row["id"]), message_id=row["message_id"])
        await self.tree.sync()
        finish_expired_giveaways.start()
        api = web.Application(middlewares=[dashboard_api_auth], client_max_size=16 * 1024)
        api.router.add_get("/api/giveaways", api_list_giveaways)
        api.router.add_get("/api/metrics", api_metrics)
        api.router.add_post("/api/giveaways", api_create_giveaway)
        api.router.add_post("/api/giveaways/{giveaway_id:\\d+}/end", api_end_giveaway)
        self.api_runner = web.AppRunner(api)
        await self.api_runner.setup()
        api_host = os.getenv("BOT_API_HOST", "127.0.0.1")
        cert_path = os.getenv("BOT_API_TLS_CERT", "").strip()
        key_path = os.getenv("BOT_API_TLS_KEY", "").strip()
        if bool(cert_path) != bool(key_path):
            raise RuntimeError("BOT_API_TLS_CERT and BOT_API_TLS_KEY must be configured together")
        tls_context = None
        if cert_path and key_path:
            tls_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            tls_context.load_cert_chain(cert_path, key_path)
        elif api_host not in {"127.0.0.1", "::1", "localhost"}:
            raise RuntimeError("A TLS certificate is required when BOT_API_HOST is not loopback")
        self.api_site = web.TCPSite(
            self.api_runner,
            api_host,
            int(os.getenv("BOT_API_PORT", "8090")),
            ssl_context=tls_context,
        )
        await self.api_site.start()
        logger.info("Dashboard API listening on %s:%s", api_host, os.getenv("BOT_API_PORT", "8090"))

    async def close(self):
        if getattr(self, "api_runner", None):
            await self.api_runner.cleanup()
        await super().close()


intents = discord.Intents.default()
bot = GiveawayBot(command_prefix="!", intents=intents)


@web.middleware
async def dashboard_api_auth(request: web.Request, handler):
    supplied = request.headers.get("Authorization", "")
    if not hmac.compare_digest(supplied, f"Bearer {API_TOKEN}"):
        raise web.HTTPUnauthorized(text="Authentication required")
    return await handler(request)


async def api_list_giveaways(request: web.Request):
    return web.json_response([dict(row) for row in database.list_giveaways()])


async def api_metrics(request: web.Request):
    return web.json_response(database.metrics())


async def api_create_giveaway(request: web.Request):
    try:
        payload = await request.json()
        if not isinstance(payload, dict):
            raise ValueError("JSON object required")
        prize = payload["prize"]
        winner_count = payload["winner_count"]
        duration_seconds = payload["duration_seconds"]
    except (KeyError, TypeError, ValueError):
        raise web.HTTPBadRequest(text="Invalid giveaway data")
    if (
        not isinstance(prize, str)
        or not prize.strip()
        or len(prize.strip()) > 200
        or isinstance(winner_count, bool)
        or not isinstance(winner_count, int)
        or isinstance(duration_seconds, bool)
        or not isinstance(duration_seconds, int)
        or not 1 <= winner_count <= 20
        or not 60 <= duration_seconds <= 365 * 86400
    ):
        raise web.HTTPBadRequest(text="Invalid giveaway data")
    if not bot.is_ready():
        raise web.HTTPServiceUnavailable(text="Discord bot is not ready")
    guild = bot.get_guild(GUILD_ID)
    if guild is None:
        raise web.HTTPServiceUnavailable(text="Bot is not connected to the configured server")
    try:
        giveaway_id = await post_giveaway(
            guild, prize.strip(), winner_count, duration_seconds, MANAGER_ID
        )
    except Exception:
        logger.exception("Dashboard API could not create giveaway")
        raise web.HTTPBadGateway(text="Could not post giveaway")
    return web.json_response({"id": giveaway_id}, status=201)


async def api_end_giveaway(request: web.Request):
    giveaway_id = int(request.match_info["giveaway_id"])
    if not bot.is_ready():
        raise web.HTTPServiceUnavailable(text="Discord bot is not ready")
    try:
        ended = await end_giveaway(giveaway_id)
    except Exception:
        logger.exception("Dashboard API could not end giveaway %s", giveaway_id)
        raise web.HTTPBadGateway(text="Could not end giveaway")
    if not ended:
        raise web.HTTPNotFound(text="Active giveaway not found")
    return web.json_response({"id": giveaway_id, "status": "ended"})


def can_manage(interaction: discord.Interaction) -> bool:
    if interaction.user.id == MANAGER_ID:
        return True
    return isinstance(interaction.user, discord.Member) and interaction.user.guild_permissions.administrator


async def in_giveaway_channel(interaction: discord.Interaction) -> bool:
    if interaction.channel_id != GIVEAWAY_CHANNEL_ID:
        await interaction.response.send_message(
            f"Giveaways können nur in <#{GIVEAWAY_CHANNEL_ID}> erstellt werden.",
            ephemeral=True,
        )
        return False
    return True


async def post_giveaway(
    guild: discord.Guild, prize: str, winner_count: int, duration_seconds: int, creator_id: int
) -> int:
    channel = guild.get_channel(GIVEAWAY_CHANNEL_ID)
    if not isinstance(channel, discord.TextChannel):
        raise RuntimeError("Der konfigurierte giveaway_channel_id ist kein Textkanal dieses Servers.")
    giveaway_id = database.create_giveaway(
        guild.id, channel.id, prize, winner_count, creator_id, int(time.time()) + duration_seconds
    )
    row = database.get_giveaway(giveaway_id)
    content = f"<@&{PING_ID}>" if PING_ID else None
    allowed_mentions = discord.AllowedMentions(roles=True, users=False, everyone=False)
    try:
        message = await channel.send(
            content=content,
            embed=make_embed(dict(row)),
            view=GiveawayView(giveaway_id),
            allowed_mentions=allowed_mentions,
        )
    except Exception:
        logger.exception("Could not post giveaway %s", giveaway_id)
        database.finish_giveaway(giveaway_id, [])
        raise
    database.set_message_id(giveaway_id, message.id)
    bot.add_view(GiveawayView(giveaway_id), message_id=message.id)
    logger.info("Created giveaway %s in channel %s", giveaway_id, channel.id)
    return giveaway_id


@bot.tree.command(name="giveaway", description="Erstellt ein Giveaway in diesem Kanal")
@app_commands.describe(
    preis="Was wird verlost?",
    dauer="Dauer, z. B. 30m, 12h oder 3d",
    anzahl_gewinner="Anzahl der Gewinner (1–20)",
)
async def giveaway(
    interaction: discord.Interaction,
    preis: app_commands.Range[str, 1, 200],
    dauer: app_commands.Range[str, 2, 8],
    anzahl_gewinner: app_commands.Range[int, 1, 20] = 1,
):
    if not can_manage(interaction):
        await interaction.response.send_message(
            "Nur der konfigurierte Giveaway-Manager oder ein Administrator darf Giveaways erstellen.",
            ephemeral=True,
        )
        return
    if not await in_giveaway_channel(interaction):
        return
    try:
        duration = parse_duration(dauer)
        if not interaction.guild:
            raise ValueError("Giveaways können nur auf einem Server erstellt werden.")
    except ValueError as exc:
        await interaction.response.send_message(str(exc), ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True)
    try:
        giveaway_id = await post_giveaway(
            interaction.guild, preis, anzahl_gewinner, duration, interaction.user.id
        )
    except Exception:
        logger.exception("Giveaway creation failed")
        await interaction.followup.send(
            "Giveaway konnte nicht erstellt werden. Bitte Logs prüfen.", ephemeral=True
        )
        return
    await interaction.followup.send(f"Giveaway **#{giveaway_id}** wurde erstellt.", ephemeral=True)


async def end_giveaway(giveaway_id: int, reroll: bool = False) -> bool:
    row = database.get_giveaway(giveaway_id)
    if not row or (row["status"] != "active" and not reroll):
        return False
    if reroll:
        entrants = database.entry_ids(giveaway_id)
    else:
        entrants = database.entry_ids(giveaway_id)
    winners = random.SystemRandom().sample(entrants, min(row["winner_count"], len(entrants)))
    if reroll:
        with database.connect() as db:
            db.execute(
                "UPDATE giveaways SET winners_json = ? WHERE id = ?",
                (json.dumps(winners), giveaway_id),
            )
    elif not database.finish_giveaway(giveaway_id, winners):
        return False
    row = database.get_giveaway(giveaway_id)
    guild = bot.get_guild(row["guild_id"])
    channel = guild.get_channel(row["channel_id"]) if guild else None
    if isinstance(channel, discord.TextChannel) and row["message_id"]:
        try:
            message = await channel.fetch_message(row["message_id"])
            await message.edit(embed=make_embed(dict(row), ended=True), view=GiveawayView(giveaway_id, True))
        except discord.NotFound:
            logger.warning("Giveaway message %s is missing", giveaway_id)
        except discord.HTTPException:
            logger.exception("Could not update giveaway message %s", giveaway_id)
    log_channel = bot.get_channel(LOG_CHANNEL_ID)
    if isinstance(log_channel, discord.TextChannel):
        winner_text = ", ".join(f"<@{user_id}>" for user_id in winners) or "Keine Gewinner (keine Teilnehmer)"
        proof = (
            f"Ziehungsnachweis für Giveaway #{giveaway_id}\n"
            f"Preis: {row['prize']}\n"
            f"Teilnehmer ({len(entrants)}): {', '.join(map(str, entrants)) or 'keine'}\n"
            f"Gewinner: {', '.join(map(str, winners)) or 'keine'}\n"
            f"Ziehung: random.SystemRandom().sample; abgeschlossen: "
            f"{datetime.now(timezone.utc).isoformat()}\n"
        )
        file = discord.File(
            io.BytesIO(proof.encode("utf-8")), filename=f"giveaway-{giveaway_id}-ziehungsnachweis.txt"
        )
        try:
            await log_channel.send(
                f"**Ziehungsnachweis — Giveaway #{giveaway_id}**\n"
                f"**Preis:** {row['prize']}\n**Teilnehmer:** {len(entrants)}\n"
                f"**Gewinner:** {winner_text}",
                file=file,
                allowed_mentions=discord.AllowedMentions(users=True, roles=False, everyone=False),
            )
        except discord.HTTPException:
            logger.exception("Could not send proof for giveaway %s to log channel", giveaway_id)
    else:
        logger.error("giveaway_log_channel_id %s is unavailable or not a text channel", LOG_CHANNEL_ID)
    logger.info("Giveaway %s ended with %s entrants and winners %s", giveaway_id, len(entrants), winners)
    return True


@bot.tree.command(name="giveaway_beenden", description="Beendet ein laufendes Giveaway")
@app_commands.describe(giveaway_id="Die Nummer aus dem Embed-Footer")
async def giveaway_beenden(interaction: discord.Interaction, giveaway_id: app_commands.Range[int, 1, 2**31 - 1]):
    if not can_manage(interaction):
        await interaction.response.send_message("Dazu bist du nicht berechtigt.", ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True)
    if await end_giveaway(giveaway_id):
        await interaction.followup.send(f"Giveaway **#{giveaway_id}** wurde beendet.", ephemeral=True)
    else:
        await interaction.followup.send("Aktives Giveaway nicht gefunden.", ephemeral=True)


@tasks.loop(seconds=5)
async def finish_expired_giveaways():
    for row in database.active_giveaways():
        if row["ends_at"] <= int(time.time()):
            try:
                await end_giveaway(row["id"])
            except Exception:
                logger.exception("Could not finish giveaway %s", row["id"])


@finish_expired_giveaways.before_loop
async def before_background_tasks():
    await bot.wait_until_ready()


if __name__ == "__main__":
    database.initialize()
    bot.run(TOKEN, log_handler=None)
