from __future__ import annotations

import io
import json
import logging
import os
import re
import tempfile
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import discord
import numpy as np
from discord.ext import commands, tasks
from PIL import Image, UnidentifiedImageError
from rapidocr import RapidOCR


STORE_PATH = Path(__file__).resolve().parents[1] / "data" / "premium.json"
QR_PATH = Path(__file__).resolve().parents[1] / "domestic qr.webp"
SUPPORT_SERVER_URL = "https://discord.gg/trAjccpNq3"
FREE_SCRIM_LIMIT = 2
PAYMENT_RECEIVER_NAME = "Ansh Daheriya"
OCR_ENGINE = RapidOCR()
logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class PremiumPlan:
    key: str
    name: str
    duration_label: str
    price: int
    duration_days: int | None


PREMIUM_PLANS = (
    PremiumPlan("weekend", "Weekend Pass", "5d", 15, 5),
    PremiumPlan("starter", "Starter Pass", "14d", 25, 14),
    PremiumPlan("basic", "Basic", "1m", 50, 30),
    PremiumPlan("standard", "Standard", "2m", 75, 60),
    PremiumPlan("professional", "Professional", "3m", 120, 90),
    PremiumPlan("growth", "Growth", "5m", 200, 150),
    PremiumPlan("enterprise", "Enterprise", "7m", 270, 210),
    PremiumPlan("annual", "Annual Pro", "Lifetime", 400, None),
)

PREMIUM_PLAN_BY_KEY = {plan.key: plan for plan in PREMIUM_PLANS}


