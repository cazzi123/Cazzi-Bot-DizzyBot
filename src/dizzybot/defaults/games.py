from __future__ import annotations

import asyncio
import random
from collections.abc import Callable
from typing import Any, ClassVar

import discord

GAME_OPTIONS = (
    ("rps", "حجر ورقة مقص", "✊", "مواجهة بين لاعبين"),
    ("number", "تخمين الرقم", "🔢", "سباق تخمين بين 2 إلى 5 لاعبين"),
    ("xo", "XO", "❎", "مباراة بين لاعبين"),
    ("word", "خمن الكلمة", "🔤", "سباق كلمات بين 2 إلى 8 لاعبين"),
    ("quiz", "أسئلة سريعة", "🧠", "تحدي بين 2 إلى 8 لاعبين"),
    ("speed", "تحدي السرعة", "⚡", "سباق بين 2 إلى 8 لاعبين"),
)
GAME_CAPACITIES: dict[str, int] = {
    "rps": 2,
    "number": 5,
    "xo": 2,
    "word": 8,
    "quiz": 8,
    "speed": 8,
}
MIN_PLAYERS = 2


def games_embed() -> discord.Embed:
    entries = "\n".join(
        f"{emoji} **{name}** — {description}" for _, name, emoji, description in GAME_OPTIONS
    )
    return discord.Embed(
        title="🎮 ألعاب Cazzi BOT",
        description=f"اختار لعبة من القائمة:\n\n{entries}",
        color=discord.Color.blurple(),
    )


def _embed(title: str, description: str, *, color: discord.Color | None = None) -> discord.Embed:
    return discord.Embed(
        title=title,
        description=description,
        color=color or discord.Color.blurple(),
    )


def _game_name(game_key: str) -> str:
    return next(name for key, name, _, _ in GAME_OPTIONS if key == game_key)


def _lobby_retry(game_key: str, host_id: int, target_players: int) -> Callable[[], GameView]:
    return lambda: GameLobbyView(game_key, host_id, target_players)


class GamesMenuView(discord.ui.View):
    def __init__(self) -> None:
        super().__init__(timeout=300)
        self.select_game = discord.ui.Select(
            placeholder="اختار لعبة...",
            min_values=1,
            max_values=1,
            options=[
                discord.SelectOption(label=name, value=key, emoji=emoji, description=desc)
                for key, name, emoji, desc in GAME_OPTIONS
            ],
        )
        self.select_game.callback = self._select_game
        self.add_item(self.select_game)

    async def _select_game(self, interaction: discord.Interaction[Any]) -> None:
        game_key = self.select_game.values[0]
        host_id = interaction.user.id
        lobby = GameLobbyView(game_key, host_id)
        await interaction.response.edit_message(embed=lobby.intro_embed(), view=lobby)


class GameView(discord.ui.View):
    def __init__(self) -> None:
        super().__init__(timeout=900)

    def intro_embed(self) -> discord.Embed:
        raise NotImplementedError

    @discord.ui.button(
        label="قائمة الألعاب",
        emoji="🎮",
        style=discord.ButtonStyle.secondary,
        row=4,
    )
    async def back_to_games(
        self, interaction: discord.Interaction[Any], _button: discord.ui.Button[Any]
    ) -> None:
        await interaction.response.edit_message(embed=games_embed(), view=GamesMenuView())


class GameResultView(GameView):
    def __init__(
        self,
        title: str,
        description: str,
        *,
        retry: Callable[[], GameView] | None = None,
    ) -> None:
        super().__init__()
        self._title = title
        self._description = description
        self._retry = retry
        if retry is not None:
            button = discord.ui.Button(
                label="العب مرة ثانية",
                emoji="🔁",
                style=discord.ButtonStyle.success,
                row=0,
            )
            button.callback = self._play_again
            self.add_item(button)

    def intro_embed(self) -> discord.Embed:
        return _embed(self._title, self._description, color=discord.Color.green())

    async def _play_again(self, interaction: discord.Interaction[Any]) -> None:
        if self._retry is None:
            return
        view = self._retry()
        await interaction.response.edit_message(embed=view.intro_embed(), view=view)


