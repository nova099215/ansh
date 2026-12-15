from __future__ import annotations

import json
import logging
import os
import re
import tempfile
from pathlib import Path
from typing import Any

import discord
from discord.ext import commands


STORE_PATH = Path(__file__).resolve().parents[1] / "data" / "tickets.json"
CHANNEL_MENTION_PATTERN = re.compile(r"<#(\d+)>")
DEFAULT_PANEL_NAME = "Ticket Panel"
DEFAULT_PANEL_TITLE = "Ticket Panel for Support"
DEFAULT_PANEL_DESCRIPTION = "Click the button below to open a ticket."
DEFAULT_BUTTON_LABEL = "Create Ticket"
logger = logging.getLogger(__name__)


async def edit_ticket_interaction(
    interaction: discord.Interaction,
    **kwargs: Any,
) -> bool:
    try:
        await interaction.response.edit_message(**kwargs)
        return True
    except (discord.NotFound, discord.Forbidden, discord.HTTPException):
        logger.warning(
            "Could not edit a stale ticket interaction message.",
            exc_info=True,
        )
        return False


class TicketStorageError(RuntimeError):
    pass


def sanitize_channel_name(value: str) -> str:
    name = re.sub(r"[^a-z0-9-]+", "-", value.casefold()).strip("-")
    return (name or "user")[:70]


def parse_channel_id(value: str) -> int | None:
    value = value.strip()
    match = CHANNEL_MENTION_PATTERN.fullmatch(value)
    if match is not None:
        return int(match.group(1))
    if value.isdecimal():
        return int(value)
    return None


def make_initial_embed(total_tickets: int) -> discord.Embed:
    embed = discord.Embed(
        title="Domestic - Ticket System",
        description=(
            "Configure support ticket panels for your server.\n"
            "Click **Setup Panel** to create your first ticket panel."
        ),
        color=discord.Color.blurple(),
    )
    embed.add_field(
        name="📊 Statistics",
        value=f"**TOTAL TICKETS:** {total_tickets}",
        inline=False,
    )
    embed.set_footer(text="Made by livyyyy and lord development")
    return embed


def make_configuration_embed(settings: dict[str, Any]) -> discord.Embed:
    channel_id = settings.get("channel_id")
    channel_text = f"<#{channel_id}> (`{channel_id}`)" if channel_id else "Not set"
    panel_type = settings.get("panel_type", "button")
    embed = discord.Embed(
        title="⚙️ Ticket Panel Configuration",
        description="Configure your ticket panel using the buttons below.",
        color=discord.Color.blurple(),
    )
    embed.add_field(
        name="Panel Name",
        value=settings.get("panel_name") or DEFAULT_PANEL_NAME,
        inline=False,
    )
    embed.add_field(
        name="Type",
        value=panel_type.title(),
        inline=False,
    )
    embed.add_field(
        name="Channel",
        value=channel_text,
        inline=False,
    )
    embed.add_field(
        name="Title",
        value=settings.get("panel_title") or DEFAULT_PANEL_TITLE,
        inline=False,
    )
    embed.add_field(
        name="Description",
        value=settings.get("panel_description") or DEFAULT_PANEL_DESCRIPTION,
        inline=False,
    )
    embed.add_field(
        name="Button Label",
        value=settings.get("button_label") or DEFAULT_BUTTON_LABEL,
        inline=False,
    )
    return embed


def make_panel_embed(guild_name: str, settings: dict[str, Any]) -> discord.Embed:
    embed = discord.Embed(
        title=settings.get("panel_title") or DEFAULT_PANEL_TITLE,
        description=settings.get("panel_description") or DEFAULT_PANEL_DESCRIPTION,
        color=discord.Color.blurple(),
    )
    embed.set_author(name=guild_name)
    embed.set_footer(text="Made by livyyyy and lord development")
    return embed


def make_ticket_embed(
    guild_name: str,
    member: discord.Member,
    settings: dict[str, Any],
) -> discord.Embed:
    embed = discord.Embed(
        title=f"Ticket for {member.display_name}",
        description=(
            f"**Panel:** {settings.get('panel_name') or DEFAULT_PANEL_NAME}\n\n"
            f"{settings.get('panel_description') or DEFAULT_PANEL_DESCRIPTION}"
        ),
        color=discord.Color.blurple(),
    )
    embed.set_author(name=guild_name)
    embed.set_footer(text="Made by livyyyy and lord development")
    return embed


