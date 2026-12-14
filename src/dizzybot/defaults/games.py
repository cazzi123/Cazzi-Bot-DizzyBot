from __future__ import annotations

import asyncio
import random
from collections.abc import Callable
from typing import Any, ClassVar

import discord

GAME_OPTIONS = (
    ("rps", "حجر ورقة مقص", "✊", "العب ضد البوت."),
    ("number", "تخمين الرقم", "🔢", "خمّن رقماً من 1 إلى 50 خلال 5 محاولات."),
    ("xo", "XO", "❎", "العب ضد شخص آخر من السيرفر."),
    ("word", "خمن الكلمة", "🔤", "رتّب الحروف واكتب الكلمة الصحيحة."),
    ("quiz", "أسئلة سريعة", "🧠", "اختر الإجابة الصحيحة من الخيارات."),
    ("speed", "تحدي السرعة", "⚡", "انتظر الإشارة الخضراء واضغط بسرعة."),
)


def games_embed() -> discord.Embed:
    entries = "\n".join(
        f"{emoji} **{name}** — {description}" for _, name, emoji, description in GAME_OPTIONS
    )
    return discord.Embed(
        title="🎮 ألعاب Cazzi BOT",
        description=f"اختار لعبة من القائمة: \n\n{entries}",
        color=discord.Color.blurple(),
    )


def _embed(title: str, description: str, *, color: discord.Color | None = None) -> discord.Embed:
    return discord.Embed(
        title=title,
        description=description,
        color=color or discord.Color.blurple(),
    )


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
        game = self.select_game.values[0]
        player_id = interaction.user.id
        if game == "rps":
            view: GameView = RockPaperScissorsView(player_id)
        elif game == "number":
            view = NumberGuessView(player_id)
        elif game == "xo":
            view = TicTacToeLobbyView(player_id)
        elif game == "word":
            view = WordGuessView(player_id)
        elif game == "quiz":
            view = QuizView()
        else:
            view = SpeedChallengeView()
        await interaction.response.edit_message(embed=view.intro_embed(), view=view)
        if isinstance(view, SpeedChallengeView):
            view.start(interaction.message)


class GameView(discord.ui.View):
    def __init__(self) -> None:
        super().__init__(timeout=300)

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


class GameDoneView(GameView):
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
        if isinstance(view, SpeedChallengeView):
            view.start(interaction.message)


class RockPaperScissorsView(GameView):
    _CHOICES: ClassVar[dict[str, str]] = {"حجر": "✊", "ورقة": "✋", "مقص": "✌️"}

    def __init__(self, player_id: int) -> None:
        super().__init__()
        self._player_id = player_id
        for choice, emoji in self._CHOICES.items():
            button = discord.ui.Button(label=choice, emoji=emoji, style=discord.ButtonStyle.primary)

            async def choose(interaction: discord.Interaction[Any], selected: str = choice) -> None:
                await self._choose(interaction, selected)

            button.callback = choose
            self.add_item(button)

    def intro_embed(self) -> discord.Embed:
        return _embed("✊ حجر ورقة مقص", "اختار حركتك حتى تلعب ضد البوت.")

    async def _choose(self, interaction: discord.Interaction[Any], selected: str) -> None:
        if interaction.user.id != self._player_id:
            await interaction.response.send_message("هذه الجولة للاعب الذي بدأها.", ephemeral=True)
            return
        bot_choice = random.choice(tuple(self._CHOICES))
        if selected == bot_choice:
            result = "تعادل!"
        elif (selected, bot_choice) in {
            ("حجر", "مقص"),
            ("ورقة", "حجر"),
            ("مقص", "ورقة"),
        }:
            result = "فزت! 🎉"
        else:
            result = "فاز البوت هذه المرة."
        description = (
            f"اختيارك: {self._CHOICES[selected]} **{selected}**\n"
            f"اختيار البوت: {self._CHOICES[bot_choice]} **{bot_choice}**\n\n{result}"
        )
        await interaction.response.edit_message(
            embed=_embed("نتيجة حجر ورقة مقص", description, color=discord.Color.green()),
            view=GameDoneView(
                "نتيجة حجر ورقة مقص",
                description,
                retry=lambda: RockPaperScissorsView(self._player_id),
            ),
        )


