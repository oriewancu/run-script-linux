import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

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