class InitialTicketView(discord.ui.View):
    def __init__(self, cog: Tickets, guild_id: int, user_id: int):
        super().__init__(timeout=300)
        self.cog = cog
        self.guild_id = guild_id
        self.user_id = user_id

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.guild_id != self.guild_id or interaction.user.id != self.user_id:
            await interaction.response.send_message(
                "This ticket setup belongs to another user or server.",
                ephemeral=True,
            )
            return False
        return True

    @discord.ui.button(
        label="Setup Panel",
        style=discord.ButtonStyle.success,
        emoji="⚙️",
    )
    async def setup_panel(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ) -> None:
        if interaction.guild is None:
            return
        if not isinstance(interaction.user, discord.Member) or not self.cog.has_manager_permission(
            interaction.user
        ):
            await interaction.response.send_message(
                "Only server managers can configure tickets.",
                ephemeral=True,
            )
            return
        settings = self.cog.get_settings(interaction.guild.id)
        view = TicketConfigurationView(
            self.cog,
            interaction.guild,
            interaction.user.id,
            settings,
        )
        await edit_ticket_interaction(
            interaction,
            embed=make_configuration_embed(settings),
            view=view,
        )


class PanelNameModal(discord.ui.Modal, title="Set Panel Name"):
    panel_name = discord.ui.TextInput(
        label="Panel name",
        placeholder="Enter your ticket panel name",
        max_length=100,
        required=True,
    )

    def __init__(self, view: TicketConfigurationView):
        super().__init__()
        self.view = view

    async def on_submit(self, interaction: discord.Interaction) -> None:
        self.view.settings["panel_name"] = self.panel_name.value.strip()
        await edit_ticket_interaction(
            interaction,
            embed=make_configuration_embed(self.view.settings),
            view=self.view,
        )


class ChannelModal(discord.ui.Modal, title="Set Ticket Channel"):
    channel = discord.ui.TextInput(
        label="Channel mention or ID",
        placeholder="#ticket-panel or 123456789012345678",
        max_length=100,
        required=True,
    )

    def __init__(self, view: TicketConfigurationView):
        super().__init__()
        self.view = view

    async def on_submit(self, interaction: discord.Interaction) -> None:
        channel_id = parse_channel_id(self.channel.value)
        channel = (
            interaction.guild.get_channel(channel_id)
            if interaction.guild is not None and channel_id is not None
            else None
        )
        if not isinstance(channel, discord.TextChannel):
            await interaction.response.send_message(
                "Please tag a valid text channel from this server.",
                ephemeral=True,
            )
            return
        self.view.settings["channel_id"] = channel.id
        await edit_ticket_interaction(
            interaction,
            embed=make_configuration_embed(self.view.settings),
            view=self.view,
        )


class PanelTitleModal(discord.ui.Modal, title="Enter Panel Title"):
    title = discord.ui.TextInput(
        label="Panel title",
        placeholder="Ticket Panel for Support",
        max_length=256,
        required=True,
    )

    def __init__(self, view: TicketConfigurationView):
        super().__init__()
        self.view = view

    async def on_submit(self, interaction: discord.Interaction) -> None:
        self.view.settings["panel_title"] = self.title.value.strip()
        await interaction.response.send_modal(PanelDescriptionModal(self.view))


class PanelDescriptionModal(discord.ui.Modal, title="Description for Panel"):
    description = discord.ui.TextInput(
        label="Panel description",
        style=discord.TextStyle.paragraph,
        placeholder="Click the button below to open a ticket.",
        max_length=4000,
        required=True,
    )

    def __init__(self, view: TicketConfigurationView):
        super().__init__()
        self.view = view

    async def on_submit(self, interaction: discord.Interaction) -> None:
        self.view.settings["panel_description"] = self.description.value.strip()
        await edit_ticket_interaction(
            interaction,
            embed=make_configuration_embed(self.view.settings),
            view=self.view,
        )


class ButtonLabelModal(discord.ui.Modal, title="Set Button Label"):
    label = discord.ui.TextInput(
        label="Button label",
        placeholder="Create Ticket",
        max_length=80,
        required=True,
    )

    def __init__(self, view: TicketConfigurationView):
        super().__init__()
        self.view = view

    async def on_submit(self, interaction: discord.Interaction) -> None:
        self.view.settings["button_label"] = self.label.value.strip()
        await edit_ticket_interaction(
            interaction,
            embed=make_configuration_embed(self.view.settings),
            view=self.view,
        )


