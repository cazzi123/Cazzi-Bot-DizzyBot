from __future__ import annotations

import logging
import math
from collections.abc import Collection
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import discord
from discord import app_commands
from discord.ext import commands

from dizzybot.config import BotConfig
from dizzybot.contracts import (
    BaseMusicCommands,
    BasePermissionPolicy,
    BasePlayerManager,
    BasePresenter,
    BaseSettingsCommands,
    BaseSettingsRepository,
    BaseTrackResolver,
)
from dizzybot.defaults.assistant import DefaultAIChatService
from dizzybot.defaults.games import GamesMenuView, games_embed
from dizzybot.domain import RandomMusicCategory, RepeatMode, ResolveRequest, Source
from dizzybot.errors import DizzyBotError, InvalidRequestError, PlayerStateError

LOGGER = logging.getLogger(__name__)
TEXT_QUEUE_PAGE_SIZE = 10
TEXT_COMMANDS = {
    "شغل",
    "تخطي",
    "قائمة",
    "اوكف",
    "أوكف",
    "كمل",
    "مسح",
    "توقف",
    "اطلع",
    "اوامر",
    "لعبة",
    "العاب",
    "صوت",
}
SEARCH_SOURCE_CHOICES = [
    app_commands.Choice(name="Automatic", value="auto"),
    app_commands.Choice(name="YouTube", value="youtube"),
    app_commands.Choice(name="SoundCloud", value="soundcloud"),
    app_commands.Choice(name="Spotify", value="spotify"),
    app_commands.Choice(name="Apple Music", value="apple_music"),
    app_commands.Choice(name="TIDAL", value="tidal"),
    app_commands.Choice(name="Bandcamp", value="bandcamp"),
]


def parse_seek_position(value: str) -> int:
    text = value.strip()
    if not text:
        raise InvalidRequestError("A seek position is required.")
    try:
        if ":" not in text:
            seconds = int(text)
        else:
            parts = [int(part) for part in text.split(":")]
            if len(parts) not in {2, 3} or any(part < 0 for part in parts):
                raise ValueError
            if any(part >= 60 for part in parts[1:]):
                raise ValueError
            seconds = 0
            for part in parts:
                seconds = seconds * 60 + part
    except ValueError as error:
        raise InvalidRequestError("Use seconds, MM:SS, or HH:MM:SS.") from error
    if seconds < 0:
        raise InvalidRequestError("Seek position cannot be negative.")
    return seconds * 1000


class ErrorHandlingCog:
    presenter: BasePresenter

    async def cog_app_command_error(
        self, interaction: discord.Interaction[Any], error: app_commands.AppCommandError
    ) -> None:
        original = getattr(error, "original", error)
        if isinstance(original, DizzyBotError):
            await self.presenter.respond(
                interaction,
                "Cannot complete command",
                str(original),
                error=True,
                ephemeral=True,
            )
            return
        LOGGER.exception("Unhandled application command error", exc_info=original)
        await self.presenter.respond(
            interaction,
            "Unexpected error",
            "Something went wrong. Check the bot logs for details.",
            error=True,
            ephemeral=True,
        )