class GameLobbyView(GameView):
    def __init__(
        self,
        game_key: str,
        host_id: int,
        target_players: int | None = None,
    ) -> None:
        super().__init__()
        if game_key not in GAME_CAPACITIES:
            raise ValueError(f"Unknown game: {game_key}")
        self.game_key = game_key
        self.host_id = host_id
        self.max_players = GAME_CAPACITIES[game_key]
        self.target_players = min(
            self.max_players,
            max(MIN_PLAYERS, target_players or self.max_players),
        )
        self.players = [host_id]
        self.capacity = discord.ui.Select(
            placeholder="عدد المقاعد",
            min_values=1,
            max_values=1,
            row=1,
            options=[
                discord.SelectOption(
                    label=f"{count} لاعبين",
                    value=str(count),
                    default=count == self.target_players,
                )
                for count in range(MIN_PLAYERS, self.max_players + 1)
            ],
        )
        self.capacity.callback = self._select_capacity
        self.add_item(self.capacity)
        self._sync_buttons()

    def intro_embed(self) -> discord.Embed:
        roster = "\n".join(f"• <@{player_id}>" for player_id in self.players)
        return _embed(
            f"🎮 غرفة {_game_name(self.game_key)}",
            f"المضيف: <@{self.host_id}>\n"
            f"اللاعبون: **{len(self.players)}/{self.target_players}**\n"
            f"المقاعد المتاحة لهذه اللعبة: **2 - {self.max_players}**\n\n"
            f"{roster}\n\n"
            "انضم من الزر. المضيف يقدر يبدأ الجولة عند وجود لاعبين اثنين، "
            "حتى لو ما اكتملت المقاعد.",
        )

    def _sync_buttons(self) -> None:
        for item in self.children:
            if not isinstance(item, discord.ui.Button):
                continue
            if item.label and item.label.startswith("انضم"):
                item.label = f"انضم ({len(self.players)}/{self.target_players})"
                item.disabled = len(self.players) >= self.target_players
            elif item.label and item.label.startswith("ابدأ"):
                item.disabled = len(self.players) < MIN_PLAYERS

    async def _select_capacity(self, interaction: discord.Interaction[Any]) -> None:
        if interaction.user.id != self.host_id:
            await interaction.response.send_message("المضيف فقط يغيّر عدد المقاعد.", ephemeral=True)
            return
        selected_count = int(self.capacity.values[0])
        if selected_count < len(self.players):
            await interaction.response.send_message(
                "عدد المقاعد ما يصير أقل من عدد المنضمين حالياً.", ephemeral=True
            )
            return
        self.target_players = selected_count
        for option in self.capacity.options:
            option.default = option.value == str(selected_count)
        self._sync_buttons()
        await interaction.response.edit_message(embed=self.intro_embed(), view=self)

    @discord.ui.button(label="انضم", emoji="✅", style=discord.ButtonStyle.success, row=0)
    async def join_game(
        self, interaction: discord.Interaction[Any], _button: discord.ui.Button[Any]
    ) -> None:
        player_id = interaction.user.id
        if player_id in self.players:
            await interaction.response.send_message("أنت منضم بالفعل.", ephemeral=True)
            return
        if len(self.players) >= self.target_players:
            await interaction.response.send_message("اكتملت مقاعد هذه الغرفة.", ephemeral=True)
            return
        self.players.append(player_id)
        self._sync_buttons()
        await interaction.response.edit_message(embed=self.intro_embed(), view=self)

    @discord.ui.button(
        label="ابدأ الجولة (2+)",
        emoji="▶️",
        style=discord.ButtonStyle.primary,
        row=0,
        disabled=True,
    )
    async def start_game(
        self, interaction: discord.Interaction[Any], _button: discord.ui.Button[Any]
    ) -> None:
        if interaction.user.id != self.host_id:
            await interaction.response.send_message("المضيف فقط يبدأ الجولة.", ephemeral=True)
            return
        if len(self.players) < MIN_PLAYERS:
            await interaction.response.send_message("لازم ينضم لاعب ثاني أولاً.", ephemeral=True)
            return
        players = tuple(self.players)
        if self.game_key == "rps":
            view: GameView = RockPaperScissorsView(players, self.host_id, self.target_players)
        elif self.game_key == "number":
            view = NumberGuessView(players, self.host_id, self.target_players)
        elif self.game_key == "xo":
            view = TicTacToeBoardView(players, self.host_id, self.target_players)
        elif self.game_key == "word":
            view = WordGuessView(players, self.host_id, self.target_players)
        elif self.game_key == "quiz":
            view = QuizView(players, self.host_id, self.target_players)
        else:
            view = SpeedChallengeView(players, self.host_id, self.target_players)
        await interaction.response.edit_message(embed=view.intro_embed(), view=view)
        if isinstance(view, SpeedChallengeView):
            view.start(interaction.message)


