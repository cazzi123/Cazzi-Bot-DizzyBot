from __future__ import annotations

import asyncio
from contextlib import suppress
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest

from dizzybot.defaults import games
from dizzybot.defaults.games import (
    GAME_CAPACITIES,
    GAME_OPTIONS,
    GameLobbyView,
    GameResultView,
    GamesMenuView,
    NumberGuessModal,
    NumberGuessView,
    QuizView,
    RockPaperScissorsView,
    SpeedChallengeView,
    TicTacToeBoardView,
    WordGuessModal,
    WordGuessView,
    games_embed,
)


def make_interaction(user_id: int = 1, message: object | None = None) -> SimpleNamespace:
    return SimpleNamespace(
        user=SimpleNamespace(id=user_id, mention=f"<@{user_id}>"),
        message=message,
        response=SimpleNamespace(
            send_message=AsyncMock(),
            send_modal=AsyncMock(),
            edit_message=AsyncMock(),
            defer=AsyncMock(),
        ),
        followup=SimpleNamespace(send=AsyncMock()),
    )


class FakeMessage:
    def __init__(self) -> None:
        self.edit = AsyncMock()


def button_with_prefix(view: Any, prefix: str) -> Any:
    return next(
        item
        for item in view.children
        if isinstance(item, games.discord.ui.Button) and (item.label or "").startswith(prefix)
    )


def button_named(view: Any, label: str) -> Any:
    return next(item for item in view.children if getattr(item, "label", None) == label)


def test_games_menu_lists_six_online_games_and_capacities() -> None:
    view = GamesMenuView()
    assert len(GAME_OPTIONS) == 6
    assert len(view.select_game.options) == 6
    assert GAME_CAPACITIES == {
        "rps": 2,
        "number": 5,
        "xo": 2,
        "word": 8,
        "quiz": 8,
        "speed": 8,
    }
    assert "ألعاب Cazzi BOT" in games_embed().title


async def test_menu_selection_creates_joinable_lobby() -> None:
    view = GamesMenuView()
    view.select_game._values = ["quiz"]
    interaction = make_interaction(11)

    await view._select_game(interaction)

    lobby = interaction.response.edit_message.await_args.kwargs["view"]
    assert isinstance(lobby, GameLobbyView)
    assert lobby.game_key == "quiz"
    assert lobby.players == [11]
    assert lobby.target_players == 8
    assert len(lobby.capacity.options) == 7
    assert "لازم ما اكتملت" not in lobby.intro_embed().description


async def test_lobby_capacity_join_rules_and_starting_before_full() -> None:
    lobby = GameLobbyView("quiz", 1)
    lobby.capacity._values = ["5"]
    await lobby._select_capacity(make_interaction(1))
    assert lobby.target_players == 5
    assert next(option.default for option in lobby.capacity.options if option.value == "5")

    non_host = make_interaction(2)
    lobby.capacity._values = ["4"]
    await lobby._select_capacity(non_host)
    assert non_host.response.send_message.await_count == 1
    assert lobby.target_players == 5

    start = button_with_prefix(lobby, "ابدأ")
    too_early = make_interaction(1)
    await start.callback(too_early)
    assert too_early.response.send_message.await_count == 1

    join = button_with_prefix(lobby, "انضم")
    await join.callback(make_interaction(2))
    await join.callback(make_interaction(3))
    lobby.capacity._values = ["2"]
    too_small = make_interaction(1)
    await lobby._select_capacity(too_small)
    assert too_small.response.send_message.await_count == 1
    assert lobby.target_players == 5
    duplicate = make_interaction(2)
    await join.callback(duplicate)
    assert duplicate.response.send_message.await_count == 1

    outsider_start = make_interaction(2)
    await start.callback(outsider_start)
    assert outsider_start.response.send_message.await_count == 1

    started = make_interaction(1)
    await start.callback(started)
    started_view = started.response.edit_message.await_args.kwargs["view"]
    assert isinstance(started_view, QuizView)
    assert started_view.players == (1, 2, 3)
    assert lobby.players == [1, 2, 3]
    assert lobby.target_players == 5


