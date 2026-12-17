"""Discord wiring: slash commands only, minimal intents. All logic lives in BingoService.

Screenshots arrive as slash-command attachments (so no privileged "message content" intent is needed), are read in memory,
and are only re-posted when staff must look at them, with the image removed the moment a decision is made.
"""

from __future__ import annotations

import asyncio
import io
import logging
from pathlib import Path
from typing import Literal, Union

import discord
from discord import app_commands

from ..cards import CardError
from ..jobs import JobRunner
from ..service import BingoService, NotJoinedError, ServiceError

log = logging.getLogger(__name__)
USER_ERRORS = (ServiceError, CardError)
TypeName = Literal[
    "normal", "fighting", "flying", "poison", "ground", "rock", "bug", "ghost", "steel",
    "fire", "water", "grass", "electric", "psychic", "ice", "dragon", "dark", "fairy",
]
Mentionable = Union[discord.Member, discord.Role]


def _is_admin(member: discord.abc.User) -> bool:
    return isinstance(member, discord.Member) and member.guild_permissions.manage_guild


class ReviewView(discord.ui.View):
    """Approve / Reject buttons under a screenshot staff must check. Persistent: they keep working after a restart."""

    def __init__(self, service: BingoService) -> None:
        super().__init__(timeout=None)
        self.service = service

    @discord.ui.button(label="Approve", style=discord.ButtonStyle.success, custom_id="bingo:review:approve")
    async def approve(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._decide(interaction, True)

    @discord.ui.button(label="Reject", style=discord.ButtonStyle.danger, custom_id="bingo:review:reject")
    async def reject(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._decide(interaction, False)

    async def _decide(self, interaction: discord.Interaction, approve: bool) -> None:
        found = self.service.review_for_message(interaction.guild_id, interaction.message.id)
        if found is None:
            await interaction.response.send_message("This review is no longer active.", ephemeral=True)
            return
        review_id, review = found
        member = interaction.user
        try:
            outcome = await asyncio.to_thread(
                self.service.decide_review, interaction.guild_id, review_id, approve, member.id,
                [r.id for r in getattr(member, "roles", [])], _is_admin(member),
            )
        except ServiceError as error:
            await interaction.response.send_message(str(error), ephemeral=True)
            return
        verdict = "\u2705 Approved" if approve else "\u274C Rejected"
        # attachments=[] removes the screenshot from Discord as soon as a decision is made
        await interaction.response.edit_message(
            content=f"{verdict} by {member.mention}: <@{outcome.user_id}> \u2014 {outcome.message}", attachments=[], view=None
        )
        if outcome.completed:
            await interaction.followup.send(self.service.congratulation(interaction.guild_id, outcome.completed, f"<@{outcome.user_id}>"))


class BingoBot(discord.Client):
    def __init__(self, service: BingoService, jobs: list[dict], temp_dir: Path | None = None) -> None:
        super().__init__(intents=discord.Intents(guilds=True))  # slash commands need no privileged intents
        self.service = service
        self.announce_channel_id = next(
            (int(j["announce_channel_id"]) for j in jobs if j.get("kind") == "refresh_theme" and j.get("announce_channel_id")), None)
        self.tree = app_commands.CommandTree(self)
        self.runner = JobRunner(service, jobs, announce=self.announce, delete_message=self.delete_tracked_message, temp_dir=temp_dir)
        register(self.tree, service, self)
        self.tree.error(self.on_command_error)

    async def setup_hook(self) -> None:
        self.add_view(ReviewView(self.service))
        await self.tree.sync()
        self.runner.start()

    async def on_ready(self) -> None:
        log.info("bot ready", extra={"user": str(self.user), "guilds": len(self.guilds)})

    async def close(self) -> None:
        self.runner.stop()
        await super().close()

    async def delete_tracked_message(self, channel_id: int, message_id: int) -> bool:
        """True when the message is gone (deleted now or already deleted); False to retry later."""
        try:
            channel = self.get_channel(channel_id) or await self.fetch_channel(channel_id)
            await channel.get_partial_message(message_id).delete()
            return True
        except discord.NotFound:
            return True
        except discord.Forbidden:
            log.warning("no permission to delete a tracked message", extra={"channel": channel_id, "message_id": message_id})
            return False

    async def announce(self, channel_id: int, theme) -> None:
        """Announce a new theme with a sample card. If the card cannot be drawn the text is still posted."""
        await self.wait_until_ready()
        channel = self.get_channel(channel_id)
        if not isinstance(channel, discord.abc.Messageable) or not hasattr(channel, "guild"):
            log.warning("announce channel not found", extra={"channel_id": channel_id})
            return
        text = f"New bingo theme: **{theme.title}**. Join with `/bingo join` to get your own card. Here is a sample card:"
        try:
            png = await asyncio.to_thread(self.service.render_sample, channel.guild.id, theme)
        except Exception:  # noqa: BLE001 - a missing sample must not lose the announcement
            log.exception("sample card for the announcement failed", extra={"channel_id": channel_id})
            await channel.send(text.replace(" Here is a sample card:", ""))
            return
        await channel.send(text, file=discord.File(io.BytesIO(png), filename="sample-bingo-card.png"))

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


def register(tree: app_commands.CommandTree, service: BingoService, bot=None) -> None:
    bingo = app_commands.Group(name="bingo", description="Community Day bingo", guild_only=True)
    theme = app_commands.Group(name="theme", description="Show the bingo theme", parent=bingo)
    submit = app_commands.Group(name="submit", description="Send screenshots to verify your card", parent=bingo)
    staff = app_commands.Group(name="staff", description="Who can approve unsure screenshots", parent=bingo)
    # Admin commands live in their own top-level group, which Discord hides from anyone without Manage Server
    # (Discord only lets permissions be set on a top-level command, so this cannot be done inside /bingo).
    bingoadmin = app_commands.Group(name="bingoadmin", description="Bingo administration", guild_only=True,
                                    default_permissions=discord.Permissions(manage_guild=True))
    admin_theme = app_commands.Group(name="theme", description="Manage the bingo theme", parent=bingoadmin)
    admin_staff = app_commands.Group(name="staff", description="Choose who can approve unsure screenshots", parent=bingoadmin)
    admin = app_commands.checks.has_permissions(manage_guild=True)

    async def send_card(interaction: discord.Interaction, member: discord.abc.User, intro: str = "", extended: bool = False) -> None:
        await interaction.response.defer()
        try:
            result = await asyncio.to_thread(service.render_card, interaction.guild_id, member.id, extended)
        except NotJoinedError as error:
            who = "You haven't" if member.id == interaction.user.id else f"{member.display_name} hasn't"
            raise NotJoinedError(f"{who} joined this event yet. Use `/bingo join` to get a card.") from error
        note = f"\n*{result.notice}*" if result.notice else ""
        embed = discord.Embed(title=result.theme.title, description=f"{intro}{member.mention}'s bingo card{note}")
        embed.set_image(url="attachment://bingo.png")
        await interaction.followup.send(embed=embed, file=discord.File(io.BytesIO(result.png), filename="bingo.png"))

    async def read_attachment(attachment: discord.Attachment):
        if attachment.size > BingoService.MAX_SCREENSHOT_BYTES:
            raise ServiceError("That file is too large. Screenshots up to 12 MB are fine.")
        data = await attachment.read()
        return data, BingoService.load_screenshot(data)

    async def post_for_review(interaction: discord.Interaction, outcome, data: bytes, what: str) -> None:
        """Re-post the screenshot for staff with Approve / Reject buttons (the only place it is kept)."""
        pings = service.staff_mentions(interaction.guild_id)
        for review in outcome.reviews or ([outcome.review] if outcome.review else []):
            message = await interaction.channel.send(
                content=f"{pings} Please check {what} from <@{review.user_id}> (square: {review.square_label}): {review.reason}",
                file=discord.File(io.BytesIO(data), filename="screenshot.png"),
                view=ReviewView(service),
                allowed_mentions=discord.AllowedMentions(roles=True, users=True),
            )
            await asyncio.to_thread(service.attach_review_message, interaction.guild_id, review.review_id, message.channel.id, message.id)

    async def finish_submission(interaction: discord.Interaction, outcome, data: bytes, what: str) -> None:
        if outcome.review or outcome.reviews:
            await post_for_review(interaction, outcome, data, what)
        await interaction.followup.send(outcome.message, ephemeral=True)
        if outcome.completed:
            await interaction.channel.send(service.congratulation(interaction.guild_id, outcome.completed, interaction.user.mention))

    # ---- joining and cards --------------------------------------------------------------------
    @bingo.command(name="join", description="Join this month's bingo and get your own card")
    async def join(interaction: discord.Interaction) -> None:
        result = await asyncio.to_thread(service.join, interaction.guild_id, interaction.user.id)
        intro = "You're in! " if result.newly_joined else "You've already joined. "
        await send_card(interaction, interaction.user, intro=intro)

    @bingo.command(name="card", description="Show your bingo card (or another member's)")
    @app_commands.describe(member="Whose card to show (defaults to you)", extended="Also show the CP-by-level table underneath")
    async def card(interaction: discord.Interaction, member: discord.Member | None = None, extended: bool = False) -> None:
        await send_card(interaction, member or interaction.user, extended=extended)

    @bingo.command(name="win", description="Post your card with the submission guidelines")
    async def win(interaction: discord.Interaction) -> None:
        text = service.messages.get("win_guidelines", "Here is {member}'s bingo card:").format(member=interaction.user.mention)
        await send_card(interaction, interaction.user, intro=text + "\n")

    @bingoadmin.command(name="reroll", description="Give a member a new card for this event (admin)")
    @admin
    async def reroll(interaction: discord.Interaction, member: discord.Member) -> None:
        await asyncio.to_thread(service.reroll, interaction.guild_id, member.id)
        await send_card(interaction, member, intro="Re-rolled! ")

    # ---- verification -------------------------------------------------------------------------
    @submit.command(name="pokemon", description="Send one Pokémon's page (with the appraisal open) for a square")
    @app_commands.describe(image="Screenshot of the Pokémon's page; tap Appraise so the caught date shows")
    async def submit_pokemon(interaction: discord.Interaction, image: discord.Attachment) -> None:
        await interaction.response.defer(ephemeral=True)
        data, picture = await read_attachment(image)
        outcome = await asyncio.to_thread(
            service.submit_pokemon, interaction.guild_id, interaction.user.id, picture, int(interaction.created_at.timestamp() * 1000)
        )
        await finish_submission(interaction, outcome, data, "a Pokémon")

    @submit.command(name="group", description="Send your Pokémon list screenshot (blue glow = caught today)")
    @app_commands.describe(image="Screenshot of the Pokémon list showing every Pokémon you are submitting")
    async def submit_group(interaction: discord.Interaction, image: discord.Attachment) -> None:
        await interaction.response.defer(ephemeral=True)
        data, picture = await read_attachment(image)
        outcome = await asyncio.to_thread(
            service.submit_group, interaction.guild_id, interaction.user.id, picture, int(interaction.created_at.timestamp() * 1000)
        )
        await finish_submission(interaction, outcome, data, "a group image")

    @bingo.command(name="progress", description="Your checklist: which squares are verified")
    async def progress(interaction: discord.Interaction) -> None:
        result = await asyncio.to_thread(service.progress, interaction.guild_id, interaction.user.id)
        await interaction.response.send_message(BingoService.format_progress(result), ephemeral=True)

    @bingo.command(name="results", description="Current standings for this event")
    async def results(interaction: discord.Interaction) -> None:
        text = await asyncio.to_thread(service.results, interaction.guild_id)
        await interaction.response.send_message(text, allowed_mentions=discord.AllowedMentions.none())

    @bingo.command(name="winners", description="Winners of finished events")
    @app_commands.describe(month="Month as YYYY-MM (defaults to the latest finished event)")
    async def winners(interaction: discord.Interaction, month: str | None = None) -> None:
        text = await asyncio.to_thread(service.winners, interaction.guild_id, month)
        await interaction.response.send_message(text, allowed_mentions=discord.AllowedMentions.none())

    # ---- staff --------------------------------------------------------------------------------
    @admin_staff.command(name="add", description="Let a role or a person approve unsure screenshots (admin)")
    @app_commands.describe(target="A role or a single person")
    @admin
    async def staff_add(interaction: discord.Interaction, target: Mentionable) -> None:
        kind = "roles" if isinstance(target, discord.Role) else "users"
        added = await asyncio.to_thread(service.staff_add, interaction.guild_id, kind, target.id)
        await interaction.response.send_message(
            f"{target.mention} can now approve screenshots." if added else f"{target.mention} already could.",
            ephemeral=True, allowed_mentions=discord.AllowedMentions.none(),
        )

    @admin_staff.command(name="remove", description="Stop a role or person approving screenshots (admin)")
    @app_commands.describe(target="A role or a single person")
    @admin
    async def staff_remove(interaction: discord.Interaction, target: Mentionable) -> None:
        kind = "roles" if isinstance(target, discord.Role) else "users"
        removed = await asyncio.to_thread(service.staff_remove, interaction.guild_id, kind, target.id)
        await interaction.response.send_message(
            f"{target.mention} can no longer approve screenshots." if removed
            else f"{target.mention} wasn't added with a command (IDs in config/community.yaml can only be removed there).",
            ephemeral=True, allowed_mentions=discord.AllowedMentions.none(),
        )

    @staff.command(name="list", description="Who can approve unsure screenshots")
    async def staff_list(interaction: discord.Interaction) -> None:
        roles, users = await asyncio.to_thread(service.staff_list, interaction.guild_id)
        parts = [f"<@&{r}>" for r in sorted(roles)] + [f"<@{u}>" for u in sorted(users)]
        text = ("Staff: " + ", ".join(parts)) if parts else "No staff set yet. An admin can use `/bingoadmin staff add`."
        await interaction.response.send_message(text + "\n(Members with Manage Server can always approve.)", ephemeral=True,
                                                allowed_mentions=discord.AllowedMentions.none())

    # ---- theme (admin) ------------------------------------------------------------------------
    @theme.command(name="show", description="Show the current bingo theme")
    async def theme_show(interaction: discord.Interaction) -> None:
        current = service.theme_for(interaction.guild_id)
        if current is None:
            raise ServiceError("There is no active bingo theme yet.")
        names = ", ".join(p.name for p in current.pokemon)
        origin = "set by an admin" if current.manual else (current.source_url or "scraped")
        await interaction.response.send_message(f"**{current.title}** ({current.kind}, {origin})\n{names}")

    @admin_theme.command(name="set", description="Override the theme with chosen Pokémon (admin)")
    @app_commands.describe(
        pokemon="Comma-separated names, e.g. Gible, or Sandshrew, Alolan Sandshrew",
        kind="monthly (3x3) or year_end (3x4 roundup)",
        title="Optional title",
        evolution="Featured evolution shown top right (needs hero_url)",
        move="Its featured charge move, e.g. Frenzy Plant",
        move_type="That move's type (for the icon)",
        hero_url="https:// link to the news post's header image",
    )
    @admin
    async def theme_set(
        interaction: discord.Interaction,
        pokemon: str,
        kind: Literal["monthly", "year_end"] = "monthly",
        title: str | None = None,
        evolution: str | None = None,
        move: str | None = None,
        move_type: TypeName | None = None,
        hero_url: str | None = None,
    ) -> None:
        new = await asyncio.to_thread(
            service.set_manual_theme, interaction.guild_id, pokemon.split(","), title, kind, evolution, move, move_type, hero_url
        )
        await interaction.response.send_message(f"Theme set: **{new.title}** ({new.kind}). Members join with `/bingo join`.")

    @admin_theme.command(name="clear", description="Remove this server's override and use the scraped theme (admin)")
    @admin
    async def theme_clear(interaction: discord.Interaction) -> None:
        service.clear_manual_theme(interaction.guild_id)
        await interaction.response.send_message("Override cleared; using the scraped theme.")

    @admin_theme.command(name="refresh", description="Scrape the news pages now (admin)")
    @admin
    async def theme_refresh(interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)
        result = await asyncio.to_thread(service.refresh_theme)
        await interaction.followup.send(result.message, ephemeral=True)
        if result.changed and result.theme and bot is not None:  # a new theme is announced, with a sample card, like the scheduled job does
            await bot.announce(bot.announce_channel_id or interaction.channel_id, result.theme)

    @bingoadmin.command(name="uicons", description="Set the UICONS repository used for Pokémon images (admin)")
    @app_commands.describe(url="Link to the UICONS repo root or to its index.json")
    @admin
    async def uicons(interaction: discord.Interaction, url: str) -> None:
        await interaction.response.defer(ephemeral=True)
        result = await asyncio.to_thread(service.set_uicons, interaction.guild_id, url)
        await interaction.followup.send(f"Icons will now come from {result.base}\n{result.summary}", ephemeral=True)

    @bingoadmin.command(name="typeicons", description="Set the UICONS repository used for type icons, separate from Pokémon images (admin)")
    @app_commands.describe(url="Link to a UICONS repo root or its index.json; leave empty to use the bundled type icons")
    @admin
    async def typeicons(interaction: discord.Interaction, url: str = "") -> None:
        await interaction.response.defer(ephemeral=True)
        result = await asyncio.to_thread(service.set_type_uicons, interaction.guild_id, url)
        await interaction.followup.send(f"Type icons will now come from {result.base}\n{result.summary}", ephemeral=True)

    @bingoadmin.command(name="stats-refresh", description="Re-download Pokémon base stats now (admin)")
    @admin
    async def stats_refresh(interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)
        changed = await asyncio.to_thread(service.refresh_stats)
        await interaction.followup.send(
            "Stats updated." if changed else "Stats are already up to date (or every source failed; see logs).", ephemeral=True
        )

    tree.add_command(bingo)
    tree.add_command(bingoadmin)