class PanelTypeSelect(discord.ui.Select):
    def __init__(self, view: TicketConfigurationView):
        self.configuration_view = view
        super().__init__(
            placeholder="Choose Button or Dropdown",
            min_values=1,
            max_values=1,
            options=[
                discord.SelectOption(
                    label="Button",
                    description="Show a Create Ticket button",
                    value="button",
                    emoji="🔘",
                ),
                discord.SelectOption(
                    label="Dropdown",
                    description="Show a Create Ticket dropdown",
                    value="dropdown",
                    emoji="📋",
                ),
            ],
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        self.configuration_view.settings["panel_type"] = self.values[0]
        await edit_ticket_interaction(
            interaction,
            embed=make_configuration_embed(self.configuration_view.settings),
            view=self.configuration_view,
        )


class TicketConfigurationView(discord.ui.View):
    def __init__(
        self,
        cog: Tickets,
        guild: discord.Guild,
        user_id: int,
        settings: dict[str, Any],
    ):
        super().__init__(timeout=900)
        self.cog = cog
        self.guild = guild
        self.user_id = user_id
        self.settings = settings
        self.add_item(PanelTypeSelect(self))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.guild_id != self.guild.id or interaction.user.id != self.user_id:
            await interaction.response.send_message(
                "This ticket setup belongs to another user or server.",
                ephemeral=True,
            )
            return False
        if not isinstance(interaction.user, discord.Member) or not self.cog.has_manager_permission(
            interaction.user
        ):
            await interaction.response.send_message(
                "Only server managers can configure tickets.",
                ephemeral=True,
            )
            return False
        return True

    @discord.ui.button(
        label="Set Panel Name",
        style=discord.ButtonStyle.primary,
        row=1,
    )
    async def set_panel_name(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ) -> None:
        await interaction.response.send_modal(PanelNameModal(self))

    @discord.ui.button(
        label="Set Channel",
        style=discord.ButtonStyle.primary,
        row=1,
    )
    async def set_channel(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ) -> None:
        await interaction.response.send_modal(ChannelModal(self))

    @discord.ui.button(
        label="Title and Description",
        style=discord.ButtonStyle.primary,
        row=2,
    )
    async def set_title_and_description(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ) -> None:
        await interaction.response.send_modal(PanelTitleModal(self))

    @discord.ui.button(
        label="Button Label",
        style=discord.ButtonStyle.primary,
        row=2,
    )
    async def set_button_label(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ) -> None:
        await interaction.response.send_modal(ButtonLabelModal(self))

    @discord.ui.button(
        label="Save",
        style=discord.ButtonStyle.success,
        row=3,
    )
    async def save(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ) -> None:
        channel_id = self.settings.get("channel_id")
        channel = (
            self.guild.get_channel(channel_id)
            if isinstance(channel_id, int)
            else None
        )
        if not isinstance(channel, discord.TextChannel):
            await interaction.response.send_message(
                "Set a valid channel before saving.",
                ephemeral=True,
            )
            return
        await interaction.response.defer(thinking=True, ephemeral=True)
        try:
            role = await self.cog.ensure_ticket_role(self.guild)
            self.settings["role_id"] = role.id
            self.settings.setdefault("panel_name", DEFAULT_PANEL_NAME)
            self.settings.setdefault("panel_title", DEFAULT_PANEL_TITLE)
            self.settings.setdefault("panel_description", DEFAULT_PANEL_DESCRIPTION)
            self.settings.setdefault("button_label", DEFAULT_BUTTON_LABEL)
            self.settings.setdefault("panel_type", "button")
            self.cog.save_settings(self.guild.id, self.settings)
            panel_view = TicketPanelView(self.cog, self.guild.id)
            message = await channel.send(
                embed=make_panel_embed(self.guild.name, self.settings),
                view=panel_view,
            )
            self.settings["panel_message_id"] = message.id
            self.cog.save_settings(self.guild.id, self.settings)
        except (TicketStorageError, discord.Forbidden, discord.HTTPException):
            await interaction.followup.send(
                "I couldn't save the ticket panel. Check my permissions and try again.",
                ephemeral=True,
            )
            return
        await interaction.followup.send(
            f"Ticket panel saved and posted in {channel.mention}.",
            ephemeral=True,
        )
        if interaction.message is not None:
            try:
                await interaction.message.edit(
                    embed=make_panel_embed(self.guild.name, self.settings),
                    view=panel_view,
                )
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                logger.warning(
                    "Could not refresh the ticket configuration message for guild %s.",
                    self.guild.id,
                )

    @discord.ui.button(
        label="Cancel",
        style=discord.ButtonStyle.danger,
        row=3,
    )
    async def cancel(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ) -> None:
        await edit_ticket_interaction(
            interaction,
            embed=make_initial_embed(self.cog.get_total_tickets(self.guild.id)),
            view=InitialTicketView(self.cog, self.guild.id, self.user_id),
        )


class TicketPanelView(discord.ui.View):
    def __init__(self, cog: Tickets, guild_id: int):
        super().__init__(timeout=None)
        self.cog = cog
        self.guild_id = guild_id
        settings = cog.get_settings(guild_id)
        panel_type = settings.get("panel_type", "button")
        if panel_type == "dropdown":
            self.add_item(TicketDropdown(cog, guild_id))
        else:
            self.add_item(TicketButton(cog, guild_id))


class TicketButton(discord.ui.Button):
    def __init__(self, cog: Tickets, guild_id: int):
        settings = cog.get_settings(guild_id)
        super().__init__(
            label=settings.get("button_label") or DEFAULT_BUTTON_LABEL,
            style=discord.ButtonStyle.success,
            custom_id=f"tickets:create:{guild_id}",
            emoji="🎫",
        )
        self.cog = cog
        self.guild_id = guild_id

    async def callback(self, interaction: discord.Interaction) -> None:
        await self.cog.create_ticket(interaction, self.guild_id)


class TicketDropdown(discord.ui.Select):
    def __init__(self, cog: Tickets, guild_id: int):
        settings = cog.get_settings(guild_id)
        super().__init__(
            placeholder=settings.get("button_label") or DEFAULT_BUTTON_LABEL,
            min_values=1,
            max_values=1,
            options=[
                discord.SelectOption(
                    label=settings.get("button_label") or DEFAULT_BUTTON_LABEL,
                    description="Create a support ticket",
                    value="create",
                    emoji="🎫",
                )
            ],
            custom_id=f"tickets:create:{guild_id}",
        )
        self.cog = cog
        self.guild_id = guild_id

    async def callback(self, interaction: discord.Interaction) -> None:
        await self.cog.create_ticket(interaction, self.guild_id)


class CloseTicketView(discord.ui.View):
    def __init__(self, cog: Tickets, guild_id: int):
        super().__init__(timeout=None)
        self.cog = cog
        self.guild_id = guild_id
        settings = cog.get_settings(guild_id)
        self.close_ticket.label = settings.get("button_label") or DEFAULT_BUTTON_LABEL
        self.close_ticket.custom_id = f"tickets:close:{guild_id}"

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.guild_id != self.guild_id or not isinstance(
            interaction.user,
            discord.Member,
        ):
            await interaction.response.send_message(
                "This ticket belongs to another server.",
                ephemeral=True,
            )
            return False
        owner_id = self.cog.get_ticket_owner(interaction.channel)
        role_id = self.cog.get_settings(self.guild_id).get("role_id")
        role = interaction.guild.get_role(role_id) if role_id else None
        if interaction.user.id != owner_id and (role is None or role not in interaction.user.roles):
            await interaction.response.send_message(
                "Only the ticket owner or a ticket moderator can close this ticket.",
                ephemeral=True,
            )
            return False
        return True

    @discord.ui.button(
        label="Close Ticket",
        style=discord.ButtonStyle.danger,
        custom_id="tickets:close",
        emoji="🔒",
    )
    async def close_ticket(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ) -> None:
        await interaction.response.send_message(
            "Closing this ticket...",
            ephemeral=True,
        )
        if interaction.channel is None:
            return
        try:
            await interaction.channel.delete(reason="Ticket closed")
        except (discord.Forbidden, discord.HTTPException):
            await interaction.followup.send(
                "I couldn't close this ticket. Check my Manage Channels permission.",
                ephemeral=True,
            )


class Tickets(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.store_path = STORE_PATH
        self.settings = self._load_settings()

    def _load_settings(self) -> dict[str, dict[str, Any]]:
        if not self.store_path.exists():
            return {}
        try:
            payload = json.loads(self.store_path.read_text(encoding="utf-8"))
            settings = payload.get("tickets", {})
            if not isinstance(settings, dict):
                raise ValueError("Ticket settings must be an object.")
            return settings
        except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError) as error:
            raise TicketStorageError(
                f"Could not read ticket data from {self.store_path}."
            ) from error

    def save_settings(self, guild_id: int, settings: dict[str, Any]) -> None:
        temporary_path: Path | None = None
        try:
            self.settings[str(guild_id)] = settings
            self.store_path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=self.store_path.parent,
                prefix="tickets-",
                suffix=".tmp",
                delete=False,
            ) as temporary_file:
                temporary_path = Path(temporary_file.name)
                json.dump(
                    {"version": 1, "tickets": self.settings},
                    temporary_file,
                    ensure_ascii=False,
                    indent=2,
                )
                temporary_file.flush()
                os.fsync(temporary_file.fileno())
            os.replace(temporary_path, self.store_path)
        except (OSError, TypeError, ValueError) as error:
            raise TicketStorageError(
                f"Could not save ticket data to {self.store_path}: {error}"
            ) from error
        finally:
            if temporary_path is not None and temporary_path.exists():
                temporary_path.unlink(missing_ok=True)

    def get_settings(self, guild_id: int) -> dict[str, Any]:
        settings = self.settings.get(str(guild_id))
        if isinstance(settings, dict):
            return settings
        settings = {"total_tickets": 0}
        self.settings[str(guild_id)] = settings
        return settings

    def get_total_tickets(self, guild_id: int) -> int:
        value = self.get_settings(guild_id).get("total_tickets", 0)
        return value if isinstance(value, int) else 0

    @staticmethod
    def has_manager_permission(member: discord.Member) -> bool:
        return member.guild_permissions.administrator or member.guild_permissions.manage_guild

    async def ensure_ticket_role(self, guild: discord.Guild) -> discord.Role:
        role = discord.utils.get(guild.roles, name="ticket-mod")
        if role is not None:
            return role
        return await guild.create_role(
            name="ticket-mod",
            colour=discord.Color.blurple(),
            reason="Ticket system moderator role",
        )

    async def ensure_ticket_category(self, guild: discord.Guild) -> discord.CategoryChannel:
        category = discord.utils.get(guild.categories, name="Domestic Tickets")
        if category is not None:
            return category
        return await guild.create_category(
            "Domestic Tickets",
            reason="Ticket system category",
        )

    @staticmethod
    def get_ticket_owner(channel: discord.abc.GuildChannel | None) -> int | None:
        if not isinstance(channel, discord.TextChannel) or not channel.topic:
            return None
        match = re.search(r"Ticket owner: (\d+)", channel.topic)
        return int(match.group(1)) if match else None

    async def create_ticket(
        self,
        interaction: discord.Interaction,
        guild_id: int,
    ) -> None:
        if (
            interaction.guild is None
            or not isinstance(interaction.user, discord.Member)
        ):
            await interaction.response.send_message(
                "Tickets can only be created in a server.",
                ephemeral=True,
            )
            return
        settings = self.get_settings(guild_id)
        role_id = settings.get("role_id")
        role = interaction.guild.get_role(role_id) if isinstance(role_id, int) else None
        if role is None:
            await interaction.response.send_message(
                "The ticket system is not configured correctly. Ask a server manager to save it again.",
                ephemeral=True,
            )
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            category = await self.ensure_ticket_category(interaction.guild)
            channel_name = f"ticket-{sanitize_channel_name(interaction.user.name)}"
            overwrites = {
                interaction.guild.default_role: discord.PermissionOverwrite(
                    view_channel=False,
                ),
                interaction.guild.me: discord.PermissionOverwrite(
                    view_channel=True,
                    send_messages=True,
                    read_message_history=True,
                    manage_channels=True,
                ),
                role: discord.PermissionOverwrite(
                    view_channel=True,
                    send_messages=True,
                    read_message_history=True,
                    manage_messages=True,
                ),
                interaction.user: discord.PermissionOverwrite(
                    view_channel=True,
                    send_messages=True,
                    read_message_history=True,
                ),
            }
            channel = await interaction.guild.create_text_channel(
                channel_name,
                category=category,
                topic=f"Ticket owner: {interaction.user.id}",
                overwrites=overwrites,
                reason=f"Ticket created by {interaction.user}",
            )
            settings["total_tickets"] = self.get_total_tickets(guild_id) + 1
            self.save_settings(guild_id, settings)
            await channel.send(
                content=role.mention,
                embed=make_ticket_embed(
                    interaction.guild.name,
                    interaction.user,
                    settings,
                ),
                view=CloseTicketView(self, guild_id),
                allowed_mentions=discord.AllowedMentions(roles=[role]),
            )
        except (TicketStorageError, discord.Forbidden, discord.HTTPException):
            await interaction.followup.send(
                "I couldn't create your ticket. Check my permissions and try again.",
                ephemeral=True,
            )
            return
        await interaction.followup.send(
            f"🎫 **Ticket Created:** {channel.mention}",
            ephemeral=True,
        )

    async def cog_load(self) -> None:
        for guild_id in self.settings:
            self.bot.add_view(TicketPanelView(self, int(guild_id)))
            self.bot.add_view(CloseTicketView(self, int(guild_id)))

async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Tickets(bot))
