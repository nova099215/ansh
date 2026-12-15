import discord 
from discord.ext import commands  
import config 
from discord import ui
import logging
from premium import (
    PremiumPlanView,
    PremiumStorageError,
    make_limit_embed,
    make_plan_embed,
)
from ticket import InitialTicketView, Tickets, make_initial_embed

logger = logging.getLogger(__name__)


intents = discord.Intents.default()
intents.message_content = True
intents.members = True
intents.guilds = True

bot = commands.Bot(command_prefix='D', intents=intents, help_command=None, case_insensitive=True)


async def setup_hook():
    await bot.load_extension("commands.ssverify")
    await bot.load_extension("tourny.tourney")
    await bot.load_extension("scrims.scrim")
    await bot.load_extension("premium")
    await bot.add_cog(Tickets(bot))


bot.setup_hook = setup_hook


async def send_moderation_premium_prompt(
    interaction: discord.Interaction | None = None,
    *,
    ctx: commands.Context | None = None,
    command_name: str,
) -> None:
    guild = interaction.guild if interaction is not None else ctx.guild if ctx is not None else None
    user = interaction.user if interaction is not None else ctx.author if ctx is not None else None
    if guild is None or user is None:
        return
    premium = bot.get_cog("Premium")
    if premium is None:
        return
    try:
        should_prompt = premium.record_moderation_usage(guild.id, command_name)
    except PremiumStorageError:
        logger.exception(
            "Could not record moderation usage for guild %s.",
            guild.id,
        )
        return
    if not should_prompt:
        return
    embed = make_limit_embed("moderation commands", 2)
    view = premium.make_limit_view(guild.id, user.id)
    if interaction is not None:
        await interaction.followup.send(embed=embed, view=view, ephemeral=True)
    else:
        await ctx.send(embed=embed, view=view)


async def send_premium_plan(
    guild: discord.Guild,
    user: discord.User | discord.Member,
    *,
    interaction: discord.Interaction | None = None,
    ctx: commands.Context | None = None,
) -> None:
    premium = bot.get_cog("Premium")
    if premium is None:
        message = "Premium is unavailable right now. Please try again later."
        if interaction is not None:
            await interaction.response.send_message(message, ephemeral=True)
        elif ctx is not None:
            await ctx.send(message)
        return
    if not isinstance(user, discord.Member) or not premium.has_manager_permission(user):
        message = "Only server managers can buy premium."
        if interaction is not None:
            await interaction.response.send_message(message, ephemeral=True)
        elif ctx is not None:
            await ctx.send(message)
        return

    view = PremiumPlanView(premium, guild, user.id)
    embed = make_plan_embed(guild.name)
    if interaction is not None:
        await interaction.response.send_message(embed=embed, view=view)
    elif ctx is not None:
        await ctx.send(embed=embed, view=view)


async def send_ticket_system(
    guild: discord.Guild,
    user: discord.User | discord.Member,
    *,
    interaction: discord.Interaction | None = None,
    ctx: commands.Context | None = None,
) -> None:
    ticket_cog = bot.get_cog("Tickets")
    if ticket_cog is None:
        try:
            ticket_cog = Tickets(bot)
            await bot.add_cog(ticket_cog)
        except (commands.ExtensionError, RuntimeError):
            logger.exception("Could not register the ticket cog.")
            ticket_cog = None
    if ticket_cog is None or not isinstance(ticket_cog, Tickets):
        message = "Ticket system could not start. Check the bot logs."
        if interaction is not None:
            await interaction.response.send_message(message, ephemeral=True)
        elif ctx is not None:
            await ctx.send(message)
        return
    if not isinstance(user, discord.Member) or not ticket_cog.has_manager_permission(user):
        message = "Only server managers can configure tickets."
        if interaction is not None:
            await interaction.response.send_message(message, ephemeral=True)
        elif ctx is not None:
            await ctx.send(message)
        return

    embed = make_initial_embed(ticket_cog.get_total_tickets(guild.id))
    view = InitialTicketView(ticket_cog, guild.id, user.id)
    if interaction is not None:
        await interaction.response.send_message(embed=embed, view=view)
    elif ctx is not None:
        await ctx.send(embed=embed, view=view)


