from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import discord
import pytest

from dizzybot.config import AIConfig
from dizzybot.defaults.assistant import PIN_MARKER, DefaultAIChatService


class FakePin:
    def __init__(self, channel: FakeChannel | None = None) -> None:
        self.author = SimpleNamespace(id=99)
        self.embeds = [SimpleNamespace(footer=SimpleNamespace(text=PIN_MARKER))]
        self.channel = channel
        self.deleted = False
        self.is_pinned = False

    async def delete(self) -> None:
        self.deleted = True
        if self.channel is not None and self in self.channel.pinned:
            self.channel.pinned.remove(self)

    async def pin(self, **_kwargs: Any) -> None:
        self.is_pinned = True
        if self.channel is not None and self not in self.channel.pinned:
            self.channel.pinned.append(self)


class FakeChannel:
    def __init__(self, channel_id: int = 42) -> None:
        self.id = channel_id
        self.pinned: list[FakePin] = []
        self.sent: list[FakePin] = []

    async def pins(self) -> list[FakePin]:
        return self.pinned.copy()

    async def send(self, *, embed: discord.Embed) -> FakePin:
        assert embed.footer.text == PIN_MARKER
        pin = FakePin(self)
        self.sent.append(pin)
        return pin


class HiddenChannel(FakeChannel):
    async def pins(self) -> list[FakePin]:
        raise discord.Forbidden(
            SimpleNamespace(status=403, reason="Forbidden", headers={}), "missing permission"
        )


def fake_message(
    content: str,
    *,
    channel_id: int = 42,
    mentions: list[int] | None = None,
    guild_id: int = 7,
    author_id: int = 9,
    bound: bool = True,
) -> SimpleNamespace:
    channel = FakeChannel(channel_id)
    if bound:
        channel.pinned.append(FakePin(channel))
    message = SimpleNamespace(
        content=content,
        raw_mentions=mentions or [],
        guild=SimpleNamespace(id=guild_id),
        channel=channel,
        author=SimpleNamespace(id=author_id, bot=False),
        replies=[],
    )

    async def reply(text: str, **_kwargs: Any) -> None:
        message.replies.append(text)

    message.reply = reply
    return message


@pytest.mark.asyncio
async def test_ai_chat_is_channel_scoped_and_keeps_last_ten_messages() -> None:
    service = DefaultAIChatService(
        AIConfig(api_key="test-key", history_messages=4, cooldown_seconds=0)
    )
    sent_inputs: list[list[dict[str, str]]] = []

    async def request(messages: list[dict[str, str]]) -> str:
        sent_inputs.append(messages.copy())
        return f"reply {len(sent_inputs)}"

    service._request = request  # type: ignore[method-assign]

    assert not await service.handle_message(fake_message("كزو hi", channel_id=41, bound=False), 99)
    assert not await service.handle_message(fake_message("ordinary chat"), 99)
    assert await service.handle_message(fake_message("كزو السؤال الأول"), 99)
    assert await service.handle_message(fake_message("<@!99> السؤال الثاني", mentions=[99]), 99)
    assert await service.handle_message(fake_message("كزو السؤال الثالث"), 99)

    assert sent_inputs[0] == [{"role": "user", "content": "السؤال الأول"}]
    assert sent_inputs[1] == [
        {"role": "user", "content": "السؤال الأول"},
        {"role": "assistant", "content": "reply 1"},
        {"role": "user", "content": "السؤال الثاني"},
    ]
    assert sent_inputs[2] == [
        {"role": "assistant", "content": "reply 1"},
        {"role": "user", "content": "السؤال الثاني"},
        {"role": "assistant", "content": "reply 2"},
        {"role": "user", "content": "السؤال الثالث"},
    ]


@pytest.mark.asyncio
async def test_ai_chat_uses_separate_histories_and_handles_empty_mention() -> None:
    service = DefaultAIChatService(AIConfig(api_key="test-key", cooldown_seconds=0))
    sent_inputs: list[list[dict[str, str]]] = []

    async def request(messages: list[dict[str, str]]) -> str:
        sent_inputs.append(messages.copy())
        return "جواب منفصل"

    service._request = request  # type: ignore[method-assign]

    mention = fake_message("<@99>", mentions=[99])
    assert await service.handle_message(mention, 99)
    assert mention.replies and "شتريد" in mention.replies[0]

    other_member = fake_message("كزو سؤال العضو الثاني", author_id=10)
    assert await service.handle_message(other_member, 99)
    assert sent_inputs == [[{"role": "user", "content": "سؤال العضو الثاني"}]]


def test_kazo_trigger_requires_a_word_boundary() -> None:
    service = DefaultAIChatService(AIConfig(api_key="test-key"))

    assert service._query_for(fake_message("كزو، وين الحل؟"), 99) == "وين الحل؟"
    assert service._query_for(fake_message("كزوكلام"), 99) is None
    assert service._query_for(fake_message("<@99> جاوبني", mentions=[99]), 99) == "جاوبني"


