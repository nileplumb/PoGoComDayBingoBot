"""Discord wiring: slash commands only, minimal intents. All logic lives in BingoService."""

from __future__ import annotations

import asyncio
import io
import logging
from typing import Literal

import discord
from discord import app_commands

from ..cards import CardError
from ..jobs import JobRunner
from ..service import BingoService, ServiceError

log = logging.getLogger(__name__)
USER_ERRORS = (ServiceError, CardError)


class BingoBot(discord.Client):
    def __init__(self, service: BingoService, jobs: list[dict]) -> None:
        super().__init__(intents=discord.Intents(guilds=True))  # slash commands need no privileged intents
        self.service = service
        self.tree = app_commands.CommandTree(self)
        self.runner = JobRunner(service, jobs, announce=self.announce)
        register(self.tree, service)
        self.tree.error(self.on_command_error)

    async def setup_hook(self) -> None:
        await self.tree.sync()
        self.runner.start()

    async def on_ready(self) -> None:
        log.info("bot ready", extra={"user": str(self.user), "guilds": len(self.guilds)})

    async def close(self) -> None:
        self.runner.stop()
        await super().close()

    async def announce(self, channel_id: int, theme) -> None:
        await self.wait_until_ready()
        channel = self.get_channel(channel_id)
        if not isinstance(channel, discord.abc.Messageable) or not hasattr(channel, "guild"):
            log.warning("announce channel not found", extra={"channel_id": channel_id})
            return
        rendered = await asyncio.to_thread(self.service.render_card, channel.guild.id, self.user.id)
        await channel.send(
            content=f"New bingo theme: **{theme.title}**. Try `/bingo card` for yours. (Sample card below.)",
            file=discord.File(io.BytesIO(rendered.png), filename="bingo.png"),
        )

    async def on_command_error(self, interaction: discord.Interaction, error: app_commands.AppCommandError) -> None:
        original = getattr(error, "original", error)
        if isinstance(error, app_commands.MissingPermissions):
            message = "You need the **Manage Server** permission to do that."
        elif isinstance(original, USER_ERRORS):
            message = str(original)
        else:
            log.exception("command failed", exc_info=error)
            message = "Something went wrong on my side. Please try again later."
        if interaction.response.is_done():
            await interaction.followup.send(message, ephemeral=True)
        else:
            await interaction.response.send_message(message, ephemeral=True)


def register(tree: app_commands.CommandTree, service: BingoService) -> None:
    bingo = app_commands.Group(name="bingo", description="Community Day bingo", guild_only=True)
    theme = app_commands.Group(name="theme", description="Manage the bingo theme", parent=bingo)
    admin = app_commands.checks.has_permissions(manage_guild=True)

    async def send_card(interaction: discord.Interaction, member: discord.abc.User, intro: str = "") -> None:
        await interaction.response.defer()
        result = await asyncio.to_thread(service.render_card, interaction.guild_id, member.id)
        embed = discord.Embed(title=result.theme.title, description=f"{intro}{member.mention}'s bingo card")
        embed.set_image(url="attachment://bingo.png")
        await interaction.followup.send(embed=embed, file=discord.File(io.BytesIO(result.png), filename="bingo.png"))

    @bingo.command(name="card", description="Show your bingo card (or another member's)")
    @app_commands.describe(member="Whose card to show (defaults to you)")
    async def card(interaction: discord.Interaction, member: discord.Member | None = None) -> None:
        await send_card(interaction, member or interaction.user)

    @bingo.command(name="win", description="Post your card with the submission guidelines")
    async def win(interaction: discord.Interaction) -> None:
        text = service.messages.get("win_guidelines", "Here is {member}'s bingo card:").format(
            member=interaction.user.mention
        )
        await send_card(interaction, interaction.user, intro=text + "\n")

    @bingo.command(name="reroll", description="Give a member a new card for this event (admin)")
    @admin
    async def reroll(interaction: discord.Interaction, member: discord.Member) -> None:
        await asyncio.to_thread(service.reroll, interaction.guild_id, member.id)
        await send_card(interaction, member, intro="Re-rolled! ")

    @theme.command(name="show", description="Show the current bingo theme")
    async def theme_show(interaction: discord.Interaction) -> None:
        current = service.theme_for(interaction.guild_id)
        if current is None:
            raise ServiceError("There is no active bingo theme yet.")
        names = ", ".join(p.name for p in current.pokemon)
        origin = "set by an admin" if current.manual else (current.source_url or "scraped")
        await interaction.response.send_message(f"**{current.title}** ({current.kind}, {origin})\n{names}")

    @theme.command(name="set", description="Override the theme with chosen Pokémon (admin)")
    @app_commands.describe(pokemon="Comma-separated names, e.g. Gible or Alolan Vulpix, Piplup", title="Optional title")
    @admin
    async def theme_set(
        interaction: discord.Interaction,
        pokemon: str,
        kind: Literal["monthly", "year_end"] = "monthly",
        title: str | None = None,
    ) -> None:
        new = await asyncio.to_thread(service.set_manual_theme, interaction.guild_id, pokemon.split(","), title, kind)
        await interaction.response.send_message(f"Theme set: **{new.title}** ({new.kind}). Try `/bingo card`.")

    @theme.command(name="clear", description="Remove this server's override and use the scraped theme (admin)")
    @admin
    async def theme_clear(interaction: discord.Interaction) -> None:
        service.clear_manual_theme(interaction.guild_id)
        await interaction.response.send_message("Override cleared; using the scraped theme.")

    @theme.command(name="refresh", description="Scrape the news pages now (admin)")
    @admin
    async def theme_refresh(interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)
        result = await asyncio.to_thread(service.refresh_theme)
        await interaction.followup.send(result.message, ephemeral=True)

    @bingo.command(name="uicons", description="Set the UICONS repository used for Pokémon images (admin)")
    @app_commands.describe(url="Raw/GitHub URL of the UICONS folder (the one containing pokemon/)")
    @admin
    async def uicons(interaction: discord.Interaction, url: str) -> None:
        await interaction.response.defer(ephemeral=True)
        base = await asyncio.to_thread(service.set_uicons, interaction.guild_id, url)
        await interaction.followup.send(f"Icons will now come from {base}", ephemeral=True)

    @bingo.command(name="stats-refresh", description="Re-download Pokémon base stats now (admin)")
    @admin
    async def stats_refresh(interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)
        changed = await asyncio.to_thread(service.refresh_stats)
        await interaction.followup.send("Stats updated." if changed else "Stats are already up to date (or every source failed; see logs).", ephemeral=True)

    tree.add_command(bingo)