@bot.event
async def on_ready():
    print('Bot is ready')
    await bot.tree.sync()


@bot.tree.command(name="ping", description="Domestic ping command")
async def ping(interaction: discord.Interaction):
    await interaction.response.send_message('Pong!')


@bot.tree.command(name="embed", description="Domestic embed section ")
async def embed(inter: discord.Interaction):
    embed = discord.Embed(title="Domestic Help Center!", description="Welcome to domestic help center. ", color=0x00ff00)
    await inter.response.send_message(embed=embed )


@bot.tree.command(name="clear", description="Clears a specified number of messages from the channel.")
@commands.has_permissions(manage_messages= True)
@commands.bot_has_permissions(manage_messages= True)
async def clear(interaction: discord.Interaction, amount: int):
    await interaction.response.defer(thinking=True , ephemeral=True)

    await interaction.channel.purge(limit=amount)
    await interaction.followup.send(f"Cleared {amount} messages.", ephemeral=True)
    await send_moderation_premium_prompt(interaction, command_name="clear")


@clear.error
async def on_error(interaction: discord.Interaction, error: commands.CommandError):
    if isinstance(error, commands.MissingPermissions):
        await interaction.response.send_message(
            "You do not have permission to use this command.", ephemeral=True
            )
    elif isinstance(error, commands.BotMissingPermissions):
         await interaction.response.send_message(  
                "I do not have permission to manage messages.", ephemeral=True
         )


@bot.command()
@commands.has_permissions(manage_messages=True)
async def clear(ctx, amount: int):
    await ctx.channel.purge(limit=amount + 1)
    await ctx.send(f"Cleared {amount} messages.", delete_after=5)
    await send_moderation_premium_prompt(ctx=ctx, command_name="clear")


@clear.error
async def clear_error(ctx, error):
    if isinstance(error, commands.MissingPermissions):
        await ctx.send(f"{ctx.author.mention}, you dont have permission to clear massages.", delete_after=10)




@bot.tree.command(
    name="embed_builder",
    description="Create custom embed"
)
async def embed_builder(interaction: discord.Interaction):
    view = EmbedBuilderView(interaction.user)

    await interaction.response.send_message(
        content="**Domestic Bot Embed Section**",
        embed=view.preview_embed,
        view=view,
        ephemeral=True
    )


class TitleModal(ui.Modal, title="Embed Title"):
    title = ui.TextInput(label="Title", placeholder="Enter the title of the embed", max_length=256)

    def __init__(self, main_view):
        super().__init__()
        self.main_view = main_view

    async def on_submit(self, interaction: discord.Interaction):
       self.main_view.embed_title = self.title_input.value
       self.main_view.update_preview()
       await interaction.response.edit_message(
        embed=self.main_view.preview_embed,
        view=self.main_view
    )


class DescModal(ui.Modal, title="Embed Description"):
    desc_input = ui.TextInput(
        label="Description",
        style=discord.TextStyle.paragraph,
        placeholder="Enter description...",
        max_length=4000
    )

    def __init__(self, main_view):
        super().__init__()
        self.main_view = main_view

    async def on_submit(self, interaction: discord.Interaction):
        self.main_view.embed_desc = self.desc_input.value
        self.main_view.update_preview()
        await interaction.response.edit_message(
            embed=self.main_view.preview_embed,
            view=self.main_view
        )


