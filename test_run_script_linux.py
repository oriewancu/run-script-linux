import curses
import unittest
from unittest.mock import patch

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


if __name__ == "__main__":
    unittest.main()