class RockPaperScissorsView(GameView):
    _CHOICES: ClassVar[dict[str, str]] = {"حجر": "✊", "ورقة": "✋", "مقص": "✌️"}

    def __init__(self, players: tuple[int, ...], host_id: int, target_players: int) -> None:
        super().__init__()
        self.players = players
        self.host_id = host_id
        self.target_players = target_players
        self.choices: dict[int, str] = {}
        for choice, emoji in self._CHOICES.items():
            button = discord.ui.Button(label=choice, emoji=emoji, style=discord.ButtonStyle.primary)

            async def choose(interaction: discord.Interaction[Any], selected: str = choice) -> None:
                await self._choose(interaction, selected)

            button.callback = choose
            self.add_item(button)

    def intro_embed(self) -> discord.Embed:
        return _embed(
            "✊ حجر ورقة مقص",
            f"اختيارات اللاعبين: **{len(self.choices)}/{len(self.players)}**\n"
            "كل لاعب يختار حركة واحدة. الاختيارات تظهر بعد ما يختار الجميع.",
        )

    async def _choose(self, interaction: discord.Interaction[Any], selected: str) -> None:
        player_id = interaction.user.id
        if player_id not in self.players:
            await interaction.response.send_message("هذه الجولة للمشاركين فقط.", ephemeral=True)
            return
        if player_id in self.choices:
            await interaction.response.send_message("سجلت اختيارك بالفعل.", ephemeral=True)
            return
        self.choices[player_id] = selected
        if len(self.choices) < len(self.players):
            await interaction.response.edit_message(embed=self.intro_embed(), view=self)
            await interaction.followup.send(
                "تم تسجيل اختيارك، انتظر اللاعب الثاني.", ephemeral=True
            )
            return
        first, second = self.players
        first_choice, second_choice = self.choices[first], self.choices[second]
        if first_choice == second_choice:
            result = "تعادل!"
        elif (first_choice, second_choice) in {
            ("حجر", "مقص"),
            ("ورقة", "حجر"),
            ("مقص", "ورقة"),
        }:
            result = f"فاز <@{first}>! 🎉"
        else:
            result = f"فاز <@{second}>! 🎉"
        detail = (
            f"<@{first}> اختار {self._CHOICES[first_choice]} **{first_choice}**\n"
            f"<@{second}> اختار {self._CHOICES[second_choice]} **{second_choice}**\n\n{result}"
        )
        await interaction.response.edit_message(
            embed=_embed("نتيجة حجر ورقة مقص", detail, color=discord.Color.green()),
            view=GameResultView(
                "نتيجة حجر ورقة مقص",
                detail,
                retry=_lobby_retry("rps", self.host_id, self.target_players),
            ),
        )


