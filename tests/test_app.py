import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import call, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import run_script_linux as app


class ScriptSearchTests(unittest.TestCase):
    def setUp(self):
        self.scripts = [
            Path("/scripts/deploy.sh"),
            Path("/scripts/deploy-prod.py"),
            Path("/scripts/backup.sh"),
            Path("/scripts/clean-temp.py"),
        ]
        self.config = {
            "history": {
                "/scripts/backup.sh": {"count": 8, "last_run": 10},
                "/scripts/deploy.sh": {"count": 2, "last_run": 20},
                "/scripts/deploy-prod.py": {"count": 1, "last_run": 30},
                "/scripts/clean-temp.py": {"count": 0, "last_run": 0},
            },
            "max_results": 10,
            "sort_mode": "mostly_executed",
        }

    def test_default_sort_prefers_most_executed(self):
        result = app.search_scripts(self.scripts, "", self.config)
        self.assertEqual(result[0].name, "backup.sh")

    def test_regex_search_prioritizes_filename_match(self):
        result = app.search_scripts(self.scripts, r"deploy[.]sh$", self.config)
        self.assertEqual(result[0].name, "deploy.sh")

    def test_invalid_regex_falls_back_to_literal_search(self):
        result = app.search_scripts(self.scripts, "[", self.config)
        self.assertEqual(result, [])

    def test_result_limit_is_applied(self):
        self.config["max_results"] = 1
        result = app.search_scripts(self.scripts, "", self.config)
        self.assertEqual(len(result), 1)

    def test_none_sort_preserves_discovery_order(self):
        self.config["sort_mode"] = "none"
        result = app.search_scripts(self.scripts, "", self.config)
        self.assertEqual(result, self.scripts)