@pytest.mark.parametrize(
    ("game_key", "expected_type"),
    [
        ("rps", RockPaperScissorsView),
        ("number", NumberGuessView),
        ("xo", TicTacToeBoardView),
        ("word", WordGuessView),
        ("quiz", QuizView),
        ("speed", SpeedChallengeView),
    ],
)
async def test_host_starts_each_game_with_joined_players(
    game_key: str,
    expected_type: type,
) -> None:
    lobby = GameLobbyView(game_key, 1, 2)
    join = button_with_prefix(lobby, "انضم")
    await join.callback(make_interaction(2))
    start = button_with_prefix(lobby, "ابدأ")
    interaction = make_interaction(1, FakeMessage())

    await start.callback(interaction)

    selected = interaction.response.edit_message.await_args.kwargs["view"]
    assert isinstance(selected, expected_type)
    assert selected.players == (1, 2)
    if isinstance(selected, SpeedChallengeView):
        assert selected._countdown_task is not None
        selected._countdown_task.cancel()
        with suppress(asyncio.CancelledError):
            await selected._countdown_task


async def test_rps_online_players_commit_choices_and_replay() -> None:
    view = RockPaperScissorsView((1, 2), 1, 2)
    outsider = make_interaction(3)
    await view._choose(outsider, "حجر")
    assert outsider.response.send_message.await_count == 1

    first = make_interaction(1)
    await view._choose(first, "حجر")
    assert len(view.choices) == 1
    duplicate = make_interaction(1)
    await view._choose(duplicate, "مقص")
    assert duplicate.response.send_message.await_count == 1

    second = make_interaction(2)
    await view._choose(second, "مقص")
    result = second.response.edit_message.await_args.kwargs["view"]
    assert isinstance(result, GameResultView)
    assert "فاز <@1>" in second.response.edit_message.await_args.kwargs["embed"].description

    replay = button_named(result, "العب مرة ثانية")
    replay_interaction = make_interaction(1)
    await replay.callback(replay_interaction)
    assert isinstance(
        replay_interaction.response.edit_message.await_args.kwargs["view"], GameLobbyView
    )

    tie = RockPaperScissorsView((1, 2), 1, 2)
    await tie._choose(make_interaction(1), "ورقة")
    draw = make_interaction(2)
    await tie._choose(draw, "ورقة")
    assert "تعادل" in draw.response.edit_message.await_args.kwargs["embed"].description


async def test_number_guess_is_competitive_with_per_player_attempts() -> None:
    view = NumberGuessView((1, 2), 1, 2)
    view.secret = 7
    message = FakeMessage()
    outsider = make_interaction(3, message)
    await view._open_guess(outsider)
    assert outsider.response.send_message.await_count == 1

    player = make_interaction(1, message)
    await view._open_guess(player)
    modal = player.response.send_modal.await_args.args[0]
    assert isinstance(modal, NumberGuessModal)
    modal.guess._value = "51"
    invalid = make_interaction(1)
    await modal.on_submit(invalid)
    assert invalid.response.send_message.await_count == 1

    modal = NumberGuessModal(view, 1, message)
    modal.guess._value = "3"
    wrong = make_interaction(1)
    await modal.on_submit(wrong)
    assert "أعلى" in wrong.followup.send.await_args.args[0]
    assert view.attempts[1] == 1

    modal = NumberGuessModal(view, 2, message)
    modal.guess._value = "7"
    winner = make_interaction(2)
    await modal.on_submit(winner)
    assert view.finished
    assert "عرف الرقم" in winner.response.edit_message.await_args.kwargs["embed"].description

    exhausted = NumberGuessView((1, 2), 1, 2)
    exhausted.secret = 20
    for player_id in (1, 2):
        for _ in range(5):
            modal = NumberGuessModal(exhausted, player_id, message)
            modal.guess._value = "1"
            await modal.on_submit(make_interaction(player_id))
    assert exhausted.finished
    assert "انتهت" in message.edit.await_args.kwargs["embed"].title


