"""ThreeToe: a two-player movement game for a local terminal."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import Mapping, Optional, Sequence, Tuple


TITLE = "ThreeToe"
COLUMNS = ("a", "b", "c")
ROWS = ("1", "2", "3")
COORDINATES = tuple(f"{column}{row}" for row in ROWS for column in COLUMNS)
COORD_TO_INDEX = {coordinate: index for index, coordinate in enumerate(COORDINATES)}
WIN_LINES = (
    ("a1", "b1", "c1"),
    ("a2", "b2", "c2"),
    ("a3", "b3", "c3"),
    ("a1", "a2", "a3"),
    ("b1", "b2", "b3"),
    ("c1", "c2", "c3"),
    ("a1", "b2", "c3"),
    ("a3", "b2", "c1"),
)
OPENING_CELLS = {
    "a1": "X",
    "b1": " ",
    "c1": "O",
    "a2": "O",
    "b2": " ",
    "c2": "X",
    "a3": "X",
    "b3": " ",
    "c3": "O",
}
PLAY_AGAIN_PROMPT = "Do you want to play again? (y/n):"
DRAW_RESULT = "Draw!"

Position = Tuple[str, ...]


def other_player(player: str) -> str:
    """Return the mark belonging to the other player."""

    return "O" if player == "X" else "X"


def canonical_position(cells: Mapping[str, str], next_player: str) -> Position:
    """Return an immutable identity containing every cell and the next player."""

    return tuple(cells[coordinate] for coordinate in COORDINATES) + (next_player,)


def is_winner(cells: Mapping[str, str], mark: str) -> bool:
    """Return whether *mark* owns one of the eight ThreeToe lines."""

    return any(all(cells[coordinate] == mark for coordinate in line) for line in WIN_LINES)


def render_board(cells: Mapping[str, str]) -> str:
    """Render all nine squares with their row and column coordinates."""

    lines = ["    a   b   c", "  +---+---+---+"]
    for row in ROWS:
        values = [cells[f"{column}{row}"] for column in COLUMNS]
        lines.append(f"{row} | {values[0]} | {values[1]} | {values[2]} |")
        lines.append("  +---+---+---+")
    return "\n".join(lines)


def render_final_board(cells: Mapping[str, str], result: str) -> str:
    """Render one coordinate-labelled final board in a visible outer box."""

    if result not in ("X Wins!", "O Wins!", DRAW_RESULT):
        raise ValueError("unknown terminal result")
    content = [TITLE, *render_board(cells).splitlines(), result]
    width = max(len(line) for line in content)
    border = "+" + "-" * (width + 2) + "+"
    body = [f"| {line:<{width}} |" for line in content]
    return "\n".join([border, *body, border])


@dataclass(frozen=True)
class ActionOutcome:
    """The observable outcome of a requested state transition."""

    accepted: bool
    message: str = ""
    result: Optional[str] = None


class GameState:
    """Pure ThreeToe state and transitions, independent of terminal I/O."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        """Restore every per-game value to the fixed opening state."""

        self.cells = dict(OPENING_CELLS)
        self.player = "X"
        self.result: Optional[str] = None
        self.draw_offered_by: Optional[str] = None
        opening = canonical_position(self.cells, self.player)
        self.history = [{"type": "opening", "position": opening}]
        self.position_counts: Counter[Position] = Counter({opening: 1})

    def move(self, source: str, destination: str) -> ActionOutcome:
        """Move the active player's piece if the complete request is legal."""

        if self.result is not None:
            return ActionOutcome(False, "The game is already over.")
        if self.draw_offered_by is not None:
            return ActionOutcome(False, "Answer the draw offer first.")

        source = source.strip().lower() if isinstance(source, str) else ""
        destination = destination.strip().lower() if isinstance(destination, str) else ""
        if source not in COORD_TO_INDEX or destination not in COORD_TO_INDEX:
            return ActionOutcome(False, "Use coordinates a1 through c3.")
        if source == destination:
            return ActionOutcome(False, "Source and destination must differ.")
        if self.cells[source] == " ":
            return ActionOutcome(False, "The source square is empty.")
        if self.cells[source] != self.player:
            return ActionOutcome(False, "That piece belongs to the other player.")
        if self.cells[destination] != " ":
            return ActionOutcome(False, "The destination square is occupied.")

        mover = self.player
        next_cells = dict(self.cells)
        next_cells[source] = " "
        next_cells[destination] = mover
        self.cells = next_cells
        self.player = other_player(mover)
        position = canonical_position(self.cells, self.player)
        self.position_counts[position] += 1
        self.history.append(
            {
                "type": "move",
                "player": mover,
                "source": source,
                "destination": destination,
                "position": position,
            }
        )

        if is_winner(self.cells, mover):
            self._finish(f"{mover} Wins!")
        elif self.position_counts[position] == 3:
            self._finish(DRAW_RESULT)
        return ActionOutcome(True, result=self.result)

    def offer_draw(self) -> ActionOutcome:
        """Record a draw offer while leaving board, turn, and counts unchanged."""

        if self.result is not None:
            return ActionOutcome(False, "The game is already over.")
        if self.draw_offered_by is not None:
            return ActionOutcome(False, "A draw offer is already pending.")
        self.draw_offered_by = self.player
        self.history.append({"type": "draw_offer", "player": self.player})
        return ActionOutcome(True)

    def respond_to_draw(self, response: str) -> ActionOutcome:
        """Accept or decline the pending offer; invalid replies do nothing."""

        if self.draw_offered_by is None:
            return ActionOutcome(False, "There is no draw offer to answer.")
        normalized = response.strip().lower() if isinstance(response, str) else ""
        if normalized not in ("y", "n"):
            return ActionOutcome(False, "Please enter y or n.")

        responder = other_player(self.draw_offered_by)
        accepted = normalized == "y"
        self.history.append(
            {"type": "draw_response", "player": responder, "accepted": accepted}
        )
        self.draw_offered_by = None
        if accepted:
            self._finish(DRAW_RESULT)
        return ActionOutcome(True, result=self.result)

    def _finish(self, result: str) -> None:
        self.result = result
        self.history.append({"type": "result", "result": result})


