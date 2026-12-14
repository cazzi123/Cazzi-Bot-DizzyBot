"""A small, channel-scoped AI chat assistant with bounded per-user memory."""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections import OrderedDict, deque
from typing import Any

import aiohttp
import discord

from dizzybot.config import AIConfig

LOGGER = logging.getLogger(__name__)
OPENAI_RESPONSES_URL = "https://api.openai.com/v1/responses"
GROQ_RESPONSES_URL = "https://api.groq.com/openai/v1/responses"
MAX_MESSAGE_CHARS = 1200
MAX_ACTIVE_SESSIONS = 500
PIN_MARKER = "dizzybot:kazo-ai-chat:v1"
PERSONA_INSTRUCTIONS = (
    "أنت كزو، مساعد دردشة عراقي يتكلم باللهجة العراقية وباختصار. "
    "شخصيتك مشاكسة ولسانك لاذع: استخدم طقطقة خفيفة وإهانة فكاهية بسيطة على السائل "
    "من دون كراهية أو استهداف صفات شخصية، لكن أعطِ الحل المفيد بوضوح. "
    "إذا كانت المشكلة حساسة أو خطيرة، أوقف المزاح وكن جاداً ولطيفاً. "
    "لا تخترع معلومات؛ إذا نقصك شيء اسأل سؤالاً واحداً واضحاً. "
    "اجعل الرد موجزاً وسهل التطبيق، ولا تستخدم أكثر من خطوات قليلة إلا إذا طلب المستخدم ذلك."
)


class AIProviderError(RuntimeError):
    """A sanitized provider error that is safe to include in operational logs."""

    def __init__(self, provider: str, status: int, code: str | None = None) -> None:
        super().__init__(f"AI provider request failed with HTTP {status}")
        self.provider = provider
        self.status = status
        self.code = code