class NumberGuessView(GameView):
    def __init__(self, player_id: int) -> None:
        super().__init__()
        self.player_id = player_id
        self.secret = random.randint(1, 50)
        self.attempts = 0
        button = discord.ui.Button(
            label="اكتب تخمينك",
            emoji="🔢",
            style=discord.ButtonStyle.primary,
            row=0,
        )
        button.callback = self._open_guess
        self.add_item(button)

    def intro_embed(self) -> discord.Embed:
        return _embed(
            "🔢 تخمين الرقم", "اختر **اكتب تخمينك**. عندك 5 محاولات لتخمين رقم من 1 إلى 50."
        )

    async def _open_guess(self, interaction: discord.Interaction[Any]) -> None:
        if interaction.user.id != self.player_id:
            await interaction.response.send_message("هذه اللعبة للاعب الذي بدأها.", ephemeral=True)
            return
        await interaction.response.send_modal(NumberGuessModal(self, interaction.message))


class NumberGuessModal(discord.ui.Modal, title="تخمين الرقم"):
    guess = discord.ui.TextInput(label="رقم من 1 إلى 50", min_length=1, max_length=2)

    def __init__(self, game: NumberGuessView, message: Any) -> None:
        super().__init__()
        self.game = game
        self.message = message

    async def on_submit(self, interaction: discord.Interaction[Any]) -> None:
        if interaction.user.id != self.game.player_id:
            await interaction.response.send_message("هذه اللعبة للاعب الذي بدأها.", ephemeral=True)
            return
        value = str(self.guess.value).strip()
        if not value.isdigit() or not 1 <= int(value) <= 50:
            await interaction.response.send_message("اكتب رقماً من 1 إلى 50.", ephemeral=True)
            return
        guessed = int(value)
        self.game.attempts += 1
        if guessed == self.game.secret:
            title = "🎉 صحيح!"
            detail = f"خمنت الرقم **{self.game.secret}** خلال {self.game.attempts} محاولة."
            done = True
        elif self.game.attempts >= 5:
            title = "انتهت المحاولات"
            detail = f"الرقم الصحيح كان **{self.game.secret}**."
            done = True
        else:
            title = "مو هذا الرقم"
            hint = "أعلى" if guessed < self.game.secret else "أقل"
            detail = f"جرّب رقماً **{hint}** من {guessed}. بقيت **{5 - self.game.attempts}** محاولات."
            done = False
        await interaction.response.defer(ephemeral=True)
        if done:
            await self.message.edit(
                embed=_embed(title, detail, color=discord.Color.green()),
                view=GameDoneView(
                    title,
                    detail,
                    retry=lambda: NumberGuessView(self.game.player_id),
                ),
            )
        else:
            await self.message.edit(embed=_embed(title, detail), view=self.game)
        await interaction.followup.send(detail, ephemeral=True)