class DefaultMusicCommands(ErrorHandlingCog, commands.Cog, BaseMusicCommands):
    def __init__(
        self,
        resolver: BaseTrackResolver,
        players: BasePlayerManager,
        settings: BaseSettingsRepository,
        permissions: BasePermissionPolicy,
        presenter: BasePresenter,
        config: BotConfig,
        assistant: DefaultAIChatService | None = None,
    ) -> None:
        self._resolver = resolver
        self._players = players
        self._settings = settings
        self._permissions = permissions
        self.presenter = presenter
        self._config = config
        self._assistant = assistant

    async def register(self, bot: Any) -> None:
        await bot.add_cog(self)

    @staticmethod
    def _guild_id(interaction: discord.Interaction[Any]) -> int:
        if interaction.guild_id is None:
            raise InvalidRequestError("Music commands can only be used in a server.")
        return interaction.guild_id

    @staticmethod
    def _channel_id(interaction: discord.Interaction[Any]) -> int:
        if interaction.channel_id is None:
            raise InvalidRequestError("Run that command from a server text channel.")
        return interaction.channel_id

    async def _controlled_player(self, interaction: discord.Interaction[Any]) -> Any:
        guild_id = self._guild_id(interaction)
        player = await self._players.get_or_create(guild_id)
        settings = await self._settings.get(guild_id)
        self._permissions.voice_channel_for(
            interaction,
            bot_channel_id=player.channel_id(),
            settings=settings,
        )
        return player

    @app_commands.command(name="play", description="Play a track or add it to the queue")
    @app_commands.describe(
        query="Search text or a supported URL", source="Source used for text searches"
    )
    @app_commands.choices(source=SEARCH_SOURCE_CHOICES)
    async def play(
        self,
        interaction: discord.Interaction[Any],
        query: str,
        source: app_commands.Choice[str] | None = None,
    ) -> None:
        await self._queue_request(interaction, query, source, next_up=False)

    @app_commands.command(name="playnext", description="Add a song or playlist to play next")
    @app_commands.describe(
        query="Search text or a supported URL", source="Source used for text searches"
    )
    @app_commands.choices(source=SEARCH_SOURCE_CHOICES)
    async def playnext(
        self,
        interaction: discord.Interaction[Any],
        query: str,
        source: app_commands.Choice[str] | None = None,
    ) -> None:
        await self._queue_request(interaction, query, source, next_up=True)

    async def _queue_request(
        self,
        interaction: discord.Interaction[Any],
        query: str,
        source: app_commands.Choice[str] | None,
        *,
        next_up: bool,
    ) -> None:
        await interaction.response.defer(thinking=True)
        guild_id = self._guild_id(interaction)
        settings = await self._settings.get(guild_id)
        player = await self._players.get_or_create(guild_id)
        channel = self._permissions.voice_channel_for(
            interaction,
            bot_channel_id=player.channel_id(),
            settings=settings,
        )
        if not player.is_connected():
            await player.connect(channel, self._channel_id(interaction))
        chosen_source = Source(source.value) if source else Source.AUTO
        result = await self._resolver.resolve(
            ResolveRequest(
                query=query,
                source=chosen_source,
                requester_id=interaction.user.id,
                max_items=self._config.playlist_track_limit,
                default_source=settings.default_search_source,
            )
        )
        added = await player.enqueue(result, self._channel_id(interaction), next_up=next_up)
        if result.is_playlist:
            playlist_name = result.playlist.name if result.playlist else "playlist"
            detail = f"Added **{added}** tracks from **{playlist_name}**."
        else:
            detail = f"Added {self.presenter.track_description(result.tracks[0])}."
        if next_up:
            detail += " Placed at the front of the queue."
        if result.skipped_count:
            detail += f" Skipped **{result.skipped_count}** unavailable, live, or excess tracks."
        await self.presenter.respond(interaction, "Queued next" if next_up else "Queued", detail)

    @app_commands.command(name="autodj", description="Play continuous random SoundCloud music")
    @app_commands.describe(category="Choose an Iraqi, Arabic, or foreign music mix")
    @app_commands.choices(
        category=[
            app_commands.Choice(name="عراقي", value=RandomMusicCategory.IRAQI.value),
            app_commands.Choice(name="عربي", value=RandomMusicCategory.ARABIC.value),
            app_commands.Choice(name="أجنبي", value=RandomMusicCategory.FOREIGN.value),
        ]
    )
    async def autodj(
        self,
        interaction: discord.Interaction[Any],
        category: app_commands.Choice[str],
    ) -> None:
        await interaction.response.defer(thinking=True)
        guild_id = self._guild_id(interaction)
        channel_id = self._channel_id(interaction)
        settings = await self._settings.get(guild_id)
        player = await self._players.get_or_create(guild_id)
        voice_channel = self._permissions.voice_channel_for(
            interaction,
            bot_channel_id=player.channel_id(),
            settings=settings,
        )
        if not player.is_connected():
            await player.connect(voice_channel, channel_id)
        selected = RandomMusicCategory(category.value)
        added = await player.start_random_music(selected, channel_id, interaction.user.id)
        category_name = {
            RandomMusicCategory.IRAQI: "عراقي",
            RandomMusicCategory.ARABIC: "عربي",
            RandomMusicCategory.FOREIGN: "أجنبي",
        }[selected]
        await self.presenter.respond(
            interaction,
            "Random SoundCloud radio",
            f"بدأت الإذاعة العشوائية ({category_name})، وجهزت **{added}** أغانٍ. "
            "استخدم `توقف` لإنهائها.",
        )

    @app_commands.command(name="games", description="Open the game menu")
    async def games(self, interaction: discord.Interaction[Any]) -> None:
        await interaction.response.send_message(embed=games_embed(), view=GamesMenuView())

    @app_commands.command(name="join", description="Join your voice channel")
    async def join(self, interaction: discord.Interaction[Any]) -> None:
        guild_id = self._guild_id(interaction)
        settings = await self._settings.get(guild_id)
        player = await self._players.get_or_create(guild_id)
        channel = self._permissions.voice_channel_for(
            interaction, bot_channel_id=player.channel_id(), settings=settings
        )
        if player.is_connected():
            await self.presenter.respond(interaction, "Voice", "Already connected to voice.")
            return
        await player.connect(channel, self._channel_id(interaction))
        await self.presenter.respond(interaction, "Voice", f"Joined **{channel.name}**.")

    @app_commands.command(
        name="leave", description="Stop playback, clear the queue, and leave voice"
    )
    async def leave(self, interaction: discord.Interaction[Any]) -> None:
        player = await self._controlled_player(interaction)
        if not player.is_connected():
            raise PlayerStateError()
        await player.leave()
        await self.presenter.respond(
            interaction, "Disconnected", "Stopped playback and left voice."
        )

    @app_commands.command(name="pause", description="Pause playback")
    async def pause(self, interaction: discord.Interaction[Any]) -> None:
        player = await self._controlled_player(interaction)
        await player.pause()
        await self.presenter.respond(interaction, "Paused", "Playback is paused.")

    @app_commands.command(name="resume", description="Resume playback")
    async def resume(self, interaction: discord.Interaction[Any]) -> None:
        player = await self._controlled_player(interaction)
        await player.resume()
        await self.presenter.respond(interaction, "Resumed", "Playback has resumed.")

    @app_commands.command(name="skip", description="Skip the current track")
    async def skip(self, interaction: discord.Interaction[Any]) -> None:
        player = await self._controlled_player(interaction)
        track = await player.skip()
        await self.presenter.respond(
            interaction, "Skipped", self.presenter.track_description(track)
        )

    @app_commands.command(name="stop", description="Stop playback and clear upcoming tracks")
    async def stop(self, interaction: discord.Interaction[Any]) -> None:
        player = await self._controlled_player(interaction)
        await player.stop()
        await self.presenter.respond(interaction, "Stopped", "Playback and the queue were stopped.")

    @app_commands.command(name="queue", description="Show the current queue")
    async def queue(self, interaction: discord.Interaction[Any], page: int = 1) -> None:
        guild_id = self._guild_id(interaction)
        player = self._players.get(guild_id)
        if player is None:
            raise PlayerStateError("The queue is empty.")
        title, description = self.presenter.queue_page(await player.snapshot(), page)
        await self.presenter.respond(interaction, title, description)

    @app_commands.command(name="help", description="Show Cazzi BOT music commands")
    async def help(self, interaction: discord.Interaction[Any]) -> None:
        await self.presenter.respond(
            interaction,
            "مساعدة Cazzi BOT",
            "**أوامر الكتابة — كل أمر بسطر**\n"
            "• `شغل <اسم أو رابط>` — بحث SoundCloud أو تشغيل الرابط.\n"
            "• `شغل يوتيوب <اسم>` — بحث YouTube.\n"
            "• `شغل ساوندكلاود <اسم>` — بحث SoundCloud.\n"
            "• `شغل سبوتفاي <اسم>` — البحث عن أغنية Spotify.\n"
            "• `شغل عشوائي عراقي/عربي/أجنبي` — تشغيل إذاعة عشوائية.\n"
            "• `تخطي` — الانتقال للأغنية التالية.\n"
            "• `قائمة` — عرض الأغنية والقائمة القادمة.\n"
            "• `اوكف` — إيقاف مؤقت.\n"
            "• `كمل` — استئناف التشغيل.\n"
            "• `توقف` أو `مسح` — إيقاف التشغيل ومسح القائمة.\n"
            "• `اطلع` — إخراج البوت من الروم الصوتي.\n"
            "• `صوت <0-100>` — تحديد مستوى الصوت.\n"
            "• `لعبة` — فتح قائمة الألعاب الجماعية.\n"
            "• `اوامر` — عرض هذه القائمة.\n\n"
            "**بدائل Slash:** `/games` و`/play` و`/queue` و`/volume` و`/autodj`.",
            ephemeral=True,
        )

    @app_commands.command(name="nowplaying", description="Show the current track")
    async def nowplaying(self, interaction: discord.Interaction[Any]) -> None:
        guild_id = self._guild_id(interaction)
        player = self._players.get(guild_id)
        if player is None:
            raise PlayerStateError("Nothing is currently playing.")
        snapshot = await player.snapshot()
        if snapshot.current is None:
            raise PlayerStateError("Nothing is currently playing.")
        await self.presenter.respond_now_playing(interaction, snapshot)

    @app_commands.command(name="remove", description="Remove an upcoming track by queue position")
    async def remove(self, interaction: discord.Interaction[Any], position: int) -> None:
        player = await self._controlled_player(interaction)
        track = await player.remove(position)
        await self.presenter.respond(
            interaction, "Removed", self.presenter.track_description(track)
        )

    @app_commands.command(
        name="move", description="Move an upcoming track to another queue position"
    )
    async def move(
        self, interaction: discord.Interaction[Any], from_position: int, to_position: int
    ) -> None:
        player = await self._controlled_player(interaction)
        track = await player.move(from_position, to_position)
        await self.presenter.respond(
            interaction,
            "Moved",
            f"Moved **{track.title}** to position **{to_position}**.",
        )

    @app_commands.command(
        name="clear", description="Clear upcoming tracks without stopping playback"
    )
    async def clear(self, interaction: discord.Interaction[Any]) -> None:
        player = await self._controlled_player(interaction)
        count = await player.clear()
        await self.presenter.respond(interaction, "Queue cleared", f"Removed **{count}** tracks.")

    @app_commands.command(name="shuffle", description="Toggle shuffle for upcoming tracks")
    async def shuffle(self, interaction: discord.Interaction[Any]) -> None:
        player = await self._controlled_player(interaction)
        await player.shuffle()
        enabled = (await player.snapshot()).shuffle_enabled
        await self.presenter.respond(
            interaction,
            "Shuffle on" if enabled else "Shuffle off",
            "The upcoming queue was shuffled."
            if enabled
            else "The remaining queue was restored to its original order.",
        )

    @app_commands.command(name="repeat", description="Set the repeat mode")
    @app_commands.choices(
        mode=[app_commands.Choice(name=mode.value.title(), value=mode.value) for mode in RepeatMode]
    )
    async def repeat(
        self, interaction: discord.Interaction[Any], mode: app_commands.Choice[str]
    ) -> None:
        player = await self._controlled_player(interaction)
        selected = RepeatMode(mode.value)
        await player.set_repeat(selected)
        await self.presenter.respond(interaction, "Repeat", f"Repeat is now **{selected.value}**.")

    @app_commands.command(name="volume", description="Set session volume from 0 to 100")
    async def volume(self, interaction: discord.Interaction[Any], percent: int) -> None:
        player = await self._controlled_player(interaction)
        await player.set_volume(percent)
        await self.presenter.respond(interaction, "Volume", f"Volume set to **{percent}%**.")

    @app_commands.command(name="seek", description="Seek using seconds, MM:SS, or HH:MM:SS")
    async def seek(self, interaction: discord.Interaction[Any], position: str) -> None:
        player = await self._controlled_player(interaction)
        milliseconds = parse_seek_position(position)
        await player.seek(milliseconds)
        await self.presenter.respond(
            interaction, "Seeked", f"Moved to **{milliseconds // 1000} seconds**."
        )

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        """Handle the explicitly supported Arabic text aliases."""
        if message.guild is None or message.author.bot:
            return
        content = message.content.strip()
        if not content:
            return
        normalized = " ".join(content.casefold().split())
        if normalized in {"كزو تثبيت", "كزو ثبّت", "كزو ثبت"}:
            await self._set_ai_chat_channel(message)
            return
        if normalized in {"كزو فك التثبيت", "كزو الغاء التثبيت", "كزو إلغاء التثبيت"}:
            await self._clear_ai_chat_channel(message)
            return
        if self._assistant is not None:
            bot_user = message.guild.me
            if await self._assistant.handle_message(message, bot_user.id):
                return
        parts = content.split(maxsplit=1)
        command = parts[0].casefold()
        if command not in TEXT_COMMANDS:
            return
        argument = parts[1].strip() if len(parts) == 2 else ""
        channel = message.channel
        try:
            if command == "شغل":
                await self._text_play(message, argument)
            elif command in {"تخطي"}:
                player = await self._text_control_player(message)
                track = await player.skip()
                await channel.send(f"⏭️ تم التخطي: {self.presenter.track_description(track)}")
            elif command == "قائمة":
                await self._text_queue(message)
            elif command in {"اوكف", "أوكف"}:
                player = await self._text_control_player(message)
                await player.pause()
                await channel.send("⏸️ تم إيقاف الأغنية مؤقتاً.")
            elif command == "كمل":
                player = await self._text_control_player(message)
                await player.resume()
                await channel.send("▶️ استؤنف التشغيل.")
            elif command in {"مسح", "توقف"}:
                player = await self._text_control_player(message)
                await player.stop()
                await channel.send("⏹️ توقف التشغيل وتم مسح القائمة.")
            elif command == "اطلع":
                player = await self._text_control_player(message)
                await player.leave()
                await channel.send("👋 غادرت الروم الصوتي.")
            elif command == "اوامر":
                await channel.send(
                    "🎵 **أوامر Cazzi BOT**\n"
                    "`شغل <اسم أو رابط>` — بحث SoundCloud أو تشغيل الرابط.\n"
                    "`شغل يوتيوب <اسم>` — بحث YouTube.\n"
                    "`شغل ساوندكلاود <اسم>` — بحث SoundCloud.\n"
                    "`شغل سبوتفاي <اسم>` — البحث عن أغنية Spotify.\n"
                    "`شغل عشوائي <عراقي/عربي/أجنبي>` — إذاعة عشوائية.\n"
                    "`تخطي` — الانتقال للأغنية التالية.\n"
                    "`قائمة` — عرض الأغنية والقادمة.\n"
                    "`اوكف` — إيقاف مؤقت.\n"
                    "`كمل` — استئناف التشغيل.\n"
                    "`توقف` أو `مسح` — إيقاف ومسح القائمة.\n"
                    "`اطلع` — مغادرة الروم الصوتي.\n"
                    "`صوت <0-100>` — ضبط مستوى الصوت.\n"
                    "`لعبة` — قائمة الألعاب الجماعية.\n"
                    "`كزو تثبيت` — تثبيت دردشة الذكاء الاصطناعي في هذا الروم (للمشرف).\n"
                    "`كزو فك التثبيت` — إلغاء ربط روم الدردشة (للمشرف).\n"
                    "`كزو <سؤالك>` أو منشن البوت — محادثة كزو في الروم المثبّت.\n"
                    "`اوامر` — عرض هذه القائمة."
                )
            elif command in {"لعبة", "العاب"}:
                await channel.send(embed=games_embed(), view=GamesMenuView())
            elif command == "صوت":
                await self._text_volume(message, argument)
        except DizzyBotError as error:
            await channel.send(f"⚠️ {error}")
        except discord.HTTPException:
            LOGGER.warning("Could not send a text-command response in guild %s", message.guild.id)
        except Exception:
            LOGGER.exception("Arabic music command failed in guild %s", message.guild.id)
            try:
                await channel.send("⚠️ حدث خطأ أثناء تنفيذ الأمر. حاول مرة أخرى بعد قليل.")
            except discord.HTTPException:
                LOGGER.warning("Could not send the text-command error response")

    @staticmethod
    def _can_manage_ai_channel(message: discord.Message) -> bool:
        return isinstance(message.author, discord.Member) and (
            message.author.guild_permissions.manage_guild
            or message.author.guild_permissions.administrator
        )

    async def _set_ai_chat_channel(self, message: discord.Message) -> None:
        if not self._can_manage_ai_channel(message):
            await message.reply(
                "هذا الإعداد للمشرفين بس. خلّ المسؤول يثبت الروم، مو كلمن يجي يعبث 😏",
                mention_author=False,
                allowed_mentions=discord.AllowedMentions.none(),
            )
            return
        if message.guild is None:
            return
        if self._assistant is None:
            await message.reply(
                "ميزة الدردشة غير مفعلة بعد؛ أضف مفتاح الذكاء الاصطناعي أولاً.",
                mention_author=False,
                allowed_mentions=discord.AllowedMentions.none(),
            )
            return
        try:
            await self._assistant.bind_channel(message)
        except discord.Forbidden:
            await message.reply(
                "ما أقدر أثبت الرسالة. أعطني صلاحية Manage Messages وRead Message History "
                "بهذا الروم.",
                mention_author=False,
                allowed_mentions=discord.AllowedMentions.none(),
            )
            return
        except discord.HTTPException:
            LOGGER.exception("Could not pin Kazo chat channel in guild %d", message.guild.id)
            await message.reply(
                "ما كدرت أثبت الروم هالمرة؛ تأكد من صلاحيات البوت وحاول مرة ثانية.",
                mention_author=False,
                allowed_mentions=discord.AllowedMentions.none(),
            )
            return
        await message.reply(
            "✅ ثبتّ هذا الروم لدردشة كزو. من هسه أجاوب هنا فقط إذا ناديتوني بـ«كزو» أو منشن.",
            mention_author=False,
            allowed_mentions=discord.AllowedMentions.none(),
        )

    async def _clear_ai_chat_channel(self, message: discord.Message) -> None:
        if not self._can_manage_ai_channel(message):
            await message.reply(
                "هذا الإعداد للمشرفين بس. خَلّ المسؤول يفك التثبيت إذا يريد 😏",
                mention_author=False,
                allowed_mentions=discord.AllowedMentions.none(),
            )
            return
        if message.guild is None:
            return
        if self._assistant is None:
            return
        try:
            removed = await self._assistant.unbind_channel(message.guild)
        except discord.Forbidden:
            await message.reply(
                "ما أقدر أقرأ الرسائل المثبتة. أعطني صلاحية Read Message History في رومات السيرفر.",
                mention_author=False,
                allowed_mentions=discord.AllowedMentions.none(),
            )
            return
        except discord.HTTPException:
            LOGGER.exception("Could not unpin Kazo chat channel in guild %d", message.guild.id)
            await message.reply(
                "ما كدرت أفك التثبيت هالمرة؛ جرّب مرة ثانية بعد ما تتأكد من الصلاحيات.",
                mention_author=False,
                allowed_mentions=discord.AllowedMentions.none(),
            )
            return
        if not removed:
            await message.reply(
                "ماكو روم دردشة مثبت حالياً.",
                mention_author=False,
                allowed_mentions=discord.AllowedMentions.none(),
            )
            return
        await message.reply(
            "تم فك تثبيت روم كزو؛ ما راح أجاوب دردشة الذكاء الاصطناعي بأي روم "
            "إلى أن تثبّت واحد جديد.",
            mention_author=False,
            allowed_mentions=discord.AllowedMentions.none(),
        )

    async def _text_play(self, message: discord.Message, argument: str) -> None:
        if message.guild is None:
            raise InvalidRequestError("هذه الأوامر تعمل داخل السيرفر فقط.")
        if not argument:
            await message.channel.send("اكتب اسم الأغنية أو رابطها بعد الأمر `شغل`.")
            return

        requested_source = Source.AUTO
        query = argument
        lowered = argument.casefold()
        source_prefixes = (
            ("يوتيوب ", Source.YOUTUBE),
            ("ساوندكلاود ", Source.SOUNDCLOUD),
            ("سبوتفاي ", Source.SPOTIFY),
            ("سبوتيفاي ", Source.SPOTIFY),
            ("spotify ", Source.SPOTIFY),
        )
        for prefix, source in source_prefixes:
            if lowered.startswith(prefix):
                requested_source = source
                query = argument[len(prefix) :].strip()
                break

        random_category = self._random_music_category(argument)
        if random_category is None and lowered in {
            "عشوائي",
            "عشوائية",
            "عشوائيه",
            "random",
        }:
            await message.channel.send(
                "اختر فئة: `شغل عشوائي عراقي` أو `شغل عشوائي عربي` أو `شغل عشوائي أجنبي`."
            )
            return
        if random_category is not None:
            status = await message.channel.send("🎲 أبحث عن أغاني عشوائية في SoundCloud...")
            guild_id = message.guild.id
            settings = await self._settings.get(guild_id)
            player = await self._players.get_or_create(guild_id)
            actor = SimpleNamespace(guild=message.guild, user=message.author)
            voice_channel = self._permissions.voice_channel_for(
                actor,
                bot_channel_id=player.channel_id(),
                settings=settings,
            )
            if not player.is_connected():
                await player.connect(voice_channel, message.channel.id)
            added = await player.start_random_music(
                random_category,
                message.channel.id,
                message.author.id,
            )
            category_name = {
                RandomMusicCategory.IRAQI: "عراقي",
                RandomMusicCategory.ARABIC: "عربي",
                RandomMusicCategory.FOREIGN: "أجنبي",
            }[random_category]
            await status.edit(
                content=(
                    f"✅ بدأت إذاعة SoundCloud العشوائية ({category_name})، "
                    f"وتم تجهيز {added} أغانٍ. أكتب `توقف` لإيقافها."
                )
            )
            return

        if not query:
            await message.channel.send("اكتب اسم الأغنية أو رابطها بعد تحديد المصدر.")
            return

        status = await message.channel.send("🔎 جاري البحث وتجهيز الصوت...")
        guild_id = message.guild.id
        settings = await self._settings.get(guild_id)
        player = await self._players.get_or_create(guild_id)
        actor = SimpleNamespace(guild=message.guild, user=message.author)
        voice_channel = self._permissions.voice_channel_for(
            actor,
            bot_channel_id=player.channel_id(),
            settings=settings,
        )
        if not player.is_connected():
            await player.connect(voice_channel, message.channel.id)
        result = await self._resolver.resolve(
            ResolveRequest(
                query=query,
                source=requested_source,
                requester_id=message.author.id,
                max_items=self._config.playlist_track_limit,
                default_source=Source.SOUNDCLOUD,
            )
        )
        added = await player.enqueue(result, message.channel.id)
        if result.is_playlist:
            playlist_name = result.playlist.name if result.playlist else "قائمة تشغيل"
            response = f"✅ أضفت **{added}** مقطعاً من **{playlist_name}** إلى قائمة التشغيل."
        else:
            response = (
                f"✅ أضيفت إلى قائمة التشغيل: {self.presenter.track_description(result.tracks[0])}"
            )
        if result.skipped_count:
            response += f"\nتم تجاوز {result.skipped_count} مقاطع غير متاحة."
        await status.edit(content=response)

    @staticmethod
    def _random_music_category(argument: str) -> RandomMusicCategory | None:
        words = argument.casefold().split()
        if not words:
            return None
        random_words = {"عشوائي", "عشوائية", "عشوائيه", "random"}
        category_words = {
            "عراقي": RandomMusicCategory.IRAQI,
            "عراقية": RandomMusicCategory.IRAQI,
            "عراقيه": RandomMusicCategory.IRAQI,
            "العراقية": RandomMusicCategory.IRAQI,
            "iraqi": RandomMusicCategory.IRAQI,
            "عربي": RandomMusicCategory.ARABIC,
            "عربية": RandomMusicCategory.ARABIC,
            "عربيه": RandomMusicCategory.ARABIC,
            "العربية": RandomMusicCategory.ARABIC,
            "arabic": RandomMusicCategory.ARABIC,
            "اجنبي": RandomMusicCategory.FOREIGN,
            "أجنبي": RandomMusicCategory.FOREIGN,
            "اجنبية": RandomMusicCategory.FOREIGN,
            "أجنبية": RandomMusicCategory.FOREIGN,
            "اجنبيه": RandomMusicCategory.FOREIGN,
            "أجنبيه": RandomMusicCategory.FOREIGN,
            "foreign": RandomMusicCategory.FOREIGN,
            "english": RandomMusicCategory.FOREIGN,
        }
        removable_words = random_words | {
            "اغاني",
            "أغاني",
            "اغنية",
            "أغنية",
            "موسيقى",
            "songs",
            "song",
            "music",
        }
        category_request = [word for word in words if word not in removable_words]
        if len(category_request) == 1:
            return category_words.get(category_request[0])
        return None

    async def _text_control_player(self, message: discord.Message) -> Any:
        if message.guild is None:
            raise InvalidRequestError("هذه الأوامر تعمل داخل السيرفر فقط.")
        player = self._players.get(message.guild.id)
        if player is None:
            raise PlayerStateError("لا توجد أغنية قيد التشغيل حالياً.")
        settings = await self._settings.get(message.guild.id)
        self._permissions.voice_channel_for(
            SimpleNamespace(guild=message.guild, user=message.author),
            bot_channel_id=player.channel_id(),
            settings=settings,
        )
        return player

    async def _text_queue(self, message: discord.Message) -> None:
        player = await self._text_control_player(message)
        snapshot = await player.snapshot()
        pages = max(1, math.ceil(len(snapshot.upcoming) / TEXT_QUEUE_PAGE_SIZE))
        _title, description = self.presenter.queue_page(snapshot, 1)
        embed = discord.Embed(title="🎶 قائمة التشغيل", description=description)
        if pages > 1:
            embed.set_footer(text=f"الصفحة 1 من {pages} — استخدم /queue للتنقل بين الصفحات")
        await message.channel.send(embed=embed)

    async def _text_volume(self, message: discord.Message, argument: str) -> None:
        if not argument.isdecimal():
            await message.channel.send("استخدم `صوت 80` مثلاً، والرقم يجب أن يكون بين 0 و100.")
            return
        volume = int(argument)
        if not 0 <= volume <= 100:
            await message.channel.send("مستوى الصوت يجب أن يكون بين 0 و100.")
            return
        player = await self._text_control_player(message)
        await player.set_volume(volume)
        await message.channel.send(f"🔊 تم ضبط الصوت على **{volume}%**.")

    @commands.Cog.listener()
    async def on_voice_state_update(
        self,
        member: discord.Member,
        before: discord.VoiceState,
        after: discord.VoiceState,
    ) -> None:
        del before, after
        player = self._players.get(member.guild.id)
        if player is None or player.channel_id() is None:
            return
        channel_id = player.channel_id()
        if channel_id is None:
            return
        channel = member.guild.get_channel(channel_id)
        if isinstance(channel, (discord.VoiceChannel, discord.StageChannel)):
            await player.update_human_presence(any(not item.bot for item in channel.members))


