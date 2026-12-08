import curses
import unittest
from unittest.mock import Mock, patch

import run_script_linux


class HandleMouseClickTests(unittest.TestCase):
    def test_ignores_button_press_event(self) -> None:
        button_state = getattr(curses, "BUTTON1_PRESSED", 0)
        if not button_state:
            self.skipTest("curses does not provide BUTTON1_PRESSED")
        region = [(4, 1, 10, "key", ord("3"))]
        with patch.object(
            curses, "getmouse", return_value=(0, 3, 4, 0, button_state)
        ):
            self.assertIsNone(run_script_linux._handle_mouse_click(region))

    def test_recognizes_button_release_and_click_events(self) -> None:
        region = [(4, 1, 10, "key", ord("3"))]
        for event in ("BUTTON1_RELEASED", "BUTTON1_CLICKED"):
            with self.subTest(event=event):
                button_state = getattr(curses, event, 0)
                if not button_state:
                    continue
                with patch.object(
                    curses, "getmouse", return_value=(0, 3, 4, 0, button_state)
                ):
                    self.assertEqual(
                        run_script_linux._handle_mouse_click(region),
                        ("key", ord("3")),
                    )


class RegressionTests(unittest.TestCase):
    def test_running_selected_script_waits_before_closing(self) -> None:
        with (
            patch.object(run_script_linux.curses, "def_prog_mode"),
            patch.object(run_script_linux.curses, "endwin"),
            patch.object(run_script_linux.curses, "reset_prog_mode"),
            patch.object(run_script_linux.curses, "curs_set"),
            patch.object(run_script_linux, "execute_script", return_value=0),
            patch.object(run_script_linux, "_record_execution"),
            patch("builtins.input") as input_prompt,
        ):
            run_script_linux._run_selected_script(
                Mock(), {}, run_script_linux.Path("/tmp/example.sh")
            )

        input_prompt.assert_called_once_with("Press Enter to close this window...")

    def test_run_curses_uses_short_escape_delay(self) -> None:
        stdscr = Mock()
        with (
            patch.object(run_script_linux.curses, "set_escdelay") as set_escdelay,
            patch.object(run_script_linux, "_wait_for_terminal_size", return_value=False),
        ):
            run_script_linux._run_curses(stdscr, {})

        set_escdelay.assert_called_once_with(50)
        stdscr.keypad.assert_called_once_with(True)

    def test_recognizes_f4_exit_keys(self) -> None:
        f4_key = getattr(curses, "KEY_F4", curses.KEY_F0 + 4)
        self.assertTrue(run_script_linux._is_exit_key(f4_key))
        self.assertTrue(run_script_linux._is_exit_key(curses.KEY_F0 + 4))
        self.assertFalse(run_script_linux._is_exit_key(curses.KEY_F0 + 2))
        self.assertFalse(run_script_linux._is_exit_key(curses.KEY_F0 + 3))

    def test_sort_scripts_ignores_malformed_history_entries(self) -> None:
        scripts = [
            run_script_linux.Path("/tmp/valid.sh"),
            run_script_linux.Path("/tmp/malformed.sh"),
        ]
        config = {
            "history": {
                str(scripts[0]): {"count": "not-a-number"},
                str(scripts[1]): None,
            },
            "sort_mode": "mostly_executed",
        }

        self.assertEqual(
            run_script_linux._sort_scripts(scripts, config),
            sorted(scripts, key=lambda path: path.name.casefold()),
        )

        config["sort_mode"] = "recently_executed"
        self.assertEqual(
            run_script_linux._sort_scripts(scripts, config),
            sorted(scripts, key=lambda path: path.name.casefold()),
        )

    def test_launch_in_new_terminal_reports_popen_error(self) -> None:
        script = run_script_linux.Path("/tmp/example.sh")
        with (
            patch.object(
                run_script_linux,
                "_terminal_command",
                return_value=["xterm", "-e", "bash"],
            ),
            patch.object(run_script_linux.subprocess, "Popen", side_effect=OSError("denied")),
        ):
            with self.assertRaisesRegex(RuntimeError, "Could not open a terminal"):
                run_script_linux.launch_in_new_terminal(script)


if __name__ == "__main__":
    unittest.main()
