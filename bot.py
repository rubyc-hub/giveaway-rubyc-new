import io
import json
import logging
import os
import random
import time
from datetime import datetime, timezone

import discord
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
PING_ID = os.getenv("giveaway_ping_id", "").strip()
if PING_ID and not PING_ID.isdecimal():
    raise RuntimeError("giveaway_ping_id must be a numeric Discord role or user ID")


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
        process_dashboard_requests.start()
        finish_expired_giveaways.start()


intents = discord.Intents.default()
bot = GiveawayBot(command_prefix="!", intents=intents)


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


@tasks.loop(seconds=2)
async def process_dashboard_requests():
    request = database.next_request()
    if not request:
        return
    request_id = request["id"]
    try:
        payload = json.loads(request["payload"])
        if request["action"] == "create":
            guild = bot.get_guild(payload["guild_id"])
            if guild is None:
                raise RuntimeError("Bot ist nicht auf dem konfigurierten Server.")
            await post_giveaway(
                guild, payload["prize"], payload["winner_count"], payload["duration_seconds"], MANAGER_ID
            )
        elif request["action"] == "end":
            if not await end_giveaway(int(payload["giveaway_id"])):
                raise RuntimeError("Giveaway ist nicht aktiv oder wurde nicht gefunden.")
        else:
            raise RuntimeError("Unbekannte Dashboard-Aktion.")
        database.update_request(request_id, "done")
    except Exception as exc:
        logger.exception("Dashboard request %s failed", request_id)
        database.update_request(request_id, "failed", str(exc)[:500])


@process_dashboard_requests.before_loop
@finish_expired_giveaways.before_loop
async def before_background_tasks():
    await bot.wait_until_ready()


if __name__ == "__main__":
    database.initialize()
    bot.run(TOKEN, log_handler=None)
