"""Acceptance coverage for TT-01 through TT-18."""

import ast
from collections import Counter
from copy import deepcopy
import os
from pathlib import Path
import subprocess
import unittest

import tictactoe as game_module


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "tictactoe.py"
X_WIN_MOVES = (("a1", "b2"), ("c1", "a1"), ("c2", "c1"))
O_WIN_MOVES = (("c2", "b1"), ("a2", "c2"))
REVERSIBLE_CYCLE = (
    ("a1", "b1"),
    ("a2", "b2"),
    ("b1", "a1"),
    ("b2", "a2"),
)


def state_snapshot(game):
    return (
        dict(game.cells),
        game.player,
        deepcopy(game.history),
        Counter(game.position_counts),
        game.draw_offered_by,
        game.result,
    )


def play_moves(moves):
    game = game_module.GameState()
    for source, destination in moves:
        outcome = game.move(source, destination)
        if not outcome.accepted:
            raise AssertionError(outcome.message)
    return game


def run_cli(entries):
    environment = dict(os.environ)
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    transcript = "".join(f"{entry}\n" for entry in entries)
    return subprocess.run(
        ["/usr/bin/python3", str(SCRIPT)],
        cwd=ROOT,
        env=environment,
        input=transcript,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )


class ThreeToeAcceptanceTests(unittest.TestCase):
    def test_tt_01_program_is_local_terminal_only(self):
        process = run_cli(())
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertEqual(process.stderr, "")
        self.assertIn("ThreeToe\n", process.stdout)
        self.assertIn("X to move", process.stdout)

        tree = ast.parse(SCRIPT.read_text(encoding="utf-8"))
        imports = {
            node.names[0].name.split(".")[0]
            for node in ast.walk(tree)
            if isinstance(node, ast.Import)
        }
        imports.update(
            node.module.split(".")[0]
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom) and node.module != "__future__"
        )
        self.assertLessEqual(imports, {"collections", "dataclasses", "typing"})

    def test_tt_02_grid_has_nine_unique_coordinate_mappings(self):
        expected = tuple(
            f"{column}{row}"
            for row in ("1", "2", "3")
            for column in ("a", "b", "c")
        )
        self.assertEqual(game_module.COLUMNS, ("a", "b", "c"))
        self.assertEqual(game_module.ROWS, ("1", "2", "3"))
        self.assertEqual(game_module.COORDINATES, expected)
        self.assertEqual(len(set(game_module.COORDINATES)), 9)
        self.assertEqual(
            game_module.COORD_TO_INDEX,
            {coordinate: index for index, coordinate in enumerate(expected)},
        )

    def test_tt_03_fixed_opening_and_x_to_act(self):
        game = game_module.GameState()
        self.assertEqual(
            game.cells,
            {
                "a1": "X", "b1": " ", "c1": "O",
                "a2": "O", "b2": " ", "c2": "X",
                "a3": "X", "b3": " ", "c3": "O",
            },
        )
        self.assertEqual(game.player, "X")
        rendered = game_module.render_board(game.cells)
        self.assertIn("1 | X |   | O |", rendered)
        self.assertIn("2 | O |   | X |", rendered)
        self.assertIn("3 | X |   | O |", rendered)

    def test_tt_04_source_destination_move_syntax(self):
        examples = {
            "a1 b1": ("move", "a1", "b1"),
            "c2 a2": ("move", "c2", "a2"),
            "A3 C3": ("move", "a3", "c3"),
        }
        for text, expected in examples.items():
            with self.subTest(text=text):
                self.assertEqual(game_module.parse_turn_input(text), expected)

    def test_tt_05_pieces_jump_near_far_and_over_an_intervening_piece(self):
        self.assertTrue(game_module.GameState().move("a1", "b1").accepted)
        self.assertTrue(game_module.GameState().move("a1", "b3").accepted)

        game = game_module.GameState()
        self.assertTrue(game.move("c2", "b2").accepted)
        self.assertTrue(game.move("c3", "b3").accepted)
        outcome = game.move("a1", "c3")
        self.assertTrue(outcome.accepted)
        self.assertEqual(game.cells["b2"], "X")
        self.assertEqual(game.cells["c3"], "X")

    def test_tt_06_legal_move_changes_endpoints_preserves_counts_and_passes_turn(self):
        game = game_module.GameState()
        before = dict(game.cells)
        outcome = game.move("a1", "b1")
        self.assertTrue(outcome.accepted)
        changed = {
            coordinate
            for coordinate in game_module.COORDINATES
            if before[coordinate] != game.cells[coordinate]
        }
        self.assertEqual(changed, {"a1", "b1"})
        self.assertEqual(Counter(game.cells.values())["X"], 3)
        self.assertEqual(Counter(game.cells.values())["O"], 3)
        self.assertEqual(game.player, "O")

    def test_tt_07_all_invalid_classes_leave_complete_state_unchanged(self):
        invalid_entries = (
            "a1",
            "d4 b1",
            "b1 b2",
            "a2 b1",
            "a1 c1",
            "a1 a1",
        )
        for entry in invalid_entries:
            with self.subTest(entry=entry):
                game = game_module.GameState()
                before = state_snapshot(game)
                outcome = game_module.apply_turn_input(game, entry)
                self.assertFalse(outcome.accepted)
                self.assertEqual(state_snapshot(game), before)

        process = run_cli(("not a move",))
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertIn("Enter a move as <source> <destination>, or D.", process.stdout)
        self.assertEqual(process.stdout.count("X to move"), 2)

    def test_tt_08_exactly_eight_win_lines_and_nonwinning_controls(self):
        self.assertEqual(len(game_module.WIN_LINES), 8)
        self.assertEqual(len(set(game_module.WIN_LINES)), 8)
        for line in game_module.WIN_LINES:
            with self.subTest(line=line):
                cells = {coordinate: " " for coordinate in game_module.COORDINATES}
                for coordinate in line:
                    cells[coordinate] = "X"
                self.assertTrue(game_module.is_winner(cells, "X"))
                cells[line[-1]] = "O"
                self.assertFalse(game_module.is_winner(cells, "X"))

        x_game = play_moves(X_WIN_MOVES)
        o_game = play_moves(O_WIN_MOVES)
        self.assertEqual(x_game.result, "X Wins!")
        self.assertEqual(o_game.result, "O Wins!")
        control = game_module.GameState()
        self.assertTrue(control.move("a1", "b1").accepted)
        self.assertIsNone(control.result)

    def test_tt_09_either_player_can_offer_without_moving_or_counting(self):
        games = (game_module.GameState(), play_moves((O_WIN_MOVES[0],)))
        for game, expected_player in zip(games, ("X", "O")):
            with self.subTest(player=expected_player):
                cells = dict(game.cells)
                counts = Counter(game.position_counts)
                self.assertEqual(game.player, expected_player)
                outcome = game_module.apply_turn_input(game, "D")
                self.assertTrue(outcome.accepted)
                self.assertEqual(game.cells, cells)
                self.assertEqual(game.position_counts, counts)
                self.assertEqual(game.player, expected_player)
                self.assertEqual(game.history[-1], {"type": "draw_offer", "player": expected_player})

    def test_tt_10_draw_yes_no_and_invalid_response_paths(self):
        game = game_module.GameState()
        game.offer_draw()
        before_invalid = state_snapshot(game)
        invalid = game.respond_to_draw("perhaps")
        self.assertFalse(invalid.accepted)
        self.assertEqual(state_snapshot(game), before_invalid)
        declined = game.respond_to_draw("n")
        self.assertTrue(declined.accepted)
        self.assertEqual(game.player, "X")
        self.assertIsNone(game.draw_offered_by)
        self.assertIsNone(game.result)

        accepted_game = game_module.GameState()
        accepted_game.offer_draw()
        accepted = accepted_game.respond_to_draw("y")
        self.assertTrue(accepted.accepted)
        self.assertEqual(accepted.result, "Draw!")
        self.assertEqual(accepted_game.result, "Draw!")

    def test_tt_11_position_identity_includes_all_cells_and_next_player(self):
        game = game_module.GameState()
        position = game_module.canonical_position(game.cells, "X")
        self.assertEqual(position, game_module.canonical_position(dict(game.cells), "X"))
        self.assertNotEqual(position, game_module.canonical_position(game.cells, "O"))
        changed = dict(game.cells)
        changed["b1"] = "X"
        self.assertNotEqual(position, game_module.canonical_position(changed, "X"))

    def test_tt_12_only_opening_and_legal_post_turn_positions_are_counted(self):
        game = game_module.GameState()
        opening = game_module.canonical_position(game.cells, "X")
        self.assertEqual(game.position_counts, Counter({opening: 1}))

        self.assertFalse(game_module.apply_turn_input(game, "not a move").accepted)
        game.offer_draw()
        self.assertFalse(game.respond_to_draw("maybe").accepted)
        game.respond_to_draw("n")
        self.assertEqual(game.position_counts, Counter({opening: 1}))

        self.assertTrue(game.move("a1", "b1").accepted)
        resulting = game_module.canonical_position(game.cells, "O")
        self.assertEqual(game.position_counts[resulting], 1)
        self.assertEqual(sum(game.position_counts.values()), 2)

    def test_tt_13_third_nonconsecutive_occurrence_draws_but_second_does_not(self):
        game = game_module.GameState()
        opening = game_module.canonical_position(game.cells, "X")
        for move in REVERSIBLE_CYCLE:
            self.assertTrue(game.move(*move).accepted)
        self.assertEqual(game.position_counts[opening], 2)
        self.assertIsNone(game.result)

        for move in REVERSIBLE_CYCLE:
            outcome = game.move(*move)
            self.assertTrue(outcome.accepted)
        self.assertEqual(game.position_counts[opening], 3)
        self.assertEqual(game.result, "Draw!")

    def test_tt_14_history_order_fields_and_invalid_exclusion(self):
        game = game_module.GameState()
        game.offer_draw()
        game.respond_to_draw("n")
        length_before_invalid = len(game.history)
        self.assertFalse(game_module.apply_turn_input(game, "bad").accepted)
        self.assertEqual(len(game.history), length_before_invalid)
        game.move("a1", "b1")
        move_position = game_module.canonical_position(game.cells, "O")
        game.offer_draw()
        game.respond_to_draw("y")

        self.assertEqual(
            [event["type"] for event in game.history],
            ["opening", "draw_offer", "draw_response", "move", "draw_offer", "draw_response", "result"],
        )
        self.assertEqual(
            game.history[3],
            {
                "type": "move",
                "player": "X",
                "source": "a1",
                "destination": "b1",
                "position": move_position,
            },
        )
        self.assertEqual(game.history[4], {"type": "draw_offer", "player": "O"})
        self.assertEqual(game.history[5], {"type": "draw_response", "player": "X", "accepted": True})
        self.assertEqual(game.history[6], {"type": "result", "result": "Draw!"})

    def test_tt_15_replay_reconstructs_win_agreement_and_threefold_histories(self):
        win = play_moves(X_WIN_MOVES)
        agreement = game_module.GameState()
        agreement.offer_draw()
        agreement.respond_to_draw("y")
        threefold = play_moves(REVERSIBLE_CYCLE + REVERSIBLE_CYCLE)

        for game in (win, agreement, threefold):
            with self.subTest(result=game.result, events=len(game.history)):
                replayed = game_module.replay_history(game.history)
                recorded_positions = tuple(
                    event["position"]
                    for event in game.history
                    if event["type"] in ("opening", "move")
                )
                self.assertEqual(replayed.positions, recorded_positions)
                self.assertEqual(replayed.cells, game.cells)
                self.assertEqual(replayed.next_player, game.player)
                self.assertEqual(replayed.result, game.result)

    def test_tt_16_each_terminal_result_has_one_boxed_coordinate_board(self):
        cases = (
            (X_WIN_MOVES, "X Wins!"),
            (O_WIN_MOVES, "O Wins!"),
        )
        for moves, result in cases:
            entries = tuple(f"{source} {destination}" for source, destination in moves) + ("n",)
            process = run_cli(entries)
            expected_game = play_moves(moves)
            final_board = game_module.render_final_board(expected_game.cells, result)
            with self.subTest(result=result):
                self.assertEqual(process.returncode, 0, process.stderr)
                self.assertEqual(process.stdout.count(result), 1)
                self.assertEqual(process.stdout.count(final_board), 1)

        draw_process = run_cli(("d", "y", "n"))
        draw_game = game_module.GameState()
        draw_game.offer_draw()
        draw_game.respond_to_draw("y")
        final_draw = game_module.render_final_board(draw_game.cells, "Draw!")
        self.assertEqual(draw_process.returncode, 0, draw_process.stderr)
        self.assertEqual(draw_process.stdout.count("Draw!"), 1)
        self.assertEqual(draw_process.stdout.count(final_draw), 1)

    def test_tt_17_play_again_exact_prompt_yes_no_and_invalid_reprompt(self):
        no_process = run_cli(("d", "y", "n"))
        self.assertEqual(no_process.returncode, 0, no_process.stderr)
        self.assertEqual(no_process.stdout.count(game_module.PLAY_AGAIN_PROMPT), 1)
        self.assertEqual(no_process.stdout.count("X to move"), 1)

        retry_yes_process = run_cli(("d", "y", "perhaps", "y"))
        self.assertEqual(retry_yes_process.returncode, 0, retry_yes_process.stderr)
        self.assertEqual(retry_yes_process.stdout.count(game_module.PLAY_AGAIN_PROMPT), 2)
        self.assertIn("Please enter y or n.", retry_yes_process.stdout)
        self.assertEqual(retry_yes_process.stdout.count("X to move"), 2)

    def test_tt_18_reset_clears_every_per_game_value_and_cli_replays_fresh(self):
        game = game_module.GameState()
        game.move("c2", "b1")
        game.offer_draw()
        self.assertIsNotNone(game.draw_offered_by)
        game.reset()

        fresh = game_module.GameState()
        self.assertEqual(state_snapshot(game), state_snapshot(fresh))
        self.assertEqual(sum(game.position_counts.values()), 1)

        game.offer_draw()
        game.respond_to_draw("y")
        self.assertEqual(game.result, "Draw!")
        game.reset()
        self.assertEqual(state_snapshot(game), state_snapshot(fresh))

        process = run_cli(("d", "y", "y", "d", "y", "n"))
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertEqual(process.stdout.count("X to move"), 2)
        self.assertEqual(process.stdout.count("Draw!"), 2)


if __name__ == "__main__":
    unittest.main()