class ScriptUtilitiesTests(unittest.TestCase):
    def test_running_script_restores_terminal_without_waiting_for_input(self):
        screen = object()
        config = {"history": {}}
        with patch.object(app.curses, "def_prog_mode") as def_prog_mode:
            with patch.object(app.curses, "endwin") as endwin:
                with patch.object(app.curses, "reset_prog_mode") as reset_prog_mode:
                    with patch.object(app.curses, "curs_set") as curs_set:
                        with patch.object(
                            app, "execute_script", return_value=0
                        ) as execute:
                            with patch.object(app, "_record_execution") as record:
                                with patch(
                                    "builtins.input", side_effect=AssertionError
                                ):
                                    app._run_selected_script(
                                        screen, config, Path("/tmp/job.sh")
                                    )

        execute.assert_called_once_with(Path("/tmp/job.sh"))
        record.assert_called_once_with(config, Path("/tmp/job.sh"))
        self.assertEqual(
            [
                def_prog_mode.call_args,
                endwin.call_args,
                reset_prog_mode.call_args,
                curs_set.call_args,
            ],
            [call(), call(), call(), call(0)],
        )

    def test_main_loop_exits_after_running_selected_script(self):
        class Screen:
            def getmaxyx(self):
                return (24, 80)

            def erase(self):
                pass

            def addnstr(self, *args):
                pass

            def refresh(self):
                pass

            def getch(self):
                return 10

        screen = Screen()
        config = {
            "script_directories": ["/scripts"],
            "max_results": 10,
            "sort_mode": "none",
            "history": {},
        }
        selected_script = Path("/scripts/job.sh")
        with patch.object(app.curses, "curs_set"):
            with patch.object(app.curses, "noecho"):
                with patch.object(
                    app.curses, "start_color", side_effect=app.curses.error
                ):
                    with patch.object(app.curses, "mousemask"):
                        with patch.object(
                            app, "scan_scripts", return_value=[selected_script]
                        ):
                            with patch.object(
                                app, "search_scripts", return_value=[selected_script]
                            ):
                                with patch.object(
                                    app, "_run_selected_script"
                                ) as run_selected:
                                    app._main_loop(screen, config)

        run_selected.assert_called_once_with(screen, config, selected_script)

    def test_setup_wizard_uses_default_shortcut_without_prompting(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            class Screen:
                def getch(self):
                    return ord(" ")

            screen = Screen()
            config = app.copy.deepcopy(app.DEFAULT_CONFIG)
            with patch.object(app, "_draw") as draw:
                with patch.object(
                    app, "_prompt", return_value=temporary_directory
                ) as prompt:
                    with patch.object(app, "save_config") as save_config:
                        with patch.object(app, "apply_gnome_shortcuts") as apply_shortcuts:
                            app._setup_wizard(screen, config)

            prompt.assert_called_once_with(screen, "Script folders")
            save_config.assert_called_once_with(config)
            apply_shortcuts.assert_called_once_with(["Super+Space", ""])
            self.assertEqual(config["shortcuts"], ["Super+Space", ""])
            self.assertTrue(
                any(
                    call.args[1] == "Setup complete"
                    and any("Super+Space" in line for line in call.args[2])
                    for call in draw.call_args_list
                )
            )

    def test_scan_supports_multiple_roots_and_skips_hidden_folders(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            first = root / "first"
            second = root / "second"
            hidden = first / ".hidden"
            first.mkdir()
            second.mkdir()
            hidden.mkdir()
            (first / "one.sh").write_text("echo one\n", encoding="utf-8")
            (second / "two.py").write_text("print('two')\n", encoding="utf-8")
            (hidden / "hidden.sh").write_text("echo hidden\n", encoding="utf-8")
            (first / "notes.txt").write_text("ignore\n", encoding="utf-8")

            found = app.scan_scripts([str(first), str(second)])

            self.assertEqual({path.name for path in found}, {"one.sh", "two.py"})

    def test_execution_command_uses_bash_or_python(self):
        self.assertEqual(app.command_for_script(Path("/tmp/job.sh")), ["bash", "/tmp/job.sh"])
        self.assertEqual(
            app.command_for_script(Path("/tmp/job.py")),
            [sys.executable, "/tmp/job.py"],
        )

    def test_shortcut_is_converted_to_gsettings_format(self):
        self.assertEqual(app._shortcut_to_gsettings("Super+Space"), "<Super>space")
        self.assertEqual(
            app._shortcut_to_gsettings("Ctrl+Alt+R"), "<Control><Alt>r"
        )
        with self.assertRaises(ValueError):
            app._shortcut_to_gsettings("Ctrl+")

    def test_assign_shortcut_shows_desktop_guidance(self):
        class Screen:
            def __init__(self):
                self.keys = iter((ord("5"), ord(" "), ord("q")))

            def getch(self):
                return next(self.keys)

        config = {
            "script_directories": [],
            "max_results": 10,
            "sort_mode": "mostly_executed",
            "shortcuts": ["Super+Space"],
        }
        with patch.object(app, "_draw") as draw:
            app._show_settings(Screen(), config)

        settings_call = next(
            call for call in draw.call_args_list if call.args[1] == "Settings"
        )
        self.assertFalse(
            any("shortcut preferences" in line.lower() for line in settings_call.args[2])
        )
        help_call = next(
            call for call in draw.call_args_list if call.args[1] == "Assign shortcut"
        )
        self.assertTrue(
            any("gtk-launch run-script-linux" in line for line in help_call.args[2])
        )
        self.assertTrue(any("Other desktops:" in line for line in help_call.args[2]))

    def test_gnome_shortcut_registration_uses_canonical_binding(self):
        get_result = app.subprocess.CompletedProcess([], 0, stdout="[]", stderr="")
        set_result = app.subprocess.CompletedProcess([], 0, stdout="", stderr="")
        with patch.dict(os.environ, {"XDG_CURRENT_DESKTOP": "GNOME"}):
            with patch.object(
                app.shutil,
                "which",
                side_effect=lambda command: f"/usr/bin/{command}"
                if command in {"gsettings", "gtk-launch"}
                else None,
            ):
                with patch.object(
                    app.subprocess, "run", side_effect=[get_result, set_result]
                ):
                    with patch.object(app, "_gsettings_set") as set_gsettings:
                        app.apply_gnome_shortcuts(["Ctrl+Alt+R"])

        binding_call = next(
            call for call in set_gsettings.call_args_list if call.args[2] == "binding"
        )
        self.assertEqual(binding_call.args[3], "<Control><Alt>r")
        command_call = next(
            call for call in set_gsettings.call_args_list if call.args[2] == "command"
        )
        self.assertEqual(command_call.args[3], "gtk-launch run-script-linux")

    def test_open_script_folder_uses_default_file_manager(self):
        with patch.object(app.shutil, "which", return_value="/usr/bin/xdg-open"):
            with patch.object(app.subprocess, "Popen") as popen:
                app.open_script_folder(Path("/tmp/scripts/job.sh"))

        popen.assert_called_once_with(["/usr/bin/xdg-open", "/tmp/scripts"])

    def test_alias_validation_rejects_shell_metacharacters(self):
        with self.assertRaises(ValueError):
            app.install_alias(Path("/tmp/job.sh"), "bad;name")

    def test_alias_install_preserves_existing_managed_aliases(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            home = Path(temporary_directory)
            bashrc = home / ".bashrc"
            bashrc.write_text("export PATH=$PATH\n", encoding="utf-8")
            with patch.object(Path, "home", return_value=home):
                app.install_alias(Path("/tmp/first.sh"), "first")
                app.install_alias(Path("/tmp/second.py"), "second")

            contents = bashrc.read_text(encoding="utf-8")
            self.assertIn("alias first=", contents)
            self.assertIn("alias second=", contents)
            self.assertIn("export PATH=$PATH", contents)

    def test_new_terminal_runs_python_with_current_interpreter(self):
        def find_terminal(name):
            return "/usr/bin/gnome-terminal" if name == "gnome-terminal" else None

        with patch.object(app.shutil, "which", side_effect=find_terminal):
            with patch.object(app.subprocess, "Popen") as popen:
                app.launch_in_new_terminal(Path("/tmp/job.py"))

        command = popen.call_args.args[0]
        self.assertIn(sys.executable, command)
        self.assertIn("/tmp/job.py", command)

    def test_startup_entry_is_user_scoped_and_only_accepts_shell_scripts(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            with patch.dict(os.environ, {"XDG_CONFIG_HOME": temporary_directory}):
                entry = app.add_to_startup(Path("/tmp/startup job.sh"))
                self.assertEqual(entry.parent, Path(temporary_directory) / "autostart")
                self.assertIn('Exec=bash "/tmp/startup job.sh"', entry.read_text())
                with self.assertRaises(ValueError):
                    app.add_to_startup(Path("/tmp/startup.py"))


if __name__ == "__main__":
    unittest.main()