class NumberGuessView(GameView):
    def __init__(self, players: tuple[int, ...], host_id: int, target_players: int) -> None:
        super().__init__()
        self.players = players
        self.host_id = host_id
        self.target_players = target_players
        self.secret = random.randint(1, 50)
        self.attempts = dict.fromkeys(players, 0)
        self.finished = False
        button = discord.ui.Button(
            label="اكتب تخمينك",
            emoji="🔢",
            style=discord.ButtonStyle.primary,
            row=0,
        )
        button.callback = self._open_guess
        self.add_item(button)

    def intro_embed(self) -> discord.Embed:
        attempts = " · ".join(f"<@{player}>: {count}/5" for player, count in self.attempts.items())
        return _embed(
            "🔢 تخمين الرقم",
            f"خمّنوا رقماً من **1 إلى 50**. لكل لاعب 5 محاولات.\n{attempts}",
        )

    async def _open_guess(self, interaction: discord.Interaction[Any]) -> None:
        player_id = interaction.user.id
        if player_id not in self.players:
            await interaction.response.send_message("هذه الجولة للمشاركين فقط.", ephemeral=True)
            return
        if self.finished:
            await interaction.response.send_message("انتهت الجولة.", ephemeral=True)
            return
        if self.attempts[player_id] >= 5:
            await interaction.response.send_message("استخدمت محاولاتك الخمس.", ephemeral=True)
            return
        await interaction.response.send_modal(
            NumberGuessModal(self, player_id, interaction.message)
        )


class NumberGuessModal(discord.ui.Modal, title="تخمين الرقم"):
    guess = discord.ui.TextInput(label="رقم من 1 إلى 50", min_length=1, max_length=2)

    def __init__(self, game: NumberGuessView, player_id: int, message: Any) -> None:
        super().__init__()
        self.game = game
        self.player_id = player_id
        self.message = message

    async def on_submit(self, interaction: discord.Interaction[Any]) -> None:
        player_id = interaction.user.id
        if player_id != self.player_id or player_id not in self.game.players:
            await interaction.response.send_message("هذه الجولة للمشاركين فقط.", ephemeral=True)
            return
        if self.game.finished or self.game.attempts[player_id] >= 5:
            await interaction.response.send_message("انتهت محاولاتك أو الجولة.", ephemeral=True)
            return
        value = str(self.guess.value).strip()
        if not value.isdigit() or not 1 <= int(value) <= 50:
            await interaction.response.send_message("اكتب رقماً من 1 إلى 50.", ephemeral=True)
            return
        guessed = int(value)
        self.game.attempts[player_id] += 1
        if guessed == self.game.secret:
            self.game.finished = True
            title = "🎉 فزت بتخمين الرقم!"
            detail = f"<@{player_id}> عرف الرقم **{self.game.secret}**."
            await interaction.response.edit_message(
                embed=_embed(title, detail, color=discord.Color.green()),
                view=GameResultView(
                    title,
                    detail,
                    retry=_lobby_retry("number", self.game.host_id, self.game.target_players),
                ),
            )
            return
        exhausted = all(count >= 5 for count in self.game.attempts.values())
        hint = "أعلى" if guessed < self.game.secret else "أقل"
        await interaction.response.defer(ephemeral=True)
        if exhausted:
            self.game.finished = True
            detail = f"انتهت محاولات الجميع. الرقم الصحيح كان **{self.game.secret}**."
            await self.message.edit(
                embed=_embed("انتهت الجولة", detail),
                view=GameResultView(
                    "انتهت الجولة",
                    detail,
                    retry=_lobby_retry("number", self.game.host_id, self.game.target_players),
                ),
            )
        else:
            await self.message.edit(embed=self.game.intro_embed(), view=self.game)
            detail = f"تلميحك: جرّب رقماً **{hint}** من {guessed}."
        await interaction.followup.send(detail, ephemeral=True)