@pytest.mark.asyncio
async def test_binding_pin_survives_as_discord_channel_marker() -> None:
    service = DefaultAIChatService(AIConfig(api_key="test-key"))
    channel = FakeChannel()
    old_pin = FakePin(channel)
    channel.pinned.append(old_pin)
    guild = SimpleNamespace(me=SimpleNamespace(id=99), text_channels=[channel])
    message = SimpleNamespace(guild=guild, channel=channel)

    await service.bind_channel(message)

    assert old_pin.deleted
    assert len(channel.sent) == 1 and channel.sent[0].is_pinned
    assert await service._is_bound(fake_message("كزو سؤال"), 99)
    assert await service.unbind_channel(guild) == 1
    assert not channel.pinned


@pytest.mark.asyncio
async def test_binding_skips_channels_the_bot_cannot_read() -> None:
    service = DefaultAIChatService(AIConfig(api_key="test-key"))
    hidden_channel = HiddenChannel(12)
    selected_channel = FakeChannel(42)
    guild = SimpleNamespace(
        me=SimpleNamespace(id=99), text_channels=[hidden_channel, selected_channel]
    )
    message = SimpleNamespace(guild=guild, channel=selected_channel)

    await service.bind_channel(message)

    assert selected_channel.sent[0].is_pinned
    assert await service.unbind_channel(guild) == 1
    assert not selected_channel.pinned


@pytest.mark.asyncio
async def test_ai_chat_skips_bots_unbound_channels_and_limits_sessions() -> None:
    service = DefaultAIChatService(AIConfig(api_key="test-key"))
    bot_message = fake_message("كزو سؤال")
    bot_message.author.bot = True
    assert not await service.handle_message(bot_message, 99)
    assert not await service.handle_message(fake_message("كزو سؤال", bound=False), 99)
    assert not await service.handle_message(fake_message("كزو سؤال"), None)
    assert not await DefaultAIChatService(AIConfig()).handle_message(fake_message("كزو سؤال"), 99)

    for user_id in range(501):
        service._history_for((7, 42, user_id))
    assert len(service._history) == 500
    assert (7, 42, 0) not in service._history


@pytest.mark.asyncio
async def test_ai_chat_cooldown_and_provider_failure_are_safe() -> None:
    service = DefaultAIChatService(AIConfig(api_key="test-key", cooldown_seconds=60))
    calls = 0

    async def request(_messages: list[dict[str, str]]) -> str:
        nonlocal calls
        calls += 1
        raise RuntimeError("provider unavailable")

    service._request = request  # type: ignore[method-assign]
    first = fake_message("كزو أول سؤال")
    assert await service.handle_message(first, 99)
    assert len(first.replies) == 1 and "تعطّل الاتصال" in first.replies[0]
    assert await service.handle_message(fake_message("كزو سؤال ثاني"), 99)
    assert calls == 1
    assert service._history and all(not history for history in service._history.values())


@pytest.mark.asyncio
async def test_responses_api_request_builds_private_bounded_payload(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, Any] = {}

    class Response:
        status = 200

        async def __aenter__(self) -> Response:
            return self

        async def __aexit__(self, *_args: Any) -> None:
            return None

        async def json(self) -> dict[str, Any]:
            return {
                "output": [
                    None,
                    {"type": "reasoning"},
                    {
                        "type": "message",
                        "content": [
                            None,
                            {"type": "output_text", "text": "  "},
                            {"type": "output_text", "text": "الجواب"},
                        ],
                    },
                ]
            }

    class Session:
        def __init__(self, **kwargs: Any) -> None:
            captured["session"] = kwargs

        async def __aenter__(self) -> Session:
            return self

        async def __aexit__(self, *_args: Any) -> None:
            return None

        def post(self, url: str, *, json: dict[str, Any], headers: dict[str, str]) -> Response:
            captured.update(url=url, payload=json, headers=headers)
            return Response()

    monkeypatch.setattr("dizzybot.defaults.assistant.aiohttp.ClientSession", Session)
    service = DefaultAIChatService(AIConfig(api_key="test-key"))

    result = await service._request([{"role": "user", "content": "سؤال"}])

    assert result == "الجواب"
    assert captured["url"].endswith("/v1/responses")
    assert captured["payload"]["store"] is False
    assert captured["payload"]["max_output_tokens"] == 220
    assert captured["headers"]["Authorization"] == "Bearer test-key"


@pytest.mark.asyncio
async def test_responses_api_rejects_http_errors_empty_text_and_missing_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Response:
        def __init__(self, status: int, payload: dict[str, Any]) -> None:
            self.status = status
            self.payload = payload

        async def __aenter__(self) -> Response:
            return self

        async def __aexit__(self, *_args: Any) -> None:
            return None

        async def json(self) -> dict[str, Any]:
            return self.payload

    class Session:
        status = 200

        def __init__(self, **_kwargs: Any) -> None:
            pass

        async def __aenter__(self) -> Session:
            return self

        async def __aexit__(self, *_args: Any) -> None:
            return None

        def post(self, *_args: Any, **_kwargs: Any) -> Response:
            return Response(self.status, {"output": []})

    monkeypatch.setattr("dizzybot.defaults.assistant.aiohttp.ClientSession", Session)
    service = DefaultAIChatService(AIConfig(api_key="test-key"))
    with pytest.raises(RuntimeError, match="no text"):
        await service._request([])

    Session.status = 429
    with pytest.raises(RuntimeError, match="request failed"):
        await service._request([])

    no_key = DefaultAIChatService(AIConfig())
    with pytest.raises(RuntimeError, match="not configured"):
        await no_key._request([])