async def test_tic_tac_toe_lobby_only_starts_with_two_and_handles_moves() -> None:
    lobby = GameLobbyView("xo", 1)
    assert lobby.target_players == 2
    assert len(lobby.capacity.options) == 1
    join = button_with_prefix(lobby, "انضم")
    await join.callback(make_interaction(2))
    start = button_with_prefix(lobby, "ابدأ")
    game_interaction = make_interaction(1)
    await start.callback(game_interaction)
    board = game_interaction.response.edit_message.await_args.kwargs["view"]
    assert isinstance(board, TicTacToeBoardView)

    outsider = make_interaction(3)
    await board._play_square(outsider, 0)
    assert outsider.response.send_message.await_count == 1
    await board._play_square(make_interaction(1), 0)
    wrong_turn = make_interaction(1)
    await board._play_square(wrong_turn, 1)
    assert wrong_turn.response.send_message.await_count == 1
    await board._play_square(make_interaction(2), 3)
    await board._play_square(make_interaction(1), 1)
    await board._play_square(make_interaction(2), 4)
    winner = make_interaction(1)
    await board._play_square(winner, 2)
    assert "فاز" in winner.response.edit_message.await_args.kwargs["embed"].description

    draw = TicTacToeBoardView((1, 2), 1, 2)
    moves = ((1, 0), (2, 1), (1, 2), (2, 4), (1, 3), (2, 5), (1, 7), (2, 6), (1, 8))
    last = None
    for user_id, square in moves:
        last = make_interaction(user_id)
        await draw._play_square(last, square)
    assert last is not None
    assert "تعادل" in last.response.edit_message.await_args.kwargs["embed"].title


async def test_word_guess_is_a_race_between_players(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(games.random, "choice", lambda choices: choices[0])
    view = WordGuessView((1, 2), 1, 2)
    message = FakeMessage()
    outsider = make_interaction(3, message)
    await view._open_answer(outsider)
    assert outsider.response.send_message.await_count == 1

    player = make_interaction(2, message)
    await view._open_answer(player)
    modal = player.response.send_modal.await_args.args[0]
    assert isinstance(modal, WordGuessModal)
    modal.answer._value = "خطأ"
    wrong = make_interaction(2)
    await modal.on_submit(wrong)
    assert "مو صحيحة" in wrong.followup.send.await_args.args[0]

    modal = WordGuessModal(view, 1, message)
    modal.answer._value = view.word
    winner = make_interaction(1)
    await modal.on_submit(winner)
    assert view.finished
    assert "عرف الكلمة" in winner.response.edit_message.await_args.kwargs["embed"].description

    exhausted = WordGuessView((1, 2), 1, 2)
    exhausted.word = "بغداد"
    for player_id in (1, 2):
        for _ in range(3):
            modal = WordGuessModal(exhausted, player_id, message)
            modal.answer._value = "خطأ"
            await modal.on_submit(make_interaction(player_id))
    assert exhausted.finished
    assert "انتهت" in message.edit.await_args.kwargs["embed"].title


async def test_quiz_only_participants_can_answer_and_first_correct_wins(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(games.random, "choice", lambda choices: choices[0])
    view = QuizView((1, 2), 1, 2)
    outsider = make_interaction(3)
    await view._answer(outsider, view.answer_index)
    assert outsider.response.send_message.await_count == 1

    wrong = make_interaction(1)
    await view._answer(wrong, 0)
    assert wrong.response.send_message.await_count == 1

    winner = make_interaction(2)
    await view._answer(winner, view.answer_index)
    assert "فاز" in winner.response.edit_message.await_args.kwargs["embed"].description


async def test_speed_challenge_restricts_players_and_ends_after_first_press(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(games.random, "uniform", lambda _low, _high: 0.0)
    message = FakeMessage()
    view = SpeedChallengeView((1, 2), 1, 2)
    view.start(message)
    assert view._countdown_task is not None
    outsider = make_interaction(3)
    await view._press(outsider)
    assert outsider.response.send_message.await_count == 1

    await view._countdown_task
    assert view.ready
    winner = make_interaction(2)
    await view._press(winner)
    assert view.ended
    assert "فاز" in winner.response.edit_message.await_args.kwargs["embed"].title

    early = SpeedChallengeView((1, 2), 1, 2)
    early_click = make_interaction(1)
    await early._press(early_click)
    assert "ضغطت بسرعة" in early_click.response.edit_message.await_args.kwargs["embed"].title
    await early.on_timeout()


def test_game_capacity_configuration_rejects_unknown_game() -> None:
    with pytest.raises(ValueError, match="Unknown game"):
        GameLobbyView("unknown", 1)