class TicTacToeLobbyView(GameView):
    def __init__(self, starter_id: int) -> None:
        super().__init__()
        self.starter_id = starter_id

    def intro_embed(self) -> discord.Embed:
        return _embed(
            "❎ XO",
            f"<@{self.starter_id}> يبدأ بـ **X**. لاعب ثاني يضغط الانضمام حتى تبدأ اللعبة.",
        )

    @discord.ui.button(label="انضم للعبة", emoji="✅", style=discord.ButtonStyle.success, row=0)
    async def join_game(
        self, interaction: discord.Interaction[Any], _button: discord.ui.Button[Any]
    ) -> None:
        if interaction.user.id == self.starter_id:
            await interaction.response.send_message("لازم لاعب ثاني ينضم وياك.", ephemeral=True)
            return
        view = TicTacToeBoardView(self.starter_id, interaction.user.id)
        await interaction.response.edit_message(embed=view.intro_embed(), view=view)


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

    def __init__(self, x_player_id: int, o_player_id: int) -> None:
        super().__init__()
        self.x_player_id = x_player_id
        self.o_player_id = o_player_id
        self.turn = x_player_id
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
            f"X: <@{self.x_player_id}>  ·  O: <@{self.o_player_id}>\n"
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
                disabled=bool(mark) or self.finished,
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
        if interaction.user.id not in {self.x_player_id, self.o_player_id}:
            await interaction.response.send_message("هذه الجولة بين لاعبين محددين.", ephemeral=True)
            return
        if interaction.user.id != self.turn:
            await interaction.response.send_message("انتظر دورك.", ephemeral=True)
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
                view=GameDoneView(
                    "انتهت لعبة XO",
                    detail,
                    retry=lambda: TicTacToeLobbyView(self.x_player_id),
                ),
            )
            return
        if all(self.board):
            self.finished = True
            detail = "تعادل! ماكو فائز بهالجولة."
            await interaction.response.edit_message(
                embed=_embed("تعادل في XO", detail),
                view=GameDoneView(
                    "تعادل في XO",
                    detail,
                    retry=lambda: TicTacToeLobbyView(self.x_player_id),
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

    def __init__(self, player_id: int) -> None:
        super().__init__()
        self.player_id = player_id
        self.word, self.hint = random.choice(self._WORDS)
        self.attempts = 0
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
        return _embed(
            "🔤 خمن الكلمة",
            f"رتّب الحروف: **{self.scrambled}**\nالتلميح: {self.hint}\nعندك 3 محاولات.",  # noqa: RUF001
        )

    async def _open_answer(self, interaction: discord.Interaction[Any]) -> None:
        if interaction.user.id != self.player_id:
            await interaction.response.send_message("هذه اللعبة للاعب الذي بدأها.", ephemeral=True)
            return
        await interaction.response.send_modal(WordGuessModal(self, interaction.message))


class WordGuessModal(discord.ui.Modal, title="خمن الكلمة"):
    answer = discord.ui.TextInput(label="اكتب الكلمة مرتبة", min_length=1, max_length=30)

    def __init__(self, game: WordGuessView, message: Any) -> None:
        super().__init__()
        self.game = game
        self.message = message

    async def on_submit(self, interaction: discord.Interaction[Any]) -> None:
        if interaction.user.id != self.game.player_id:
            await interaction.response.send_message("هذه اللعبة للاعب الذي بدأها.", ephemeral=True)
            return
        answer = "".join(str(self.answer.value).casefold().split())
        self.game.attempts += 1
        if answer == self.game.word.casefold():
            title = "🎉 إجابة صحيحة!"
            detail = f"الكلمة هي **{self.game.word}**. أحسنت!"
            done = True
        elif self.game.attempts >= 3:
            title = "انتهت المحاولات"
            detail = f"الكلمة الصحيحة كانت **{self.game.word}**."
            done = True
        else:
            title = "مو هي الكلمة"
            detail = f"حاول مرة ثانية. بقيت **{3 - self.game.attempts}** محاولات."
            done = False
        await interaction.response.defer(ephemeral=True)
        if done:
            await self.message.edit(
                embed=_embed(title, detail, color=discord.Color.green()),
                view=GameDoneView(
                    title,
                    detail,
                    retry=lambda: WordGuessView(self.game.player_id),
                ),
            )
        else:
            await self.message.edit(embed=_embed(title, detail), view=self.game)
        await interaction.followup.send(detail, ephemeral=True)


QUIZ_QUESTIONS: tuple[tuple[str, tuple[str, str, str, str], int], ...] = (
    ("ما عاصمة العراق؟", ("البصرة", "بغداد", "أربيل", "الموصل"), 1),
    ("كم عدد أيام الأسبوع؟", ("5", "6", "7", "8"), 2),
    ("أي كوكب يُعرف بالكوكب الأحمر؟", ("الزهرة", "المريخ", "المشتري", "عطارد"), 1),
    ("ما أكبر محيط على الأرض؟", ("الهندي", "الأطلسي", "الهادئ", "المتجمد الشمالي"), 2),
    ("كم ضلعاً للمثلث؟", ("2", "3", "4", "5"), 1),
)


class QuizView(GameView):
    def __init__(self) -> None:
        super().__init__()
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
        return _embed("🧠 سؤال سريع", self.question)

    async def _answer(self, interaction: discord.Interaction[Any], choice: int) -> None:
        correct = choice == self.answer_index
        answer = self.options[self.answer_index]
        title = "✅ إجابة صحيحة!" if correct else "❌ إجابة غير صحيحة"
        detail = f"{interaction.user.mention} أجاب.\nالإجابة الصحيحة: **{answer}**"  # noqa: RUF001
        await interaction.response.edit_message(
            embed=_embed(
                title,
                detail,
                color=discord.Color.green() if correct else discord.Color.red(),
            ),
            view=GameDoneView(
                title,
                detail,
                retry=QuizView,
            ),
        )


class SpeedChallengeView(GameView):
    def __init__(self) -> None:
        super().__init__()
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
        if self.ended:
            await interaction.response.send_message("انتهى التحدي.", ephemeral=True)
            return
        self.ended = True
        if self.ready:
            title = "⚡ فاز في التحدي!"
            detail = f"أسرع ضغطة كانت لـ {interaction.user.mention}!"
            color = discord.Color.green()
        else:
            title = "ضغطت بسرعة!"
            detail = f"{interaction.user.mention} ضغط قبل الإشارة الخضراء. جولة جديدة؟"
            color = discord.Color.red()
        if self._countdown_task is not None:
            self._countdown_task.cancel()
        await interaction.response.edit_message(
            embed=_embed(title, detail, color=color),
            view=GameDoneView(title, detail, retry=SpeedChallengeView),
        )

    async def on_timeout(self) -> None:
        self.ended = True
        if self._countdown_task is not None:
            self._countdown_task.cancel()