class DefaultSettingsCommands(
    ErrorHandlingCog,
    commands.GroupCog,
    BaseSettingsCommands,
    group_name="settings",
    group_description="View or change server music settings",
):
    def __init__(
        self,
        settings: BaseSettingsRepository,
        players: BasePlayerManager,
        permissions: BasePermissionPolicy,
        presenter: BasePresenter,
        available_sources: Collection[Source],
    ) -> None:
        self._settings = settings
        self._players = players
        self._permissions = permissions
        self.presenter = presenter
        self._available_sources = frozenset(available_sources)

    async def register(self, bot: Any) -> None:
        await bot.add_cog(self)

    def _guild_id(self, interaction: discord.Interaction[Any]) -> int:
        self._permissions.ensure_manage_guild(interaction)
        return self._server_id(interaction)

    @staticmethod
    def _server_id(interaction: discord.Interaction[Any]) -> int:
        if interaction.guild_id is None:
            raise InvalidRequestError("Settings can only be changed in a server.")
        return interaction.guild_id

    async def _save(self, settings: Any) -> None:
        saved = await self._settings.save(settings)
        player = self._players.get(saved.guild_id)
        if player is not None:
            await player.update_settings(saved)

    @app_commands.command(name="show", description="Show this server's music settings")
    async def show(self, interaction: discord.Interaction[Any]) -> None:
        settings = await self._settings.get(self._guild_id(interaction))
        dj_role = f"<@&{settings.dj_role_id}>" if settings.dj_role_id else "Not configured"
        description = (
            f"Default volume: **{settings.default_volume}%**\n"
            f"Empty/idle timeout: **{settings.idle_timeout_seconds}s**\n"
            f"24/7 mode: **{'Enabled' if settings.stay_connected else 'Disabled'}**\n"
            f"DJ role: **{dj_role}**\n"
            f"Search provider: **{settings.default_search_source.value}**"
        )
        await self.presenter.respond(interaction, "Server settings", description, ephemeral=True)

    @app_commands.command(name="volume", description="Set the default session volume")
    async def volume(self, interaction: discord.Interaction[Any], percent: int) -> None:
        if not 0 <= percent <= 100:
            raise InvalidRequestError("Volume must be between 0 and 100.")
        settings = await self._settings.get(self._guild_id(interaction))
        await self._save(replace(settings, default_volume=percent))
        await self.presenter.respond(
            interaction, "Settings saved", f"Default volume is **{percent}%**.", ephemeral=True
        )

    @app_commands.command(
        name="idle-timeout", description="Set empty or idle voice disconnect time in seconds"
    )
    async def idle_timeout(self, interaction: discord.Interaction[Any], seconds: int) -> None:
        if not 30 <= seconds <= 86400:
            raise InvalidRequestError("Idle timeout must be between 30 and 86400 seconds.")
        settings = await self._settings.get(self._guild_id(interaction))
        await self._save(replace(settings, idle_timeout_seconds=seconds))
        await self.presenter.respond(
            interaction,
            "Settings saved",
            f"Empty/idle timeout is **{seconds}s**.",
            ephemeral=True,
        )

    @app_commands.command(name="24-7", description="Stay connected when nobody is listening")
    async def twenty_four_seven(self, interaction: discord.Interaction[Any], enabled: bool) -> None:
        guild_id = self._server_id(interaction)
        settings = await self._settings.get(guild_id)
        self._permissions.ensure_dj(interaction, settings)
        await self._save(replace(settings, stay_connected=enabled))
        state = "enabled" if enabled else "disabled"
        await self.presenter.respond(
            interaction,
            "24/7 mode",
            f"24/7 mode is now **{state}**.",
            ephemeral=True,
        )

    @app_commands.command(name="dj-role", description="Set the role allowed to control remotely")
    async def dj_role(self, interaction: discord.Interaction[Any], role: discord.Role) -> None:
        settings = await self._settings.get(self._guild_id(interaction))
        await self._save(replace(settings, dj_role_id=role.id))
        await self.presenter.respond(
            interaction, "Settings saved", f"DJ role set to {role.mention}.", ephemeral=True
        )

    @app_commands.command(name="search-provider", description="Set the default text-search source")
    @app_commands.choices(
        source=[
            app_commands.Choice(name="YouTube", value="youtube"),
            app_commands.Choice(name="SoundCloud", value="soundcloud"),
            app_commands.Choice(name="Spotify", value="spotify"),
            app_commands.Choice(name="Apple Music", value="apple_music"),
            app_commands.Choice(name="TIDAL", value="tidal"),
            app_commands.Choice(name="Bandcamp", value="bandcamp"),
        ]
    )
    async def search_provider(
        self, interaction: discord.Interaction[Any], source: app_commands.Choice[str]
    ) -> None:
        selected = Source(source.value)
        if selected not in self._available_sources:
            setup = {
                Source.SPOTIFY: "SPOTIFY_CLIENT_ID and SPOTIFY_CLIENT_SECRET",
                Source.TIDAL: "TIDAL_TOKEN",
            }.get(selected)
            detail = f" Provide {setup} first." if setup else ""
            raise InvalidRequestError(
                f"{selected.value.replace('_', ' ').title()} is not configured.{detail}"
            )
        settings = await self._settings.get(self._guild_id(interaction))
        await self._save(replace(settings, default_search_source=selected))
        await self.presenter.respond(
            interaction,
            "Settings saved",
            f"Default search provider is **{selected.value}**.",
            ephemeral=True,
        )

    @app_commands.command(name="reset", description="Reset all server music settings")
    async def reset(self, interaction: discord.Interaction[Any]) -> None:
        guild_id = self._guild_id(interaction)
        settings = await self._settings.reset(guild_id)
        player = self._players.get(guild_id)
        if player is not None:
            await player.update_settings(settings)
        await self.presenter.respond(
            interaction,
            "Settings reset",
            "All server settings use deployment defaults.",
            ephemeral=True,
        )