class EmbedBuilderView(ui.View):
    def __init__(self, author: discord.Member):
        super().__init__(timeout=300)
        self.author = author
        self.embed_title = "Title goes here"
        self.embed_desc = "Description goes here"
        self.selected_channel = None
        self.preview_embed = None
        self.update_preview()

    def update_preview(self):
        self.preview_embed = discord.Embed(
            title=self.embed_title,
            description=self.embed_desc,
            color=discord.Color.blue()
        )
        self.preview_embed.set_footer(
            text=f"Channel: {self.selected_channel.mention if self.selected_channel else 'None'}"
        )

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user != self.author:
            await interaction.response.send_message(
                "Not allowed",
                ephemeral=True
            )
            return False
        return True

    @ui.button(label="Title", style=discord.ButtonStyle.primary, row=0)
    async def set_title(self, interaction: discord.Interaction, button: ui.Button):
        await interaction.response.send_modal(TitleModal(self))

    @ui.button(label="Description", style=discord.ButtonStyle.primary, row=0)
    async def set_desc(self, interaction: discord.Interaction, button: ui.Button):
        await interaction.response.send_modal(DescModal(self))

    @ui.select(
        cls=ui.ChannelSelect,
        placeholder="Select Channel",
        channel_types=[discord.ChannelType.text],
        row=1
    )
    async def select_channel(self, interaction: discord.Interaction, select: ui.ChannelSelect):
        self.selected_channel = select.values[0] if select.values else None
        self.update_preview()
        await interaction.response.edit_message(embed=self.preview_embed, view=self)

    @ui.button(label="Send", style=discord.ButtonStyle.success, row=2)
    async def send_embed(self, interaction: discord.Interaction, button: ui.Button):
        if not self.selected_channel:
            await interaction.response.send_message(
                "Please select a channel first!",
                ephemeral=True
            )
            return

        final_embed = discord.Embed(
            title=self.embed_title,
            description=self.embed_desc,
            color=discord.Color.blue()
        )

        try:
            await self.selected_channel.send(embed=final_embed)
            await interaction.response.edit_message(content="Sent!", embed=None, view=None)
        except discord.Forbidden:
            await interaction.response.send_message(
                "No permission in that channel!",
                ephemeral=True
            )

@bot.tree.command(
    name="kick",
    description="Kick a user from the server"
)
async def kick(interaction: discord.Interaction, user: discord.User, reason: str = "No reason provided"):
    if not interaction.user.guild_permissions.kick_members:
        await interaction.response.send_message("You do not have permission to kick members.", ephemeral=True)
        return

    if user == interaction.user:
        await interaction.response.send_message("You cannot kick yourself.", ephemeral=True)
        return

    await interaction.response.send_message(f"{user.mention} has been kicked.", ephemeral=True)
    await user.kick(reason=reason)
    await send_moderation_premium_prompt(interaction, command_name="kick")



@bot.tree.command(
    name="ban",
    description="Ban a user from the server"
)
async def ban(interaction: discord.Interaction, user: discord.User, reason: str = "No reason provided"):
    if not interaction.user.guild_permissions.ban_members:
        await interaction.response.send_message("You do not have permission to ban members.", ephemeral=True)
        return

    if user == interaction.user:
        await interaction.response.send_message("You cannot ban yourself.", ephemeral=True)
        return

    if not interaction.guild.me.guild_permissions.ban_members:
        await interaction.response.send_message("I do not have permission to ban members.", ephemeral=True)
        return

    if user.top_role >= interaction.guild.me.top_role:
        await interaction.response.send_message("This user's role is equal to my role and higher than my role so i cannot ban this member.", ephemeral=True)

    await interaction.response.send_message(f"{user.mention} has been banned.", ephemeral=True)
    await user.ban(reason=reason)
    await send_moderation_premium_prompt(interaction, command_name="ban")


@bot.tree.command(
    name="unban",
    description="Unban a user from the server"
)
async def unban(interaction: discord.Interaction, user: discord.User):
    if not interaction.user.guild_permissions.ban_members:
        await interaction.response.send_message("You do not have permission to unban members.", ephemeral=True)
        return

    banned_users = await interaction.guild.bans()
    banned_user = discord.utils.get(banned_users, user=user)

    if banned_user is None:
        await interaction.response.send_message(f"{user.mention} is not banned.", ephemeral=True)
        return

    await interaction.response.send_message(f"{user.mention} has been unbanned.", ephemeral=True)
    await interaction.guild.unban(user)
    await send_moderation_premium_prompt(interaction, command_name="unban")