class TicTacToeBoardView(GameView):
    _WINNING_LINES: ClassVar[tuple[tuple[int, int, int], ...]] = (
        (0, 1, 2),
        (3, 4, 5),
        (6, 7, 8),
        (0, 3, 6),
        (1, 4, 7),
        (2, 5, 8),
        (0, 4, 8),
        (2, 4, 6),
    )

    def __init__(self, players: tuple[int, ...], host_id: int, target_players: int) -> None:
        super().__init__()
        self.players = players[:2]
        self.host_id = host_id
        self.target_players = target_players
        self.x_player_id, self.o_player_id = self.players
        self.turn = self.x_player_id
        self.board: list[str] = [""] * 9
        self.finished = False
        self._cells: list[discord.ui.Button[Any]] = []
        self._sync_cells()

    def intro_embed(self) -> discord.Embed:
        board = "\n".join(
            " | ".join(self.board[index] or str(index + 1) for index in range(row * 3, row * 3 + 3))
            for row in range(3)
        )
        return _embed(
            "❎ XO",
            f"X: <@{self.x_player_id}> · O: <@{self.o_player_id}>\n"
            f"الدور على <@{self.turn}>\n\n{board}",
        )

    def _sync_cells(self) -> None:
        self.clear_items()
        self._cells.clear()
        for index, mark in enumerate(self.board):
            button = discord.ui.Button(
                label=mark or str(index + 1),
                emoji="❎" if mark == "X" else ("⭕" if mark == "O" else None),
                style=(
                    discord.ButtonStyle.primary
                    if mark == "X"
                    else (
                        discord.ButtonStyle.danger if mark == "O" else discord.ButtonStyle.secondary
                    )
                ),
                disabled=bool(mark),
                row=index // 3,
            )

            async def press(interaction: discord.Interaction[Any], square: int = index) -> None:
                await self._play_square(interaction, square)

            button.callback = press
            self.add_item(button)
            self._cells.append(button)
        self.add_item(self.back_to_games_button())

    @staticmethod
    def back_to_games_button() -> discord.ui.Button[Any]:
        button: discord.ui.Button[Any] = discord.ui.Button(
            label="قائمة الألعاب", emoji="🎮", style=discord.ButtonStyle.secondary, row=4
        )

        async def back(interaction: discord.Interaction[Any]) -> None:
            await interaction.response.edit_message(embed=games_embed(), view=GamesMenuView())

        button.callback = back
        return button

    async def _play_square(self, interaction: discord.Interaction[Any], square: int) -> None:
        if self.finished:
            await interaction.response.send_message("انتهت اللعبة بالفعل.", ephemeral=True)
            return
        if interaction.user.id not in self.players:
            await interaction.response.send_message("هذه الجولة للمشاركين فقط.", ephemeral=True)
            return
        if interaction.user.id != self.turn:
            await interaction.response.send_message("انتظر دورك.", ephemeral=True)
            return
        if not 0 <= square < 9 or self.board[square]:
            await interaction.response.send_message("هذا المربع مستخدم.", ephemeral=True)
            return
        mark = "X" if self.turn == self.x_player_id else "O"
        self.board[square] = mark
        winning = next(
            (
                line
                for line in self._WINNING_LINES
                if all(self.board[index] == mark for index in line)
            ),
            None,
        )
        if winning is not None:
            self.finished = True
            for index in winning:
                self._cells[index].style = discord.ButtonStyle.success
            detail = f"فاز **{mark}**! مبروك <@{interaction.user.id}> 🎉"
            await interaction.response.edit_message(
                embed=_embed("انتهت لعبة XO", detail, color=discord.Color.green()),
                view=GameResultView(
                    "انتهت لعبة XO",
                    detail,
                    retry=_lobby_retry("xo", self.host_id, self.target_players),
                ),
            )
            return
        if all(self.board):
            self.finished = True
            detail = "تعادل! ماكو فائز بهالجولة."
            await interaction.response.edit_message(
                embed=_embed("تعادل في XO", detail),
                view=GameResultView(
                    "تعادل في XO",
                    detail,
                    retry=_lobby_retry("xo", self.host_id, self.target_players),
                ),
            )
            return
        self.turn = self.o_player_id if self.turn == self.x_player_id else self.x_player_id
        self._sync_cells()
        await interaction.response.edit_message(embed=self.intro_embed(), view=self)


