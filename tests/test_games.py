from __future__ import annotations

import asyncio
from contextlib import suppress
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from dizzybot.defaults import games
from dizzybot.defaults.games import (
    GAME_OPTIONS,
    GameDoneView,
    GamesMenuView,
    NumberGuessView,
    QuizView,
    RockPaperScissorsView,
    SpeedChallengeView,
    TicTacToeBoardView,
    TicTacToeLobbyView,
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


def button_named(view: object, label: str) -> object:
    return next(item for item in view.children if getattr(item, "label", None) == label)


def test_games_menu_lists_all_six_games() -> None:
    view = GamesMenuView()
    assert len(GAME_OPTIONS) == 6
    assert len(view.select_game.options) == 6
    assert "ألعاب Cazzi BOT" in games_embed().title


@pytest.mark.parametrize(
    ("key", "expected_type"),
    [
        ("rps", RockPaperScissorsView),
        ("number", NumberGuessView),
        ("xo", TicTacToeLobbyView),
        ("word", WordGuessView),
        ("quiz", QuizView),
        ("speed", SpeedChallengeView),
    ],
)
async def test_menu_selection_opens_selected_game(key: str, expected_type: type) -> None:
    view = GamesMenuView()
    view.select_game._values = [key]
    message = FakeMessage()
    interaction = make_interaction(message=message)

    await view._select_game(interaction)

    selected = interaction.response.edit_message.await_args.kwargs["view"]
    assert isinstance(selected, expected_type)
    if isinstance(selected, SpeedChallengeView):
        assert selected._countdown_task is not None
        selected._countdown_task.cancel()
        with suppress(asyncio.CancelledError):
            await selected._countdown_task


async def test_rps_restricts_round_and_supports_replay_and_menu(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    view = RockPaperScissorsView(1)
    outsider = make_interaction(2)
    await view._choose(outsider, "حجر")
    assert outsider.response.send_message.await_count == 1

    monkeypatch.setattr(games.random, "choice", lambda _choices: "مقص")
    interaction = make_interaction(1)
    await view._choose(interaction, "حجر")
    done = interaction.response.edit_message.await_args.kwargs["view"]
    assert isinstance(done, GameDoneView)
    assert "فزت" in interaction.response.edit_message.await_args.kwargs["embed"].description

    replay = button_named(done, "العب مرة ثانية")
    replay_interaction = make_interaction(1)
    await replay.callback(replay_interaction)
    assert isinstance(
        replay_interaction.response.edit_message.await_args.kwargs["view"], RockPaperScissorsView
    )

    menu = button_named(done, "قائمة الألعاب")
    menu_interaction = make_interaction(1)
    await menu.callback(menu_interaction)
    assert isinstance(
        menu_interaction.response.edit_message.await_args.kwargs["view"], GamesMenuView
    )


async def test_number_guess_modal_validates_hints_and_finishes() -> None:
    view = NumberGuessView(1)
    view.secret = 7
    message = FakeMessage()
    other = make_interaction(2, message)
    await view._open_guess(other)
    assert other.response.send_message.await_count == 1

    opener = make_interaction(1, message)
    await view._open_guess(opener)
    modal = opener.response.send_modal.await_args.args[0]
    assert modal.title == "تخمين الرقم"

    modal.guess._value = "51"
    invalid = make_interaction(1)
    await modal.on_submit(invalid)
    assert invalid.response.send_message.await_count == 1

    for guessed in ("3", "8", "7"):
        modal = type(modal)(view, message)
        modal.guess._value = guessed
        interaction = make_interaction(1)
        await modal.on_submit(interaction)
    assert "صحيح" in message.edit.await_args.kwargs["embed"].title
    assert isinstance(message.edit.await_args.kwargs["view"], GameDoneView)

    view.secret = 4
    view.attempts = 0
    for _ in range(5):
        modal = type(modal)(view, message)
        modal.guess._value = "1"
        await modal.on_submit(make_interaction(1))
    assert "انتهت المحاولات" in message.edit.await_args.kwargs["embed"].title


async def test_tic_tac_toe_lobby_guards_players_and_detects_winner_and_draw() -> None:
    lobby = TicTacToeLobbyView(1)
    join = button_named(lobby, "انضم للعبة")
    own_click = make_interaction(1)
    await join.callback(own_click)
    assert own_click.response.send_message.await_count == 1

    second_player = make_interaction(2)
    await join.callback(second_player)
    board = second_player.response.edit_message.await_args.kwargs["view"]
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
    assert isinstance(winner.response.edit_message.await_args.kwargs["view"], GameDoneView)

    draw = TicTacToeBoardView(1, 2)
    moves = ((1, 0), (2, 1), (1, 2), (2, 4), (1, 3), (2, 5), (1, 7), (2, 6), (1, 8))
    last = None
    for user_id, square in moves:
        last = make_interaction(user_id)
        await draw._play_square(last, square)
    assert last is not None
    assert "تعادل" in last.response.edit_message.await_args.kwargs["embed"].title


async def test_word_game_checks_answer_and_limits_attempts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(games.random, "choice", lambda choices: choices[0])
    view = WordGuessView(5)
    message = FakeMessage()
    outsider = make_interaction(9, message)
    await view._open_answer(outsider)
    assert outsider.response.send_message.await_count == 1

    opener = make_interaction(5, message)
    await view._open_answer(opener)
    modal = opener.response.send_modal.await_args.args[0]
    modal.answer._value = view.word
    await modal.on_submit(make_interaction(5))
    assert "إجابة صحيحة" in message.edit.await_args.kwargs["embed"].title

    view = WordGuessView(5)
    view.word = "موسيقى"
    view.hint = "لحن"
    for _ in range(3):
        modal = type(modal)(view, message)
        modal.answer._value = "كلمة خاطئة"
        await modal.on_submit(make_interaction(5))
    assert "انتهت المحاولات" in message.edit.await_args.kwargs["embed"].title


async def test_quiz_answers_and_speed_challenge(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(games.random, "choice", lambda choices: choices[0])
    quiz = QuizView()
    correct = make_interaction(10)
    await quiz._answer(correct, quiz.answer_index)
    assert "إجابة صحيحة" in correct.response.edit_message.await_args.kwargs["embed"].title
    quiz = QuizView()
    wrong = make_interaction(11)
    await quiz._answer(wrong, (quiz.answer_index + 1) % 4)
    assert "غير صحيحة" in wrong.response.edit_message.await_args.kwargs["embed"].title

    message = FakeMessage()
    speed = SpeedChallengeView()
    speed.start(message)
    assert speed._countdown_task is not None
    speed._countdown_task.cancel()
    with suppress(asyncio.CancelledError):
        await speed._countdown_task

    monkeypatch.setattr(games.random, "uniform", lambda _minimum, _maximum: 0.0)
    speed.message = message
    await speed._wait_for_signal()
    assert speed.ready is True
    winner = make_interaction(12)
    await speed._press(winner)
    assert "فاز" in winner.response.edit_message.await_args.kwargs["embed"].title

    early = SpeedChallengeView()
    false_start = make_interaction(13)
    await early._press(false_start)
    assert "بسرعة" in false_start.response.edit_message.await_args.kwargs["embed"].title
    await early.on_timeout()