class DefaultAIChatService:
    def __init__(self, config: AIConfig) -> None:
        self._config = config
        self._history: OrderedDict[tuple[int, int, int], deque[dict[str, str]]] = OrderedDict()
        self._last_request: dict[tuple[int, int, int], float] = {}
        self._locks: dict[tuple[int, int, int], asyncio.Lock] = {}

    @staticmethod
    def _is_binding_pin(message: discord.Message, bot_user_id: int) -> bool:
        return message.author.id == bot_user_id and any(
            embed.footer.text == PIN_MARKER for embed in message.embeds
        )

    @staticmethod
    def _binding_embed() -> discord.Embed:
        embed = discord.Embed(
            title="💬 دردشة كزو",
            description="اكتب `كزو` قبل سؤالك أو منشن البوت حتى أرد هنا.",
            color=discord.Color.blurple(),
        )
        embed.set_footer(text=PIN_MARKER)
        return embed

    async def bind_channel(self, message: discord.Message) -> None:
        """Pin a marker in this channel and remove older markers in the same server."""
        if message.guild is None:
            return
        bot_user_id = message.guild.me.id
        for channel in message.guild.text_channels:
            try:
                pins = await channel.pins()
            except discord.Forbidden:
                continue
            for pin in pins:
                if self._is_binding_pin(pin, bot_user_id):
                    await pin.delete()

        marker = await message.channel.send(embed=self._binding_embed())
        try:
            await marker.pin(reason="Selected as the Kazo AI chat channel")
        except discord.HTTPException:
            await marker.delete()
            raise

    async def unbind_channel(self, guild: discord.Guild) -> int:
        """Remove all Kazo AI channel markers in a server and return their count."""
        removed = 0
        bot_user_id = guild.me.id
        for channel in guild.text_channels:
            try:
                pins = await channel.pins()
            except discord.Forbidden:
                continue
            for pin in pins:
                if self._is_binding_pin(pin, bot_user_id):
                    await pin.delete()
                    removed += 1
        return removed

    async def _is_bound(self, message: discord.Message, bot_user_id: int) -> bool:
        channel = message.channel
        pins_method = getattr(channel, "pins", None)
        if pins_method is None:
            return False
        try:
            pins = await pins_method()
        except discord.HTTPException:
            LOGGER.warning("Could not read pinned messages in AI chat channel %d", channel.id)
            return False
        return any(self._is_binding_pin(pin, bot_user_id) for pin in pins)

    @staticmethod
    def _query_for(message: discord.Message, bot_user_id: int | None) -> str | None:
        content = message.content.strip()
        mentioned = bot_user_id is not None and bot_user_id in message.raw_mentions
        content = re.sub(r"<@!?\d+>", "", content).strip()

        if not mentioned:
            if not content.startswith("كزو"):
                return None
            if len(content) > 3 and not (content[3].isspace() or content[3] in "،:!؟,.؟"):
                return None
            content = content[3:].strip(" \t\r\n،:!,.")

        return content[:MAX_MESSAGE_CHARS]

    def _history_for(self, key: tuple[int, int, int]) -> deque[dict[str, str]]:
        history = self._history.get(key)
        if history is None:
            history = deque(maxlen=self._config.history_messages)
            self._history[key] = history
        self._history.move_to_end(key)
        while len(self._history) > MAX_ACTIVE_SESSIONS:
            self._history.popitem(last=False)
        return history

    async def _request(self, messages: list[dict[str, str]]) -> str:
        provider = self._config.provider
        is_groq = provider == "groq"
        api_key = self._config.groq_api_key if is_groq else self._config.api_key
        if api_key is None:
            raise RuntimeError("AI API key is not configured")

        payload = {
            "model": self._config.model
            or ("openai/gpt-oss-20b" if is_groq else "gpt-4o-mini"),
            "instructions": PERSONA_INSTRUCTIONS,
            "input": messages,
            "max_output_tokens": self._config.max_output_tokens,
        }
        if not is_groq:
            payload["store"] = False
        endpoint = GROQ_RESPONSES_URL if is_groq else OPENAI_RESPONSES_URL
        timeout = aiohttp.ClientTimeout(total=30)
        headers = {
            "Authorization": f"Bearer {api_key.get_secret_value()}",
            "Content-Type": "application/json",
        }
        async with aiohttp.ClientSession(timeout=timeout, trust_env=False) as session:
            async with session.post(endpoint, json=payload, headers=headers) as response:
                if response.status >= 400:
                    error_code: str | None = None
                    try:
                        error_payload: Any = await response.json(content_type=None)
                    except (aiohttp.ClientError, TypeError, ValueError):
                        error_payload = None
                    if isinstance(error_payload, dict):
                        error = error_payload.get("error")
                        if isinstance(error, dict):
                            code = error.get("code")
                            if isinstance(code, str):
                                error_code = code[:80]
                    LOGGER.warning(
                        "%s Responses API returned HTTP %d (code=%s)",
                        provider,
                        response.status,
                        error_code or "unknown",
                    )
                    raise AIProviderError(provider, response.status, error_code)
                data: dict[str, Any] = await response.json()

        output: list[str] = []
        for item in data.get("output", []):
            if not isinstance(item, dict) or item.get("type") != "message":
                continue
            for part in item.get("content", []):
                if isinstance(part, dict) and part.get("type") == "output_text":
                    text = part.get("text")
                    if isinstance(text, str) and text.strip():
                        output.append(text.strip())
        result = "\n".join(output).strip()
        if not result:
            raise RuntimeError("AI provider returned no text")
        return result

    async def handle_message(self, message: discord.Message, bot_user_id: int | None) -> bool:
        """Reply when addressed in the configured channel; return if this service handled it."""
        if not self._config.configured or message.guild is None or message.author.bot:
            return False

        query = self._query_for(message, bot_user_id)
        if query is None:
            return False
        if not await self._is_bound(message, bot_user_id or 0):
            return False
        if not query:
            await message.reply(
                "ها شتريد؟ لا تخلي «كزو» زينة بالرسالة، اكتب سؤالك وخلّيني أشتغل 😏",  # noqa: RUF001
                mention_author=False,
                allowed_mentions=discord.AllowedMentions.none(),
            )
            return True

        key = (message.guild.id, message.channel.id, message.author.id)
        now = time.monotonic()
        previous_request = self._last_request.get(key)
        if previous_request is not None and now - previous_request < self._config.cooldown_seconds:
            return True
        self._last_request[key] = now
        lock = self._locks.setdefault(key, asyncio.Lock())

        async with lock:
            history = self._history_for(key)
            input_messages = [*history, {"role": "user", "content": query}]
            input_messages = input_messages[-self._config.history_messages :]
            try:
                reply = await self._request(input_messages)
            except AIProviderError as exc:
                LOGGER.warning(
                    "%s rejected AI request with HTTP %d (code=%s)",
                    exc.provider,
                    exc.status,
                    exc.code or "unknown",
                )
                if exc.status == 429:
                    if exc.provider == "groq":
                        error_message = (
                            "وصلنا حد الاستخدام المجاني لخدمة الذكاء مؤقتاً. انتظر تجدد الحد "
                            "وجرّب مرة ثانية؛ ما تحتاج تضيف بطاقة."
                        )
                    else:
                        error_message = (
                            "خدمة OpenAI رفضت الطلب بسبب الرصيد أو حد الاستخدام. راجع إعدادات API "
                            "والفوترة ثم جرّب مرة ثانية."
                        )
                elif exc.status == 401:
                    variable = "GROQ_API_KEY" if exc.provider == "groq" else "OPENAI_API_KEY"
                    error_message = f"مفتاح {exc.provider} غير مقبول. راجع متغير {variable} في Vercel."
                else:
                    error_message = (
                        "خدمة الذكاء رفضت الطلب هالمرة. جرّب بعد شوي، وإذا استمر الخلل "
                        "راجع سجلات Vercel."
                    )
                await message.reply(
                    error_message,
                    mention_author=False,
                    allowed_mentions=discord.AllowedMentions.none(),
                )
                return True
            except (aiohttp.ClientError, TimeoutError, RuntimeError):
                LOGGER.exception("AI chat request failed for guild %d", message.guild.id)
                await message.reply(
                    "تعطّل الاتصال بالذكاء الاصطناعي هالمرة. جرّب بعد شوي، لا تحمّلني فوق طاقتي 😅",
                    mention_author=False,
                    allowed_mentions=discord.AllowedMentions.none(),
                )
                return True

            history.append({"role": "user", "content": query})
            history.append({"role": "assistant", "content": reply})
            self._history.move_to_end(key)
            await message.reply(
                reply[:1900],
                mention_author=False,
                allowed_mentions=discord.AllowedMentions.none(),
            )
        return True