class WordGuessView(GameView):
    _WORDS: ClassVar[tuple[tuple[str, str], ...]] = (
        ("بغداد", "عاصمة العراق"),
        ("موسيقى", "فن الأصوات والألحان"),
        ("عراق", "بلد عربي في غرب آسيا"),
        ("نخلة", "شجرة تشتهر بالتمر"),
        ("اغنية", "مقطوعة لها لحن وكلمات"),
    )

    def __init__(
        self,
        players: tuple[int, ...],
        host_id: int,
        target_players: int,
    ) -> None:
        super().__init__()
        self.players = players
        self.host_id = host_id
        self.target_players = target_players
        self.word, self.hint = random.choice(self._WORDS)
        self.attempts = dict.fromkeys(players, 0)
        self.finished = False
        letters = list(self.word)
        random.shuffle(letters)
        if "".join(letters) == self.word and len(letters) > 1:
            letters = letters[1:] + letters[:1]
        self.scrambled = " ".join(letters)
        button = discord.ui.Button(
            label="اكتب الكلمة",
            emoji="🔤",
            style=discord.ButtonStyle.primary,
            row=0,
        )
        button.callback = self._open_answer
        self.add_item(button)

    def intro_embed(self) -> discord.Embed:
        attempts = " · ".join(f"<@{player}>: {count}/3" for player, count in self.attempts.items())
        return _embed(
            "🔤 خمن الكلمة",
            f"رتّب الحروف: **{self.scrambled}**\nالتلميح: {self.hint}\n{attempts}",  # noqa: RUF001
        )

    async def _open_answer(self, interaction: discord.Interaction[Any]) -> None:
        player_id = interaction.user.id
        if player_id not in self.players:
            await interaction.response.send_message("هذه الجولة للمشاركين فقط.", ephemeral=True)
            return
        if self.finished or self.attempts[player_id] >= 3:
            await interaction.response.send_message("انتهت الجولة أو محاولاتك.", ephemeral=True)
            return
        await interaction.response.send_modal(WordGuessModal(self, player_id, interaction.message))


class WordGuessModal(discord.ui.Modal, title="خمن الكلمة"):
    answer = discord.ui.TextInput(label="اكتب الكلمة مرتبة", min_length=1, max_length=30)

    def __init__(self, game: WordGuessView, player_id: int, message: Any) -> None:
        super().__init__()
        self.game = game
        self.player_id = player_id
        self.message = message

    async def on_submit(self, interaction: discord.Interaction[Any]) -> None:
        player_id = interaction.user.id
        if player_id != self.player_id or player_id not in self.game.players:
            await interaction.response.send_message("هذه الجولة للمشاركين فقط.", ephemeral=True)
            return
        if self.game.finished or self.game.attempts[player_id] >= 3:
            await interaction.response.send_message("انتهت الجولة أو محاولاتك.", ephemeral=True)
            return
        answer = "".join(str(self.answer.value).casefold().split())
        self.game.attempts[player_id] += 1
        if answer == self.game.word.casefold():
            self.game.finished = True
            title = "🎉 فزت بتخمين الكلمة!"
            detail = f"<@{player_id}> عرف الكلمة **{self.game.word}**."
            await interaction.response.edit_message(
                embed=_embed(title, detail, color=discord.Color.green()),
                view=GameResultView(
                    title,
                    detail,
                    retry=_lobby_retry("word", self.game.host_id, self.game.target_players),
                ),
            )
            return
        exhausted = all(count >= 3 for count in self.game.attempts.values())
        await interaction.response.defer(ephemeral=True)
        if exhausted:
            self.game.finished = True
            detail = f"انتهت محاولات الجميع. الكلمة كانت **{self.game.word}**."
            await self.message.edit(
                embed=_embed("انتهت الجولة", detail),
                view=GameResultView(
                    "انتهت الجولة",
                    detail,
                    retry=_lobby_retry("word", self.game.host_id, self.game.target_players),
                ),
            )
        else:
            await self.message.edit(embed=self.game.intro_embed(), view=self.game)
            detail = f"مو صحيحة. باقي لك **{3 - self.game.attempts[player_id]}** محاولات."
        await interaction.followup.send(detail, ephemeral=True)


QUIZ_QUESTIONS: tuple[tuple[str, tuple[str, str, str, str], int], ...] = (
    ("ما عاصمة العراق؟", ("البصرة", "بغداد", "أربيل", "الموصل"), 1),
    ("كم عدد أيام الأسبوع؟", ("5", "6", "7", "8"), 2),
    ("أي كوكب يُعرف بالكوكب الأحمر؟", ("الزهرة", "المريخ", "المشتري", "عطارد"), 1),
    ("ما أكبر محيط على الأرض؟", ("الهندي", "الأطلسي", "الهادئ", "المتجمد الشمالي"), 2),
    ("كم ضلعاً للمثلث؟", ("2", "3", "4", "5"), 1),
)