@bot.command()
async def kick(ctx, member: discord.Member, *, reason=None):
    if not ctx.author.guild_permissions.kick_members:
        await ctx.send(f'{ctx.author.mention},You do not have permission to kick members.', delete_after=10)
        return

    if not ctx.guild.me.guild_permissions.kick_members:
        await ctx.send("i do not have permission to kick members.", delete_after=10 )
        return

    if member.top_role >= ctx.guild.me.top_role:
        await ctx.send(f"{ctx.author.mention},I cannot kick this member because their role is higher than or equal to my top role.", delete_after=10)
        return

    await member.kick(reason=reason)
    await ctx.send(f'User {member} has been kicked.')
    await send_moderation_premium_prompt(ctx=ctx, command_name="kick")
   

@bot.command()
async def ping(ctx):  
    await ctx.send("Pong!")




@bot.command()
async def ban(ctx, member: discord.Member, *, reason=None):
    if not ctx.author.guild_permissions.ban_members:
        await ctx.send(f'{ctx.author.mention},You do not have permission to ban this member.', delete_after=10)
        return

    if not ctx.guild.me.guild_permissions.ban_members:
       await ctx.send("I do not have permission to ban members.", delete_after=10)
       return

    if member.top_role >= ctx.guild.me.top_role:
        await ctx.send(f"{ctx.author.mention},I cannot ban this member because their role is higher than or equal to my top role.", delete_after=10)
        return
    
    try:
        await member.ban(reason=reason)
        await ctx.send(f'User {member} has been banned.')
        await send_moderation_premium_prompt(ctx=ctx, command_name="ban")

    except discord.Forbidden:
        await ctx.send(f"{ctx.author.mention},I do not have permission to ban this member.", delete_after=10)

    except discord.HTTPException:
        await ctx.send("An error occurred while trying to ban this member.", delete_after=10)


@bot.command()
async def unban(ctx, user: discord.User):
    if not ctx.author.guild_permissions.ban_members:
        await ctx.send(
            f"{ctx.author.mention},You do not have permission to unban this member.",
            delete_after=10,
        )
        return

    if not ctx.guild.me.guild_permissions.ban_members:
        await ctx.send("I do not have permission to unban members.", delete_after=10)
        return

    try:
        await ctx.guild.unban(user)
    except discord.NotFound:
        await ctx.send(f"{user.mention} is not banned.", delete_after=10)
        return
    except discord.Forbidden:
        await ctx.send(
            f"{ctx.author.mention},I do not have permission to unban this member.",
            delete_after=10,
        )
        return
    except discord.HTTPException:
        await ctx.send("An error occurred while trying to unban this member.", delete_after=10)
        return

    await ctx.send(f"User {user} has been unbanned.")
    await send_moderation_premium_prompt(ctx=ctx, command_name="unban")