def parse_turn_input(text: str) -> Optional[Tuple[str, ...]]:
    """Parse ``D`` or a two-coordinate move without changing game state."""

    words = text.strip().lower().split() if isinstance(text, str) else []
    if words == ["d"]:
        return ("draw",)
    if len(words) != 2 or any(word not in COORD_TO_INDEX for word in words):
        return None
    return ("move", words[0], words[1])


def apply_turn_input(game: GameState, text: str) -> ActionOutcome:
    """Apply one complete turn-prompt entry to *game*."""

    parsed = parse_turn_input(text)
    if parsed is None:
        return ActionOutcome(False, "Enter a move as <source> <destination>, or D.")
    if parsed[0] == "draw":
        return game.offer_draw()
    return game.move(parsed[1], parsed[2])


@dataclass(frozen=True)
class ReplayResult:
    """State reconstructed solely from an ordered ThreeToe history."""

    positions: Tuple[Position, ...]
    cells: Mapping[str, str]
    next_player: str
    result: Optional[str]


def replay_history(history: Sequence[Mapping[str, object]]) -> ReplayResult:
    """Replay and validate a recorded history from the fixed opening."""

    if not history:
        raise ValueError("history has no opening event")

    cells = dict(OPENING_CELLS)
    player = "X"
    opening = canonical_position(cells, player)
    first = history[0]
    if first.get("type") != "opening" or first.get("position") != opening:
        raise ValueError("history does not start at the fixed opening")

    positions = [opening]
    counts: Counter[Position] = Counter({opening: 1})
    pending_offer: Optional[str] = None
    expected_result: Optional[str] = None
    result: Optional[str] = None

    for event in history[1:]:
        event_type = event.get("type")
        if result is not None:
            raise ValueError("history continues after its terminal result")
        if expected_result is not None and event_type != "result":
            raise ValueError("terminal transition is missing its result event")

        if event_type == "move":
            if pending_offer is not None:
                raise ValueError("move recorded during draw negotiation")
            mover = event.get("player")
            source = event.get("source")
            destination = event.get("destination")
            if mover != player:
                raise ValueError("move recorded for the wrong player")
            if source not in COORD_TO_INDEX or destination not in COORD_TO_INDEX:
                raise ValueError("move contains an unknown coordinate")
            if source == destination or cells[source] != mover or cells[destination] != " ":
                raise ValueError("history contains an illegal move")

            cells[source] = " "
            cells[destination] = str(mover)
            player = other_player(player)
            position = canonical_position(cells, player)
            if event.get("position") != position:
                raise ValueError("recorded position does not match the move")
            positions.append(position)
            counts[position] += 1
            if is_winner(cells, str(mover)):
                expected_result = f"{mover} Wins!"
            elif counts[position] == 3:
                expected_result = DRAW_RESULT

        elif event_type == "draw_offer":
            if pending_offer is not None or event.get("player") != player:
                raise ValueError("invalid draw offer event")
            pending_offer = player

        elif event_type == "draw_response":
            if pending_offer is None:
                raise ValueError("draw response has no offer")
            accepted = event.get("accepted")
            if event.get("player") != other_player(pending_offer) or not isinstance(accepted, bool):
                raise ValueError("invalid draw response event")
            pending_offer = None
            if accepted:
                expected_result = DRAW_RESULT

        elif event_type == "result":
            if expected_result is None or event.get("result") != expected_result:
                raise ValueError("terminal result does not match the replayed state")
            result = expected_result
            expected_result = None

        else:
            raise ValueError("history contains an unknown event")

    if expected_result is not None:
        raise ValueError("history ends before its terminal result event")
    return ReplayResult(tuple(positions), dict(cells), player, result)


def _read(prompt: str) -> Optional[str]:
    try:
        return input(prompt).strip()
    except EOFError:
        print()
        return None


def play_game(game: GameState) -> bool:
    """Run prompts until *game* ends; return false when input closes early."""

    while game.result is None:
        entry = _read(f"{game.player} to move (<source> <destination> or D): ")
        if entry is None:
            return False
        outcome = apply_turn_input(game, entry)
        if not outcome.accepted:
            print(outcome.message)
            continue

        if game.draw_offered_by is not None:
            responder = other_player(game.draw_offered_by)
            while game.draw_offered_by is not None:
                response = _read(f"{responder}, accept draw? (y/n): ")
                if response is None:
                    return False
                outcome = game.respond_to_draw(response)
                if not outcome.accepted:
                    print(outcome.message)
            continue

        if game.result is None:
            print(render_board(game.cells))
    return True


def main() -> None:
    """Run one or more complete local terminal games."""

    while True:
        game = GameState()
        print(TITLE)
        print(render_board(game.cells))
        if not play_game(game):
            return
        print(render_final_board(game.cells, game.result or DRAW_RESULT))

        while True:
            response = _read(PLAY_AGAIN_PROMPT)
            if response is None or response.strip().lower() == "n":
                return
            if response.strip().lower() == "y":
                print()
                break
            print("Please enter y or n.")


if __name__ == "__main__":
    main()