class QuizView(GameView):
    def __init__(
        self,
        players: tuple[int, ...],
        host_id: int,
        target_players: int,
    ) -> None:
        super().__init__()
        self.players = players
        self.host_id = host_id
        self.target_players = target_players
        self.finished = False
        self.question, self.options, self.answer_index = random.choice(QUIZ_QUESTIONS)
        for index, option in enumerate(self.options):
            button = discord.ui.Button(
                label=option,
                style=discord.ButtonStyle.primary,
                row=index // 2,
            )

            async def answer(interaction: discord.Interaction[Any], choice: int = index) -> None:
                await self._answer(interaction, choice)

            button.callback = answer
            self.add_item(button)

    def intro_embed(self) -> discord.Embed:
        return _embed("🧠 سؤال سريع", f"{self.question}\nأول لاعب مشارك يجيب إجابة صحيحة يفوز.")

    async def _answer(self, interaction: discord.Interaction[Any], choice: int) -> None:
        if interaction.user.id not in self.players:
            await interaction.response.send_message("هذه الجولة للمشاركين فقط.", ephemeral=True)
            return
        if self.finished:
            await interaction.response.send_message("انتهت الجولة بالفعل.", ephemeral=True)
            return
        if choice != self.answer_index:
            await interaction.response.send_message("مو صحيح، جرّب خياراً آخر.", ephemeral=True)
            return
        self.finished = True
        answer = self.options[self.answer_index]
        title = "✅ إجابة صحيحة!"
        detail = f"فاز <@{interaction.user.id}>! الإجابة: **{answer}**"
        await interaction.response.edit_message(
            embed=_embed(title, detail, color=discord.Color.green()),
            view=GameResultView(
                title,
                detail,
                retry=_lobby_retry("quiz", self.host_id, self.target_players),
            ),
        )


class SpeedChallengeView(GameView):
    def __init__(self, players: tuple[int, ...], host_id: int, target_players: int) -> None:
        super().__init__()
        self.players = players
        self.host_id = host_id
        self.target_players = target_players
        self.ready = False
        self.ended = False
        self.message: Any = None
        self._countdown_task: asyncio.Task[None] | None = None
        self.button = discord.ui.Button(
            label="انتظر الإشارة",
            emoji="⏳",
            style=discord.ButtonStyle.danger,
            row=0,
        )
        self.button.callback = self._press
        self.add_item(self.button)

    def intro_embed(self) -> discord.Embed:
        return _embed("⚡ تحدي السرعة", "لا تضغط قبل ما تتغير الإشارة إلى الأخضر!")

    def start(self, message: Any) -> None:
        self.message = message
        self._countdown_task = asyncio.create_task(self._wait_for_signal())

    async def _wait_for_signal(self) -> None:
        await asyncio.sleep(random.uniform(2.0, 5.0))
        if self.ended or self.message is None:
            return
        self.ready = True
        self.button.label = "اضغط الآن!"
        self.button.emoji = "🟢"
        self.button.style = discord.ButtonStyle.success
        await self.message.edit(embed=self.intro_embed(), view=self)

    async def _press(self, interaction: discord.Interaction[Any]) -> None:
        if interaction.user.id not in self.players:
            await interaction.response.send_message("هذه الجولة للمشاركين فقط.", ephemeral=True)
            return
        if self.ended:
            await interaction.response.send_message("انتهى التحدي.", ephemeral=True)
            return
        self.ended = True
        if self.ready:
            title = "⚡ فاز في التحدي!"
            detail = f"أسرع ضغطة كانت لـ <@{interaction.user.id}>!"
            color = discord.Color.green()
        else:
            title = "ضغطت بسرعة!"
            detail = f"<@{interaction.user.id}> ضغط قبل الإشارة الخضراء."
            color = discord.Color.red()
        if self._countdown_task is not None:
            self._countdown_task.cancel()
        await interaction.response.edit_message(
            embed=_embed(title, detail, color=color),
            view=GameResultView(
                title,
                detail,
                retry=_lobby_retry("speed", self.host_id, self.target_players),
            ),
        )

    async def on_timeout(self) -> None:
        self.ended = True
        if self._countdown_task is not None:
            self._countdown_task.cancel()