def build_help_embed(
    user: discord.User | discord.Member,
    bot_user: discord.User
) -> discord.Embed:
    guild_emojis = {
        emoji.name.casefold(): str(emoji)
        for emoji in user.guild.emojis
        if emoji.available
    } if isinstance(user, discord.Member) else {}

    def help_emoji(name: str, fallback: str) -> str:
        return guild_emojis.get(name.casefold(), fallback)

    embed = discord.Embed(
        title=f"{help_emoji('RNX_s_pinkstar', '✨')} Help Menu",
        color=discord.Color.red()
    )

    # Basic Information
    basic_info = (
        f"> {help_emoji('rnx_hastag', '⌨️')} **Prefix:** `D`\n"
        f"> {help_emoji('op', '👤')} **Badge:** Normy\n"
        f"> {help_emoji('black_dot', '🐧')} **Premium:** Timed"
    )

    embed.add_field(
        name="Basic Info:",
        value=basic_info,
        inline=False
    )

    # Available Modules
    modules = (
        f"{help_emoji('RNX_s_pinkstar', '🎮')} **Esports**\n"
        f"{help_emoji('delhi', '🛡️')} **Moderation**\n"
        f"{help_emoji('black_dot', '⚙️')} **Utility**\n"
        f"{help_emoji('RNX_s_pinkstar', '🧩')} **Custom Addons**"
    )

    embed.add_field(
        name="Modules:",
        value=modules,
        inline=False
    )

    # Important Links
    links = (
        "[Invite Me](https://discord.com/oauth2/authorize?client_id=1554173325717151926&permissions=8&integration_type=0&scope=bot) | [Support Server](https://discord.gg/trAjccpNq3)\n"
        "[Website](https://discord.com)"
    )

    embed.add_field(
        name="Links:",
        value=links,
        inline=False
    )

    # Bot Thumbnail
    if bot_user.display_avatar:
        embed.set_thumbnail(
            url=bot_user.display_avatar.url
        )

    # Footer
    embed.set_footer(
        text=f"Requested by {user.name}",
        icon_url=(
            user.display_avatar.url
            if user.display_avatar
            else None
        )
    )

    return embed


def build_category_help_embed(
    title: str,
    description: str,
    command_lines: tuple[str, ...],
) -> discord.Embed:
    embed = discord.Embed(
        title=title,
        description=description,
        color=discord.Color.red(),
    )
    embed.add_field(
        name="Commands",
        value="\n".join(command_lines),
        inline=False,
    )
    return embed


class HelpDropdown(discord.ui.Select):
    def __init__(self, author_id):
        self.author_id = author_id

        options = [
            discord.SelectOption(
                label="Main Menu",
                description="Return to the main menu",
                value="main",
                emoji="↩️"
            ),
            discord.SelectOption(
                label="Esports",
                description="Esports management commands",
                value="esports",
                emoji="🎮"
            ),
            discord.SelectOption(
                label="Moderation",
                description="Server moderation tools",
                value="moderation",
                emoji="🛡️"
            ),
            discord.SelectOption(
                label="Utility",
                description="Utility commands",
                value="utility",
                emoji="⚙️"
            ),
            discord.SelectOption(
                label="Custom Addons",
                description="Additional bot features",
                value="addons",
                emoji="🧩"
            )
        ]

        super().__init__(
            placeholder="Select a module...",
            min_values=1,
            max_values=1,
            options=options
        )

    async def callback(self, interaction: discord.Interaction):
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                "This menu is only available to the command user.",
                ephemeral=True
            )
            return

        value = self.values[0]

        if value == "main":
            embed = build_help_embed(interaction.user, bot.user)

        elif value == "esports":
            embed = build_category_help_embed(
                title="🎮 Esports",
                description="Tournament and scrim management tools.",
                command_lines=(
                    "`/tourney` / `Dtourney` — Show tournament status",
                    "`/tourney setup` / `Dtourney setup` — Configure tournament",
                    "`/tourney registrations` / `Dtourney registrations` — List registered teams",
                    "`/tourney close` / `Dtourney close` — Close registrations",
                    "`/tourney open` / `Dtourney open` — Reopen registrations",
                    "`/tourney reset` / `Dtourney reset` — Remove tournament configuration",
                    "`/scrims` / `Dscrims` — Show scrim status",
                    "`/scrims setup` / `Dscrims setup` — Configure a scrim lobby",
                    "`/scrims registrations` / `Dscrims registrations` — List registered teams",
                    "`/scrims close` / `Dscrims close` — Close registrations",
                    "`/scrims open` / `Dscrims open` — Reopen registrations",
                    "`/scrims reset` / `Dscrims reset` — Remove scrim configuration",
                    "`Ds` — Open the Scrims Manager",
                    "`Dg` — Create scrim groups",
                ),
            )

        elif value == "moderation":
            embed = build_category_help_embed(
                title="🛡️ Moderation",
                description="Server moderation tools.",
                command_lines=(
                    "`/clear` / `Dclear` — Delete messages",
                    "`/kick` / `Dkick` — Kick a member",
                    "`/ban` / `Dban` — Ban a member",
                    "`/unban` — Unban a user",
                ),
            )

        elif value == "utility":
            embed = build_category_help_embed(
                title="⚙️ Utility",
                description="Commands for bot and server utilities.",
                command_lines=(
                    "`/ping` / `Dping` — Check bot latency",
                    "`/help` / `Dhelp` — Show this help menu",
                    "`/embed` — Show the help center embed",
                    "`/embed_builder` — Create and send a custom embed",
                    "`/ddm` — Send a DM to every server member",
                    "`Ddm` — Open the DM broadcast panel",
                ),
            )

        elif value == "addons":
            embed = build_category_help_embed(
                title="🧩 Custom Addons",
                description="Additional features for your server.",
                command_lines=(
                    "`/ssverify` / `Dssverify` — Configure screenshot verification",
                    "`/dticket` / `Dticket` / `DT` — Configure ticket panels",
                ),
            )
        else:
            embed = build_help_embed(interaction.user, bot.user)

        await interaction.response.edit_message(embed=embed)