class PremiumStorageError(RuntimeError):
    pass


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def parse_datetime(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def resolve_invite_code(value: str) -> str:
    resolved = discord.utils.resolve_invite(value)
    if isinstance(resolved, str):
        return resolved
    code = getattr(resolved, "code", None)
    if not isinstance(code, str) or not code:
        raise ValueError("Invalid Discord invite.")
    return code


def format_datetime(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat()


def plan_label(plan: PremiumPlan) -> str:
    return f"{plan.name} ({plan.duration_label}) - ₹{plan.price}"


def extract_payment_text(image_bytes: bytes) -> str:
    with Image.open(io.BytesIO(image_bytes)) as image:
        rgb_image = np.asarray(image.convert("RGB"))
    output = OCR_ENGINE(rgb_image)
    if not output.txts:
        return ""
    return "\n".join(str(text) for text in output.txts)


def payment_screenshot_is_valid(text: str, plan: PremiumPlan) -> bool:
    normalized = re.sub(r"[^a-z0-9]+", " ", text.casefold())
    normalized = re.sub(r"\s+", " ", normalized).strip()
    if "ansh daheriya" not in normalized:
        return False
    amount_pattern = re.compile(
        rf"(?<!\d){plan.price}(?:[.,]00)?(?!\d)"
    )
    return amount_pattern.search(normalized) is not None


def make_limit_embed(feature: str = "scrims", limit: int = 2) -> discord.Embed:
    feature_label = feature.title()
    action = "use" if feature == "moderation commands" else "create"
    return discord.Embed(
        title=f"YOU HAVE A LIMIT OF {limit} {feature_label.upper()}",
        description=(
            f"Your server has reached the free {feature_label.lower()} limit. "
            f"Buy a premium plan to {action} more {feature_label.lower()}."
        ),
        color=discord.Color.gold(),
    )


def make_plan_embed(guild_name: str) -> discord.Embed:
    return discord.Embed(
        title="🌸 Select Your Premium Plan",
        description=f"**Server:** {discord.utils.escape_markdown(guild_name)}",
        color=discord.Color.gold(),
    )


def make_selected_plan_embed(guild_name: str, plan: PremiumPlan) -> discord.Embed:
    return discord.Embed(
        title=f"SELECTED: {plan.name} ({plan.duration_label})",
        description=(
            f"**Server:** {discord.utils.escape_markdown(guild_name)}\n"
            f"**Price:** ₹{plan.price}"
        ),
        color=discord.Color.green(),
    )


def make_invalid_screenshot_embed() -> discord.Embed:
    return discord.Embed(
        title="Please Send a Valid Screenshot",
        description=(
            "The screenshot must clearly show "
            f"**{PAYMENT_RECEIVER_NAME}** and the exact selected plan amount."
        ),
        color=discord.Color.red(),
    )


def make_qr_embed() -> discord.Embed:
    return discord.Embed(
        title="SEND ME PAYMENT SCREENSHOT",
        description=(
            "Pay the selected amount using the QR below, then upload the "
            "payment screenshot in this channel."
        ),
        color=discord.Color.gold(),
    )


def make_payment_embed(payment: dict[str, Any]) -> discord.Embed:
    plan = PREMIUM_PLAN_BY_KEY[payment["plan_key"]]
    embed = discord.Embed(
        title="Premium Payment History",
        description=(
            f"**Server:** {discord.utils.escape_markdown(payment['server_name'])}\n"
            f"**Server ID:** `{payment['server_id']}`\n"
            f"**Server Link:** {payment['server_link']}"
        ),
        color=discord.Color.gold(),
    )
    embed.add_field(
        name="User",
        value=f"{payment['user_tag']} (`{payment['user_id']}`)",
        inline=False,
    )
    embed.add_field(
        name="Server Admin",
        value=f"{payment['owner_tag']} (`{payment['owner_id']}`)",
        inline=False,
    )
    embed.add_field(
        name="Plan",
        value=plan_label(plan),
        inline=False,
    )
    embed.add_field(
        name="Payment Status",
        value=payment["status"].title(),
        inline=False,
    )
    embed.set_image(url=payment["screenshot_url"])
    embed.set_footer(text=f"Payment ID: {payment['id']}")
    return embed


class PremiumLimitView(discord.ui.View):
    def __init__(self, manager: Premium, guild_id: int, user_id: int):
        super().__init__(timeout=300)
        self.manager = manager
        self.guild_id = guild_id
        self.user_id = user_id

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if (
            interaction.guild_id != self.guild_id
            or interaction.user.id != self.user_id
        ):
            await interaction.response.send_message(
                "This premium option belongs to another user or server.",
                ephemeral=True,
            )
            return False
        return True

    @discord.ui.button(label="BUY PREMIUM", emoji="💰", style=discord.ButtonStyle.primary)
    async def buy_premium(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ) -> None:
        if interaction.guild is None:
            return
        if not isinstance(interaction.user, discord.Member) or not self.manager.has_manager_permission(
            interaction.user
        ):
            await interaction.response.send_message(
                "Only server managers can buy premium.",
                ephemeral=True,
            )
            return
        view = PremiumPlanView(
            self.manager,
            interaction.guild,
            interaction.user.id,
        )
        await interaction.response.edit_message(
            embed=make_plan_embed(interaction.guild.name),
            view=view,
        )


class PremiumPlanSelect(discord.ui.Select):
    def __init__(self, manager: Premium, guild: discord.Guild, user_id: int):
        self.manager = manager
        self.guild = guild
        self.user_id = user_id
        super().__init__(
            placeholder="Choose a premium plan",
            min_values=1,
            max_values=1,
            options=[
                discord.SelectOption(
                    label=f"{plan.name} ({plan.duration_label})",
                    description=f"₹{plan.price}",
                    value=plan.key,
                )
                for plan in PREMIUM_PLANS
            ],
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        plan = PREMIUM_PLAN_BY_KEY.get(self.values[0])
        if plan is None:
            await interaction.response.send_message(
                "That premium plan is no longer available.",
                ephemeral=True,
            )
            return
        try:
            self.manager.set_pending_plan(
                self.guild.id,
                self.user_id,
                plan.key,
                interaction.channel_id,
            )
        except PremiumStorageError:
            logger.exception(
                "Could not save premium plan for guild %s user %s.",
                self.guild.id,
                self.user_id,
            )
            await interaction.response.send_message(
                "I could not save your premium selection. Please try again.",
                ephemeral=True,
            )
            return
        await interaction.response.edit_message(
            embed=make_selected_plan_embed(self.guild.name, plan),
            view=EnterServerLinkView(
                self.manager,
                self.guild.id,
                self.user_id,
            ),
        )


class PremiumPlanView(discord.ui.View):
    def __init__(self, manager: Premium, guild: discord.Guild, user_id: int):
        super().__init__(timeout=900)
        self.manager = manager
        self.guild_id = guild.id
        self.user_id = user_id
        self.add_item(PremiumPlanSelect(manager, guild, user_id))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.guild_id != self.guild_id or interaction.user.id != self.user_id:
            await interaction.response.send_message(
                "This premium plan selection belongs to another user or server.",
                ephemeral=True,
            )
            return False
        return True


class EnterServerLinkView(discord.ui.View):
    def __init__(self, manager: Premium, guild_id: int, user_id: int):
        super().__init__(timeout=900)
        self.manager = manager
        self.guild_id = guild_id
        self.user_id = user_id

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.guild_id != self.guild_id or interaction.user.id != self.user_id:
            await interaction.response.send_message(
                "This premium process belongs to another user or server.",
                ephemeral=True,
            )
            return False
        return True

    @discord.ui.button(
        label="ENTER SERVER LINK",
        style=discord.ButtonStyle.success,
    )
    async def enter_server_link(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ) -> None:
        await interaction.response.send_modal(
            ServerLinkModal(
                self.manager,
                self.guild_id,
                self.user_id,
            )
        )


class ServerLinkModal(discord.ui.Modal, title="Enter Your Server Link"):
    server_link = discord.ui.TextInput(
        label="Server invite link",
        placeholder="https://discord.gg/your-server",
        required=True,
        max_length=200,
    )

    def __init__(self, manager: Premium, guild_id: int, user_id: int):
        super().__init__()
        self.manager = manager
        self.guild_id = guild_id
        self.user_id = user_id

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if interaction.guild_id != self.guild_id:
            await interaction.response.send_message(
                "This server link form belongs to another server.",
                ephemeral=True,
            )
            return
        try:
            invite_code = resolve_invite_code(self.server_link.value.strip())
        except ValueError:
            await interaction.response.send_message(
                "Please enter a valid Discord server invite link.",
                ephemeral=True,
            )
            return
        try:
            invite = await self.manager.bot.fetch_invite(invite_code)
        except (discord.NotFound, discord.HTTPException):
            await interaction.response.send_message(
                "Please enter a valid and active Discord server invite link.",
                ephemeral=True,
            )
            return
        if invite.guild is None or invite.guild.id != self.guild_id:
            await interaction.response.send_message(
                "The server link must belong to the server where this premium process started.",
                ephemeral=True,
            )
            return
        pending = self.manager.get_pending(self.guild_id, self.user_id)
        if pending is None:
            await interaction.response.send_message(
                "This premium process has expired. Please start again.",
                ephemeral=True,
            )
            return
        pending["server_link"] = self.server_link.value.strip()
        try:
            self.manager.save_store()
        except PremiumStorageError:
            logger.exception(
                "Could not save premium server link for guild %s user %s.",
                self.guild_id,
                self.user_id,
            )
            await interaction.response.send_message(
                "I could not save your server link. Please try again.",
                ephemeral=True,
            )
            return

        if not QR_PATH.exists():
            await interaction.response.send_message(
                "The payment QR is unavailable. Contact the support server.",
                ephemeral=True,
            )
            return
        embed = make_qr_embed()
        embed.set_image(url="attachment://domestic-qr.webp")
        await interaction.response.send_message(
            f"{interaction.user.mention} Upload your payment screenshot in this channel.",
            embed=embed,
            file=discord.File(QR_PATH, filename="domestic-qr.webp"),
        )


class PaymentReviewView(discord.ui.View):
    def __init__(self, manager: Premium, payment_id: str):
        super().__init__(timeout=None)
        self.manager = manager
        self.payment_id = payment_id
        for child in self.children:
            if isinstance(child, discord.ui.Button):
                child.custom_id = f"premium:{child.label.lower()}:{payment_id}"

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        hq_guild = await self.manager.get_hq_guild()
        if (
            hq_guild is None
            or interaction.guild_id != hq_guild.id
            or not isinstance(interaction.user, discord.Member)
            or not self.manager.has_manager_permission(interaction.user)
        ):
            await interaction.response.send_message(
                "Only headquarters server admins can review premium payments.",
                ephemeral=True,
            )
            return False
        return True

    @discord.ui.button(
        label="APPROVE",
        style=discord.ButtonStyle.success,
    )
    async def approve(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ) -> None:
        await interaction.response.defer(thinking=True)
        payment = self.manager.payments.get(self.payment_id)
        if payment is None or payment.get("status") != "pending":
            await interaction.followup.send(
                "This payment has already been reviewed.",
                ephemeral=True,
            )
            return
        payment["status"] = "approved"
        payment["reviewed_at"] = format_datetime(utc_now())
        payment["reviewed_by_id"] = interaction.user.id
        payment["reviewed_by_tag"] = str(interaction.user)
        subscription = self.manager.subscriptions.get(str(payment["server_id"]))
        if subscription is not None:
            subscription["status"] = "active"
        try:
            self.manager.save_store()
        except PremiumStorageError:
            logger.exception(
                "Could not save approved payment %s.",
                self.payment_id,
            )
            await interaction.followup.send(
                "I could not save the approval. Please try again.",
                ephemeral=True,
            )
            return

        try:
            await self.manager.notify_payment_approved(payment)
            await self.manager.mark_review_message(interaction, "Approved")
        except (
            discord.Forbidden,
            discord.HTTPException,
            discord.NotFound,
            LookupError,
        ):
            await interaction.followup.send(
                "The payment was approved, but I could not notify the target server.",
                ephemeral=True,
            )
            return
        await interaction.followup.send(
            "Payment approved and premium has been activated.",
            ephemeral=True,
        )

    @discord.ui.button(
        label="REJECT",
        style=discord.ButtonStyle.danger,
    )
    async def reject(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ) -> None:
        payment = self.manager.payments.get(self.payment_id)
        if payment is None or payment.get("status") != "pending":
            await interaction.response.send_message(
                "This payment has already been reviewed.",
                ephemeral=True,
            )
            return
        await interaction.response.send_modal(
            PaymentRejectionModal(self.manager, self.payment_id)
        )


class PaymentRejectionModal(discord.ui.Modal, title="Reject Premium Payment"):
    reason = discord.ui.TextInput(
        label="Rejection reason",
        style=discord.TextStyle.paragraph,
        required=True,
        max_length=1000,
    )

    def __init__(self, manager: Premium, payment_id: str):
        super().__init__()
        self.manager = manager
        self.payment_id = payment_id

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(thinking=True)
        payment = self.manager.payments.get(self.payment_id)
        if payment is None or payment.get("status") != "pending":
            await interaction.followup.send(
                "This payment has already been reviewed.",
                ephemeral=True,
            )
            return
        payment["status"] = "rejected"
        payment["rejection_reason"] = self.reason.value.strip()
        payment["reviewed_at"] = format_datetime(utc_now())
        payment["reviewed_by_id"] = interaction.user.id
        payment["reviewed_by_tag"] = str(interaction.user)
        subscription = self.manager.subscriptions.get(str(payment["server_id"]))
        if subscription is not None:
            subscription["status"] = "rejected"
            subscription["active"] = False
        try:
            self.manager.save_store()
        except PremiumStorageError:
            logger.exception(
                "Could not save rejected payment %s.",
                self.payment_id,
            )
            await interaction.followup.send(
                "I could not save the rejection. Please try again.",
                ephemeral=True,
            )
            return

        try:
            await self.manager.notify_payment_rejected(payment)
            await self.manager.mark_review_message(interaction, "Rejected")
        except (
            discord.Forbidden,
            discord.HTTPException,
            discord.NotFound,
            LookupError,
        ):
            await interaction.followup.send(
                "The payment was rejected, but I could not notify the target server.",
                ephemeral=True,
            )
            return
        await interaction.followup.send(
            "Payment rejected and the premium subscription has been cancelled.",
            ephemeral=True,
        )


class Premium(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.store_path = STORE_PATH
        self.store = self._load_store()
        self.pending: dict[str, dict[str, Any]] = self.store.setdefault("pending", {})
        self.payments: dict[str, dict[str, Any]] = self.store.setdefault("payments", {})
        self.subscriptions: dict[str, dict[str, Any]] = self.store.setdefault(
            "subscriptions",
            {}
        )
        self.usage: dict[str, Any] = self.store.setdefault("usage", {})
        self._hq_guild_id: int | None = None

    def _load_store(self) -> dict[str, Any]:
        if not self.store_path.exists():
            return {"pending": {}, "payments": {}, "subscriptions": {}}
        try:
            payload = json.loads(self.store_path.read_text(encoding="utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("Premium data must be an object.")
            for key in ("pending", "payments", "subscriptions", "usage"):
                if not isinstance(payload.get(key, {}), dict):
                    raise ValueError(f"Premium {key} data must be an object.")
            return payload
        except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError) as error:
            raise PremiumStorageError(
                f"Could not read premium data from {self.store_path}."
            ) from error

    def save_store(self) -> None:
        temporary_path: Path | None = None
        try:
            self.store_path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=self.store_path.parent,
                prefix="premium-",
                suffix=".tmp",
                delete=False,
            ) as temporary_file:
                temporary_path = Path(temporary_file.name)
                json.dump(
                    self.store,
                    temporary_file,
                    ensure_ascii=False,
                    indent=2,
                )
                temporary_file.flush()
                os.fsync(temporary_file.fileno())
            try:
                os.replace(temporary_path, self.store_path)
            except OSError:
                logger.warning(
                    "Atomic premium-data replace failed; retrying a direct write.",
                    exc_info=True,
                )
                with self.store_path.open("w", encoding="utf-8") as target_file:
                    json.dump(
                        self.store,
                        target_file,
                        ensure_ascii=False,
                        indent=2,
                    )
                    target_file.flush()
                    os.fsync(target_file.fileno())
                temporary_path.unlink(missing_ok=True)
                temporary_path = None
        except (OSError, TypeError, ValueError) as error:
            raise PremiumStorageError(
                f"Could not save premium data to {self.store_path}: {error}"
            ) from error
        finally:
            if temporary_path is not None and temporary_path.exists():
                temporary_path.unlink(missing_ok=True)

    @staticmethod
    def has_manager_permission(member: discord.Member) -> bool:
        return member.guild_permissions.administrator or member.guild_permissions.manage_guild

    @staticmethod
    def pending_key(guild_id: int, user_id: int) -> str:
        return f"{guild_id}:{user_id}"

    def get_pending(self, guild_id: int, user_id: int) -> dict[str, Any] | None:
        pending = self.pending.get(self.pending_key(guild_id, user_id))
        return pending if isinstance(pending, dict) else None

    def set_pending_plan(
        self,
        guild_id: int,
        user_id: int,
        plan_key: str,
        channel_id: int | None,
    ) -> None:
        self.pending[self.pending_key(guild_id, user_id)] = {
            "guild_id": guild_id,
            "user_id": user_id,
            "channel_id": channel_id,
            "plan_key": plan_key,
            "created_at": format_datetime(utc_now()),
        }
        self.save_store()

    def has_active_subscription(self, guild_id: int) -> bool:
        subscription = self.subscriptions.get(str(guild_id))
        if not isinstance(subscription, dict) or subscription.get("status") != "active":
            return False
        expires_at = parse_datetime(subscription.get("expires_at"))
        if expires_at is None:
            return subscription.get("duration_days") is None
        return expires_at > utc_now()

    def record_moderation_usage(self, guild_id: int, command_name: str) -> bool:
        if self.has_active_subscription(guild_id):
            return False
        moderation_usage = self.usage.setdefault("moderation", {})
        guild_usage = moderation_usage.setdefault(str(guild_id), {})
        guild_usage[command_name] = int(guild_usage.get(command_name, 0)) + 1
        total_usage = sum(int(value) for value in guild_usage.values())
        self.save_store()
        return total_usage > 2

    def has_feature_setup(self, guild_id: int, feature_name: str) -> bool:
        features = self.usage.setdefault("features", {})
        guild_features = features.get(str(guild_id), {})
        return isinstance(guild_features, dict) and bool(
            guild_features.get(feature_name)
        )

    def mark_feature_setup(self, guild_id: int, feature_name: str) -> None:
        features = self.usage.setdefault("features", {})
        guild_features = features.setdefault(str(guild_id), {})
        guild_features[feature_name] = True
        self.save_store()

    def make_limit_view(
        self,
        guild_id: int,
        user_id: int,
    ) -> PremiumLimitView:
        return PremiumLimitView(self, guild_id, user_id)

    async def get_hq_guild(self) -> discord.Guild | None:
        if self._hq_guild_id is not None:
            guild = self.bot.get_guild(self._hq_guild_id)
            if guild is not None:
                return guild
        try:
            invite_code = resolve_invite_code(SUPPORT_SERVER_URL)
            invite = await self.bot.fetch_invite(invite_code)
        except (ValueError, discord.NotFound, discord.HTTPException):
            return None
        if invite.guild is None:
            return None
        self._hq_guild_id = invite.guild.id
        guild = self.bot.get_guild(self._hq_guild_id)
        if guild is not None:
            return guild
        try:
            return await self.bot.fetch_guild(self._hq_guild_id)
        except (discord.Forbidden, discord.NotFound, discord.HTTPException):
            logger.error(
                "The bot is not in the headquarters server %s.",
                self._hq_guild_id,
            )
            return None

    async def ensure_hq_payment_channel(self) -> discord.TextChannel:
        hq_guild = await self.get_hq_guild()
        if hq_guild is None:
            raise LookupError("The headquarters server is unavailable.")
        channel = discord.utils.get(hq_guild.text_channels, name="payment-history")
        if channel is not None:
            return channel
        return await hq_guild.create_text_channel(
            "payment-history",
            reason="Premium payment history",
        )

    async def ensure_target_payment_channel(
        self,
        guild: discord.Guild,
    ) -> discord.TextChannel:
        channel = discord.utils.get(guild.text_channels, name="domestic-bot-payment")
        if channel is not None:
            return channel
        return await guild.create_text_channel(
            "domestic-bot-payment",
            reason="Domestic Bot premium payment notifications",
        )

    async def cog_load(self) -> None:
        for payment in self.payments.values():
            if payment.get("status") == "pending":
                self.bot.add_view(PaymentReviewView(self, payment["id"]))
        self.expiry_check.start()

    async def cog_unload(self) -> None:
        self.expiry_check.cancel()

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if (
            message.author.bot
            or message.guild is None
            or not isinstance(message.author, discord.Member)
        ):
            return
        pending = self.get_pending(message.guild.id, message.author.id)
        if (
            pending is None
            or pending.get("channel_id") != message.channel.id
            or pending.get("server_link") is None
        ):
            return
        if (
            pending.get("invalid_screenshot_notified", False)
            and (
                not message.attachments
                or message.attachments[0].content_type is None
                or not message.attachments[0].content_type.startswith("image/")
            )
        ):
            return
        if not message.attachments:
            pending["invalid_screenshot_notified"] = True
            try:
                self.save_store()
            except PremiumStorageError:
                logger.exception(
                    "Could not save invalid screenshot state for guild %s user %s.",
                    message.guild.id,
                    message.author.id,
                )
            await message.reply(
                embed=make_invalid_screenshot_embed(),
                mention_author=True,
            )
            return
        attachment = message.attachments[0]
        if attachment.content_type is None or not attachment.content_type.startswith("image/"):
            pending["invalid_screenshot_notified"] = True
            try:
                self.save_store()
            except PremiumStorageError:
                logger.exception(
                    "Could not save invalid screenshot state for guild %s user %s.",
                    message.guild.id,
                    message.author.id,
                )
            await message.reply(
                embed=make_invalid_screenshot_embed(),
                mention_author=True,
            )
            return
        plan = PREMIUM_PLAN_BY_KEY.get(pending.get("plan_key"))
        if plan is None:
            await message.reply(
                "This premium plan is no longer available. Please start again.",
                mention_author=True,
            )
            return
        try:
            image_bytes = await attachment.read()
            extracted_text = extract_payment_text(image_bytes)
        except (
            discord.HTTPException,
            ImportError,
            OSError,
            ValueError,
            RuntimeError,
            UnidentifiedImageError,
        ):
            pending["invalid_screenshot_notified"] = True
            try:
                self.save_store()
            except PremiumStorageError:
                logger.exception(
                    "Could not save invalid screenshot state for guild %s user %s.",
                    message.guild.id,
                    message.author.id,
                )
            await message.reply(
                embed=make_invalid_screenshot_embed(),
                mention_author=True,
            )
            return
        if not payment_screenshot_is_valid(extracted_text, plan):
            pending["invalid_screenshot_notified"] = True
            try:
                self.save_store()
            except PremiumStorageError:
                logger.exception(
                    "Could not save invalid screenshot state for guild %s user %s.",
                    message.guild.id,
                    message.author.id,
                )
            await message.reply(
                embed=make_invalid_screenshot_embed(),
                mention_author=True,
            )
            return

        payment_id = pending.get("payment_id") or uuid.uuid4().hex
        payment = self.payments.get(payment_id)
        if payment is None:
            owner = message.guild.owner
            if owner is None:
                try:
                    owner = await message.guild.fetch_member(message.guild.owner_id)
                except (discord.NotFound, discord.HTTPException):
                    owner = None
            if owner is None:
                await message.reply(
                    "I could not identify this server's owner. Please try again.",
                    mention_author=True,
                )
                return
            now = utc_now()
            expires_at = (
                now + timedelta(days=plan.duration_days)
                if plan.duration_days is not None
                else None
            )
            payment = {
                "id": payment_id,
                "server_id": message.guild.id,
                "server_name": message.guild.name,
                "server_link": pending["server_link"],
                "user_id": message.author.id,
                "user_tag": str(message.author),
                "owner_id": owner.id,
                "owner_tag": str(owner),
                "plan_key": plan.key,
                "price": plan.price,
                "status": "pending",
                "created_at": format_datetime(now),
                "expires_at": format_datetime(expires_at) if expires_at else None,
                "screenshot_url": attachment.url,
            }
            self.payments[payment_id] = payment
            self.subscriptions[str(message.guild.id)] = {
                "status": "active",
                "active": True,
                "plan_key": plan.key,
                "duration_days": plan.duration_days,
                "started_at": format_datetime(now),
                "expires_at": format_datetime(expires_at) if expires_at else None,
                "payment_id": payment_id,
                "expiry_reminder_sent": False,
            }
            pending["payment_id"] = payment_id
            try:
                self.save_store()
            except PremiumStorageError:
                logger.exception(
                    "Could not save premium payment %s.",
                    payment_id,
                )
                await message.reply(
                    "I could not save your payment. Please try again.",
                    mention_author=True,
                )
                return

        try:
            hq_channel = await self.ensure_hq_payment_channel()
            file = discord.File(
                io.BytesIO(image_bytes),
                filename=attachment.filename or "payment-screenshot.png",
            )
            review_view = PaymentReviewView(self, payment_id)
            self.bot.add_view(review_view)
            hq_message = await hq_channel.send(
                embed=make_payment_embed(payment),
                view=review_view,
                file=file,
            )
            payment["screenshot_url"] = hq_message.attachments[0].url
            payment["hq_message_id"] = hq_message.id
            payment["hq_channel_id"] = hq_channel.id
            try:
                self.save_store()
            except PremiumStorageError:
                logger.exception(
                    "Could not save HQ payment record %s.",
                    payment_id,
                )
                await message.reply(
                    "I could not finish submitting your payment. Please try again.",
                    mention_author=True,
                )
                return
        except (LookupError, discord.Forbidden, discord.HTTPException):
            await message.reply(
                "I could not submit the payment for review. Please try again.",
                mention_author=True,
            )
            return

        self.pending.pop(self.pending_key(message.guild.id, message.author.id), None)
        try:
            self.save_store()
        except PremiumStorageError:
            logger.exception(
                "Could not finish premium payment %s.",
                payment_id,
            )
            await message.reply(
                "I could not finish the payment submission. Please try again.",
                mention_author=True,
            )
            return
        await message.reply(
            "Payment screenshot submitted. Headquarters will review it.",
            mention_author=True,
        )

    async def mark_review_message(
        self,
        interaction: discord.Interaction,
        status: str,
    ) -> None:
        if interaction.message is None:
            return
        embed = interaction.message.embeds[0]
        embed.add_field(
            name="Review",
            value=f"**{status}** by {interaction.user}",
            inline=False,
        )
        await interaction.message.edit(embed=embed, view=None)

    async def notify_payment_approved(self, payment: dict[str, Any]) -> None:
        guild = self.bot.get_guild(payment["server_id"])
        if guild is None:
            raise LookupError("The purchased server is unavailable.")
        channel = await self.ensure_target_payment_channel(guild)
        plan = PREMIUM_PLAN_BY_KEY[payment["plan_key"]]
        expires_at = parse_datetime(payment.get("expires_at"))
        expiry_text = (
            f"<t:{int(expires_at.timestamp())}:F>"
            if expires_at is not None
            else "Never"
        )
        embed = discord.Embed(
            title="✅ PREMIUM PAYMENT APPROVED",
            description=(
                f"**Plan:** {plan_label(plan)}\n"
                f"**Activated:** <t:{int(parse_datetime(payment['created_at']).timestamp())}:F>\n"
                f"**Expires:** {expiry_text}"
            ),
            color=discord.Color.green(),
        )
        embed.add_field(
            name="Purchased By",
            value=f"{payment['user_tag']} (`{payment['user_id']}`)",
            inline=False,
        )
        await channel.send(embed=embed)

        member = guild.get_member(payment["user_id"])
        if member is not None:
            try:
                await member.send(
                    f"Your **{plan_label(plan)}** premium payment was approved for "
                    f"**{guild.name}**."
                )
            except discord.Forbidden:
                logger.warning(
                    "Could not DM premium approval to user %s.",
                    payment["user_id"],
                )

    async def notify_payment_rejected(self, payment: dict[str, Any]) -> None:
        guild = self.bot.get_guild(payment["server_id"])
        if guild is None:
            raise LookupError("The purchased server is unavailable.")
        channel = await self.ensure_target_payment_channel(guild)
        reason = payment["rejection_reason"]
        embed = discord.Embed(
            title="❌ YOUR PAYMENT HAS BEEN REJECTED",
            description=f"**Reason:** {reason}",
            color=discord.Color.red(),
        )
        await channel.send(
            content=f"<@{payment['user_id']}>",
            embed=embed,
            allowed_mentions=discord.AllowedMentions(users=True),
        )
        member = guild.get_member(payment["user_id"])
        if member is not None:
            try:
                await member.send(
                    f"Your premium payment for **{guild.name}** was rejected.\n"
                    f"**Reason:** {reason}"
                )
            except discord.Forbidden:
                logger.warning(
                    "Could not DM premium rejection to user %s.",
                    payment["user_id"],
                )

    def expiry_mentions(self, guild: discord.Guild) -> str:
        mentions = [f"<@{guild.owner_id}>"]
        for role in guild.roles:
            if role.name.casefold() in {"owner", "founder"}:
                mentions.append(role.mention)
        return " ".join(dict.fromkeys(mentions))

    async def notify_expiry(
        self,
        guild: discord.Guild,
        subscription: dict[str, Any],
        *,
        expired: bool,
    ) -> None:
        channel = await self.ensure_target_payment_channel(guild)
        plan = PREMIUM_PLAN_BY_KEY[subscription["plan_key"]]
        if expired:
            title = "YOUR PREMIUM PLAN HAS EXPIRED"
            description = "Please renew your subscription plan."
            color = discord.Color.red()
        else:
            title = "PREMIUM PLAN EXPIRING SOON"
            description = "Your premium plan will expire in 3-4 days. Please renew it."
            color = discord.Color.orange()
        embed = discord.Embed(
            title=title,
            description=f"**Plan:** {plan_label(plan)}\n{description}",
            color=color,
        )
        await channel.send(
            content=self.expiry_mentions(guild),
            embed=embed,
            allowed_mentions=discord.AllowedMentions(
                users=True,
                roles=True,
                everyone=False,
            ),
        )

    @tasks.loop(hours=1)
    async def expiry_check(self) -> None:
        now = utc_now()
        for guild_key, subscription in list(self.subscriptions.items()):
            if subscription.get("status") != "active":
                continue
            expires_at = parse_datetime(subscription.get("expires_at"))
            if expires_at is None:
                continue
            guild = self.bot.get_guild(int(guild_key))
            if guild is None:
                continue
            if expires_at <= now:
                subscription["status"] = "expired"
                subscription["active"] = False
                self.save_store()
                try:
                    await self.notify_expiry(guild, subscription, expired=True)
                except (discord.Forbidden, discord.HTTPException, LookupError):
                    logger.exception(
                        "Could not send premium expiry notification for guild %s.",
                        guild.id,
                    )
                continue
            if (
                expires_at - now <= timedelta(days=4)
                and not subscription.get("expiry_reminder_sent", False)
            ):
                subscription["expiry_reminder_sent"] = True
                self.save_store()
                try:
                    await self.notify_expiry(guild, subscription, expired=False)
                except (discord.Forbidden, discord.HTTPException, LookupError):
                    logger.exception(
                        "Could not send premium expiry reminder for guild %s.",
                        guild.id,
                    )

    @expiry_check.before_loop
    async def before_expiry_check(self) -> None:
        await self.bot.wait_until_ready()


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Premium(bot))