class HelpView(discord.ui.View):
    def __init__(self, author_id):
        super().__init__(timeout=120)
        self.add_item(HelpDropdown(author_id))





# Prefix command: Dhelp
@bot.command(name="help")
async def prefix_help(ctx: commands.Context):
    embed = build_help_embed(ctx.author, bot.user)
    view = HelpView(ctx.author.id)
    await ctx.send(embed=embed, view=view)


def can_use_dm_broadcast(member: discord.Member) -> bool:
    if member.guild.owner_id == member.id:
        return True
    if member.guild_permissions.administrator:
        return True
    if any(role.permissions.administrator for role in member.roles):
        return True
    return False


class DmAllButtonView(discord.ui.View):
    def __init__(self, author: discord.Member):
        super().__init__(timeout=180)
        self.author = author

    @discord.ui.button(label="DM ALL", style=discord.ButtonStyle.danger)
    async def dm_all(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user != self.author:
            await interaction.response.send_message(
                "Only the command user can use this button.",
                ephemeral=True
            )
            return

        await interaction.response.send_modal(DmBroadcastModal(self.author))


class DmBroadcastModal(discord.ui.Modal, title="Send DM to Everyone"):
    def __init__(self, author: discord.Member, guild: discord.Guild | None = None):
        super().__init__()
        self.author = author
        self.guild = guild
        self.message = discord.ui.TextInput(
            label="Message",
            style=discord.TextStyle.paragraph,
            placeholder="Type the message to send to all members...",
            max_length=2000,
            required=True
        )
        self.add_item(self.message)

    async def on_submit(self, interaction: discord.Interaction):
        text = self.message.value.strip()
        if not text:
            await interaction.response.send_message(
                "Message cannot be empty.",
                ephemeral=True
            )
            return

        view = ConfirmBroadcastView(self.author, text, self.guild)
        await interaction.response.send_message(
            "Are you sure you want to send this message to all server members?",
            view=view,
            ephemeral=True
        )


class ConfirmBroadcastView(discord.ui.View):
    def __init__(self, author: discord.Member, message: str, guild: discord.Guild | None = None):
        super().__init__(timeout=60)
        self.author = author
        self.message = message
        self.guild = guild

    @discord.ui.button(label="Confirm", style=discord.ButtonStyle.success)
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user != self.author:
            await interaction.response.send_message(
                "Only the command user can confirm this action.",
                ephemeral=True
            )
            return

        guild = self.guild or interaction.guild
        if guild is None:
            await interaction.response.send_message(
                "This command can only be used in a server.",
                ephemeral=True
            )
            return

        await interaction.response.defer(ephemeral=True)

        sent = 0
        failed = 0

        members = list(guild.members)
        if not members:
            members = [m async for m in guild.fetch_members(limit=None)]

        recipients = [m for m in members if not m.bot and m != self.author]

        for member in recipients:
            try:
                await member.send(self.message)
                sent += 1
            except (discord.Forbidden, discord.HTTPException):
                failed += 1

        if not self.author.bot:
            try:
                await self.author.send(self.message)
                sent += 1
            except (discord.Forbidden, discord.HTTPException):
                failed += 1

        await interaction.followup.send(
            f"DM broadcast completed. Sent to {sent} members. Failed: {failed}.",
            ephemeral=True
        )

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user != self.author:
            await interaction.response.send_message(
                "Only the command user can cancel this action.",
                ephemeral=True
            )
            return
        await interaction.response.defer(ephemeral=True)
        await interaction.followup.send("DM broadcast cancelled.", ephemeral=True)


@bot.command(name="dm")
@commands.check(can_use_dm_broadcast)
async def dm_broadcast(ctx: commands.Context):
    if ctx.guild is None:
        await ctx.send("This command can only be used in a server.")
        return

    view = DmAllButtonView(ctx.author)
    await ctx.send(
        "Click the button below to send a DM to all members in this server.",
        view=view
    )


@dm_broadcast.error
async def dm_broadcast_error(ctx: commands.Context, error):
    if isinstance(error, commands.CheckFailure):
        await ctx.send("Only admins or server owners can use this command.", delete_after=10)
        return
    raise error


@bot.tree.command(name="ddm", description="Send a DM to all members in the server")
async def slash_dm_broadcast(interaction: discord.Interaction):
    if interaction.guild is None:
        await interaction.response.send_message(
            "This command can only be used in a server.",
            ephemeral=True
        )
        return

    if not can_use_dm_broadcast(interaction.user):
        await interaction.response.send_message(
            "Only admins or server owners can use this command.",
            ephemeral=True
        )
        return

    await interaction.response.send_modal(DmBroadcastModal(interaction.user, interaction.guild))


@bot.command(name="pr")
async def prefix_premium(ctx: commands.Context):
    if ctx.guild is None:
        await ctx.send("This command can only be used in a server.")
        return
    await send_premium_plan(
        ctx.guild,
        ctx.author,
        ctx=ctx,
    )


@bot.tree.command(
    name="dpremium",
    description="Buy Domestic Bot premium",
)
async def slash_premium(interaction: discord.Interaction):
    if interaction.guild is None:
        await interaction.response.send_message(
            "This command can only be used in a server.",
            ephemeral=True,
        )
        return
    await send_premium_plan(
        interaction.guild,
        interaction.user,
        interaction=interaction,
    )


@bot.command(name="ticket")
async def prefix_ticket(ctx: commands.Context):
    if ctx.guild is None:
        await ctx.send("This command can only be used in a server.")
        return
    await send_ticket_system(ctx.guild, ctx.author, ctx=ctx)


@bot.command(name="DT")
async def prefix_ticket_short(ctx: commands.Context):
    if ctx.guild is None:
        await ctx.send("This command can only be used in a server.")
        return
    await send_ticket_system(ctx.guild, ctx.author, ctx=ctx)


@bot.tree.command(
    name="dticket",
    description="Configure the Domestic ticket system",
)
async def slash_ticket(interaction: discord.Interaction):
    if interaction.guild is None:
        await interaction.response.send_message(
            "This command can only be used in a server.",
            ephemeral=True,
        )
        return
    await send_ticket_system(
        interaction.guild,
        interaction.user,
        interaction=interaction,
    )


# Slash command: /help
@bot.tree.command(
    name="help",
    description="Domestic help menu"
)
async def slash_help(interaction: discord.Interaction):
    embed = build_help_embed(
        interaction.user,
        bot.user
    )

    view = HelpView(interaction.user.id)
    await interaction.response.send_message(embed=embed, view=view)



bot.run(config.DISCORD_TOKEN)
