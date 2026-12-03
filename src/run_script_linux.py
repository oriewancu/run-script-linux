#!/usr/bin/env python3
"""A small terminal launcher for shell and Python script collections."""

from __future__ import annotations

import curses
import copy
import difflib
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any


APP_NAME = "run-script-linux"
CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / APP_NAME
CONFIG_FILE = CONFIG_DIR / "config.json"
GNOME_MEDIA_SCHEMA = "org.gnome.settings-daemon.plugins.media-keys"
GNOME_CUSTOM_SCHEMA = (
    "org.gnome.settings-daemon.plugins.media-keys.custom-keybinding"
)
ALIAS_BEGIN = "# >>> run-script-linux aliases >>>"
ALIAS_END = "# <<< run-script-linux aliases <<<"
DEFAULT_CONFIG: dict[str, Any] = {
    "script_directories": [],
    "shortcuts": ["Super+Space", ""],
    "max_results": 10,
    "sort_mode": "mostly_executed",
    "history": {},
}


def load_config() -> dict[str, Any]:
    if not CONFIG_FILE.exists():
        return copy.deepcopy(DEFAULT_CONFIG)
    try:
        with CONFIG_FILE.open(encoding="utf-8") as config_file:
            data = json.load(config_file)
    except (OSError, json.JSONDecodeError) as error:
        raise RuntimeError(f"Could not read {CONFIG_FILE}: {error}") from error

    config = DEFAULT_CONFIG.copy()
    if not isinstance(data, dict):
        raise RuntimeError(f"Invalid configuration format in {CONFIG_FILE}")
    config.update(data)
    if not isinstance(config["script_directories"], list):
        raise RuntimeError(f"Invalid script_directories in {CONFIG_FILE}")
    if not isinstance(config["shortcuts"], list):
        raise RuntimeError(f"Invalid shortcuts in {CONFIG_FILE}")
    try:
        config["max_results"] = max(1, min(200, int(config["max_results"])))
    except (TypeError, ValueError) as error:
        raise RuntimeError(f"Invalid max_results in {CONFIG_FILE}") from error
    config["script_directories"] = [
        str(Path(path).expanduser())
        for path in config["script_directories"]
        if isinstance(path, str)
    ]
    config["shortcuts"] = [
        str(shortcut) for shortcut in config["shortcuts"] if isinstance(shortcut, str)
    ]
    if config["sort_mode"] not in {"mostly_executed", "recently_executed", "none"}:
        config["sort_mode"] = "mostly_executed"
    if not isinstance(config["history"], dict):
        config["history"] = {}
    return config


def save_config(config: dict[str, Any]) -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    try:
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", dir=CONFIG_DIR, delete=False
        ) as config_file:
            json.dump(config, config_file, indent=2)
            config_file.write("\n")
            temporary_path = Path(config_file.name)
        temporary_path.replace(CONFIG_FILE)
    except OSError as error:
        raise RuntimeError(f"Could not save {CONFIG_FILE}: {error}") from error


def scan_scripts(directories: list[str]) -> list[Path]:
    scripts: dict[str, Path] = {}
    for location in directories:
        root = Path(location).expanduser()
        if not root.is_dir():
            continue
        for current, subdirectories, files in os.walk(root, followlinks=False):
            subdirectories[:] = [
                directory
                for directory in subdirectories
                if not directory.startswith(".")
                and not (Path(current) / directory).is_symlink()
            ]
            for filename in files:
                if Path(filename).suffix.lower() not in {".sh", ".py"}:
                    continue
                path = Path(current) / filename
                if path.is_file():
                    scripts[str(path.resolve())] = path.resolve()
    return list(scripts.values())


def _sort_scripts(scripts: list[Path], config: dict[str, Any]) -> list[Path]:
    history = config["history"]
    mode = config["sort_mode"]
    if mode == "mostly_executed":
        return sorted(
            scripts,
            key=lambda path: (
                -int(history.get(str(path), {}).get("count", 0)),
                path.name.casefold(),
            ),
        )
    if mode == "recently_executed":
        return sorted(
            scripts,
            key=lambda path: (
                -float(history.get(str(path), {}).get("last_run", 0)),
                path.name.casefold(),
            ),
        )
    return scripts


def search_scripts(
    scripts: list[Path], query: str, config: dict[str, Any]
) -> list[Path]:
    if not query:
        return _sort_scripts(scripts, config)[: config["max_results"]]

    try:
        pattern = re.compile(query, re.IGNORECASE)
    except re.error:
        pattern = re.compile(re.escape(query), re.IGNORECASE)

    ranked: list[tuple[tuple[int, int, int, str], Path]] = []
    folded_query = query.casefold()
    for path in scripts:
        name = path.name
        folded_name = name.casefold()
        match = pattern.search(name)
        if folded_name == folded_query:
            rank = 0
        elif folded_name.startswith(folded_query):
            rank = 1
        elif folded_query in folded_name:
            rank = 2
        elif match:
            rank = 3
        else:
            ratio = difflib.SequenceMatcher(None, folded_query, folded_name).ratio()
            if ratio < 0.45:
                continue
            rank = 4
        ranked.append(
            (
                (
                    rank,
                    -len(match.group()) if match else 0,
                    match.start() if match else 0,
                    folded_name,
                ),
                path,
            )
        )
    ranked.sort(key=lambda result: result[0])
    return [path for _, path in ranked[: config["max_results"]]]


def command_for_script(path: Path) -> list[str]:
    if path.suffix.lower() == ".sh":
        return ["bash", str(path)]
    return [sys.executable, str(path)]


def execute_script(path: Path) -> int:
    try:
        return subprocess.run(command_for_script(path), check=False).returncode
    except OSError as error:
        raise RuntimeError(f"Could not start {path}: {error}") from error


def _desktop_quote(value: str) -> str:
    escaped = (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("`", "\\`")
        .replace("$", "\\$")
    )
    return f'"{escaped}"'


def add_to_startup(path: Path) -> Path:
    if path.suffix.lower() != ".sh":
        raise ValueError("Only .sh scripts can be added to startup.")
    startup_directory = (
        Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
        / "autostart"
    )
    startup_directory.mkdir(parents=True, exist_ok=True)
    identity = hashlib.sha256(str(path.resolve()).encode("utf-8")).hexdigest()[:10]
    entry_path = startup_directory / f"run-script-linux-{path.stem}-{identity}.desktop"
    contents = "\n".join(
        [
            "[Desktop Entry]",
            "Type=Application",
            f"Name={path.stem}",
            f"Exec=bash {_desktop_quote(str(path.resolve()))}",
            "Terminal=false",
            "X-GNOME-Autostart-enabled=true",
            "",
        ]
    )
    entry_path.write_text(contents, encoding="utf-8")
    entry_path.chmod(0o644)
    return entry_path


def install_alias(path: Path, alias_name: str) -> Path:
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]*", alias_name):
        raise ValueError("Alias names must start with a letter or underscore.")
    bashrc = Path.home() / ".bashrc"
    existing = bashrc.read_text(encoding="utf-8") if bashrc.exists() else ""
    block_pattern = re.compile(
        rf"(?ms)^{re.escape(ALIAS_BEGIN)}\n.*?^{re.escape(ALIAS_END)}\n?"
    )
    managed_block = block_pattern.search(existing)
    managed_lines = (
        managed_block.group(0).splitlines()[1:-1] if managed_block else []
    )
    existing = block_pattern.sub("", existing).rstrip()
    executable = "bash" if path.suffix.lower() == ".sh" else sys.executable
    alias_command = f"{shlex.quote(executable)} {shlex.quote(str(path.resolve()))}"
    alias_line = f"alias {alias_name}={shlex.quote(alias_command)}"
    managed_lines = [
        line for line in managed_lines if not line.startswith(f"alias {alias_name}=")
    ]
    managed_lines.append(alias_line)
    block = "\n".join([ALIAS_BEGIN, *managed_lines, ALIAS_END])
    contents = f"{existing}\n\n{block}\n" if existing else f"{block}\n"
    bashrc.write_text(contents, encoding="utf-8")
    return bashrc


def _terminal_command(command: list[str]) -> list[str]:
    terminal = next(
        (
            executable
            for executable in (
                "gnome-terminal",
                "konsole",
                "xfce4-terminal",
                "x-terminal-emulator",
                "xterm",
            )
            if shutil.which(executable)
        ),
        None,
    )
    if terminal is None:
        raise RuntimeError("No supported terminal emulator was found.")
    if terminal == "gnome-terminal":
        return [terminal, "--", *command]
    return [terminal, "-e", *command]


def launch_in_new_terminal(path: Path) -> None:
    execution = command_for_script(path)
    command = [
        "bash",
        "-c",
        '"$@"; result=$?; printf "\\nScript exited with status %s. " "$result"; '
        'read -r -p "Press Enter to close this window..." _; exit "$result"',
        "run-script-linux",
        *execution,
    ]
    try:
        subprocess.Popen(_terminal_command(command))
    except OSError as error:
        raise RuntimeError(f"Could not open {terminal}: {error}") from error


def open_script_folder(path: Path) -> None:
    file_manager = shutil.which("xdg-open")
    if not file_manager:
        raise RuntimeError("Could not find xdg-open to open the script folder.")
    try:
        subprocess.Popen([file_manager, str(path.resolve().parent)])
    except OSError as error:
        raise RuntimeError(f"Could not open the folder for {path}: {error}") from error


def _shortcut_to_gsettings(shortcut: str) -> str:
    parts = [part.strip() for part in shortcut.split("+") if part.strip()]
    if not parts:
        raise ValueError("A shortcut must include a key.")

    modifiers = {
        "super": "<Super>",
        "ctrl": "<Control>",
        "control": "<Control>",
        "alt": "<Alt>",
        "shift": "<Shift>",
    }
    key_parts = parts[:-1]
    key = parts[-1]
    if any(part.casefold() not in modifiers for part in key_parts):
        raise ValueError(f"Unsupported shortcut: {shortcut}")
    if key.casefold() in modifiers:
        raise ValueError("A shortcut must include a key after its modifiers.")
    if key.casefold() == "space":
        key = "space"
    elif len(key) == 1:
        key = key.lower()
    elif not re.fullmatch(r"F(?:[1-9]|1[0-2])|[A-Za-z][A-Za-z0-9]*", key):
        raise ValueError(f"Unsupported shortcut key: {key}")
    return "".join(modifiers[part.casefold()] for part in key_parts) + key


def _gsettings_set(schema: str, path: str | None, key: str, value: str) -> None:
    schema_path = f"{schema}:{path}" if path else schema
    command = ["gsettings", "set", schema_path]
    command.extend([key, json.dumps(value)])
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or f"gsettings failed for {key}")


def apply_gnome_shortcuts(shortcuts: list[str]) -> None:
    if os.environ.get("XDG_CURRENT_DESKTOP", "").casefold().find("gnome") < 0:
        return
    if not shutil.which("gsettings"):
        raise RuntimeError("GNOME was detected, but gsettings is not installed.")

    try:
        result = subprocess.run(
            ["gsettings", "get", GNOME_MEDIA_SCHEMA, "custom-keybindings"],
            check=True,
            capture_output=True,
            text=True,
        )
    except subprocess.CalledProcessError as error:
        detail = error.stderr.strip() if error.stderr else "gsettings failed."
        raise RuntimeError(f"Could not read GNOME shortcuts: {detail}") from error
    value = result.stdout.strip()
    if value.startswith("@as "):
        value = value[4:]
    try:
        paths = json.loads(value.replace("'", '"'))
    except json.JSONDecodeError as error:
        raise RuntimeError(f"Could not read GNOME custom shortcuts: {value}") from error

    owned_paths = [path for path in paths if "/run-script-linux/" in path]
    paths = [path for path in paths if path not in owned_paths]
    active_shortcuts = [shortcut.strip() for shortcut in shortcuts if shortcut.strip()]
    for index, shortcut in enumerate(active_shortcuts):
        key_path = (
            f"/org/gnome/settings-daemon/plugins/media-keys/"
            f"custom-keybindings/run-script-linux/custom{index}/"
        )
        paths.append(key_path)
        _gsettings_set(
            GNOME_CUSTOM_SCHEMA, key_path, "name", f"Run Script Linux {index + 1}"
        )
        _gsettings_set(
            GNOME_CUSTOM_SCHEMA,
            key_path,
            "command",
            shlex.join(
                _terminal_command(
                    [sys.executable, str(Path(__file__).resolve())]
                )
            ),
        )
        binding = _shortcut_to_gsettings(shortcut)
        _gsettings_set(GNOME_CUSTOM_SCHEMA, key_path, "binding", binding)

    serialized_paths = "[" + ", ".join(json.dumps(path) for path in paths) + "]"
    result = subprocess.run(
        [
            "gsettings",
            "set",
            GNOME_MEDIA_SCHEMA,
            "custom-keybindings",
            serialized_paths,
        ],
        capture_output=True,
        text=True,
    )
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or "Could not register GNOME shortcuts.")


def _draw(stdscr: Any, title: str, lines: list[str], footer: str = "") -> None:
    stdscr.erase()
    height, width = stdscr.getmaxyx()
    stdscr.addnstr(0, 0, title, max(0, width - 1), curses.A_BOLD)
    for index, line in enumerate(lines[: max(0, height - 2)], start=2):
        stdscr.addnstr(index, 0, line, max(0, width - 1))
    if footer and height > 1:
        stdscr.addnstr(height - 1, 0, footer, max(0, width - 1), curses.A_DIM)
    stdscr.refresh()


def _prompt(stdscr: Any, label: str, default: str = "") -> str | None:
    curses.echo()
    curses.curs_set(1)
    height, width = stdscr.getmaxyx()
    row = height - 2
    stdscr.move(row, 0)
    stdscr.clrtoeol()
    prompt = f"{label}{f' [{default}]' if default else ''}: "
    stdscr.addnstr(row, 0, prompt, max(0, width - 1))
    stdscr.refresh()
    try:
        answer = stdscr.getstr(
            row, min(len(prompt), width - 1), max(1, width - len(prompt) - 1)
        )
    finally:
        curses.noecho()
        curses.curs_set(0)
    value = answer.decode("utf-8", errors="replace").strip()
    if value.lower() == "cancel":
        return None
    return value or default


def _message(stdscr: Any, text: str) -> None:
    _draw(stdscr, APP_NAME, [text], "Press any key to continue")
    stdscr.getch()


def _capture_shortcut(stdscr: Any) -> str | None:
    _draw(
        stdscr,
        "Assign shortcut",
        [
            "Press the shortcut keys now.",
            "Use Ctrl or Alt with a key; Escape cancels.",
            "Super keys are handled by the desktop and cannot be captured here.",
        ],
    )
    key = stdscr.getch()
    modifier = ""
    if key == 27:
        stdscr.timeout(150)
        try:
            following = stdscr.getch()
        finally:
            stdscr.timeout(-1)
        if following == -1:
            return None
        key = following
        modifier = "Alt+"

    if 1 <= key <= 26:
        return f"{modifier}Ctrl+{chr(key + 96)}"
    if key == ord(" "):
        return f"{modifier}Space"
    if key in (curses.KEY_BACKSPACE, 127, 8):
        return f"{modifier}BackSpace"
    for number in range(1, 13):
        if key == curses.KEY_F0 + number:
            return f"{modifier}F{number}"
    if 32 <= key <= 126:
        char = chr(key)
        if char.isalpha() and char.isupper():
            return f"{modifier}Shift+{char.lower()}"
        return f"{modifier}{char}"
    _message(stdscr, "That key is not supported for a global shortcut.")
    return None


def _setup_wizard(stdscr: Any, config: dict[str, Any]) -> None:
    _draw(
        stdscr,
        "Welcome to Run Script Linux",
        [
            "Add one or more folders containing .sh and .py scripts.",
            "Separate multiple folders with commas. Scanning is recursive.",
            "Example: /home/scripts, ~/my-project/scripts",
            "Type cancel to exit setup.",
        ],
    )
    locations = _prompt(stdscr, "Script folders")
    if locations is None:
        raise RuntimeError("Initial setup was cancelled.")
    folders: list[str] = []
    for location in locations.split(","):
        folder = Path(location.strip()).expanduser()
        if not folder.is_dir():
            raise RuntimeError(f"Script folder does not exist: {folder}")
        folders.append(str(folder.resolve()))
    if not folders:
        raise RuntimeError("Add at least one valid script folder.")
    config["script_directories"] = list(dict.fromkeys(folders))
    _draw(
        stdscr,
        "Global shortcuts",
        [
            "Use Super+Space by default. Separate additional shortcuts with commas.",
            "Leave a comma at the end to keep one shortcut slot unassigned.",
            "Shortcut registration is automatic on GNOME; other desktops may need",
            "the launcher added manually in their keyboard-shortcuts settings.",
        ],
    )
    shortcuts = _prompt(stdscr, "Shortcuts", "Super+Space,")
    if shortcuts is None:
        raise RuntimeError("Initial setup was cancelled.")
    config["shortcuts"] = [part.strip() for part in shortcuts.split(",")]
    save_config(config)
    apply_gnome_shortcuts(config["shortcuts"])


def _show_settings(stdscr: Any, config: dict[str, Any]) -> None:
    while True:
        shortcuts = ", ".join(
            f"{index + 1}: {shortcut or '(unassigned)'}"
            for index, shortcut in enumerate(config["shortcuts"])
        )
        lines = [
            "Script folders:",
            *[
                f"  {index + 1}. {folder}"
                for index, folder in enumerate(config["script_directories"])
            ],
            f"Maximum results: {config['max_results']}",
            f"Sort: {config['sort_mode'].replace('_', ' ').title()}",
            f"Shortcuts: {shortcuts}",
            "",
            "1 Add folder   2 Remove folder   3 Max results",
            "4 Sort order   5 Assign shortcut Q Back",
        ]
        _draw(stdscr, "Settings", lines)
        key = stdscr.getch()
        if key in (ord("q"), ord("Q"), 27):
            return
        try:
            if key == ord("1"):
                answer = _prompt(stdscr, "Folder to add")
                if answer:
                    folder = Path(answer).expanduser()
                    if not folder.is_dir():
                        raise ValueError(f"Folder does not exist: {folder}")
                    resolved = str(folder.resolve())
                    if resolved not in config["script_directories"]:
                        config["script_directories"].append(resolved)
            elif key == ord("2"):
                answer = _prompt(stdscr, "Folder number to remove")
                if answer and answer.isdigit():
                    index = int(answer) - 1
                    if 0 <= index < len(config["script_directories"]):
                        config["script_directories"].pop(index)
            elif key == ord("3"):
                answer = _prompt(stdscr, "Maximum results", str(config["max_results"]))
                if answer:
                    config["max_results"] = max(1, min(200, int(answer)))
            elif key == ord("4"):
                _draw(
                    stdscr,
                    "Sort order",
                    [
                        "1 Mostly executed",
                        "2 Recently executed",
                        "3 None (discovery order)",
                        "Q Cancel",
                    ],
                )
                choice = stdscr.getch()
                config["sort_mode"] = {
                    ord("1"): "mostly_executed",
                    ord("2"): "recently_executed",
                    ord("3"): "none",
                }.get(choice, config["sort_mode"])
            elif key == ord("5"):
                slot_count = max(1, len(config["shortcuts"]))
                answer = _prompt(stdscr, f"Shortcut slot (1-{slot_count})", "1")
                if answer and answer.isdigit():
                    index = int(answer) - 1
                    if not 0 <= index < slot_count:
                        raise ValueError("Shortcut slot is out of range.")
                    shortcut = _capture_shortcut(stdscr)
                    if shortcut:
                        while len(config["shortcuts"]) <= index:
                            config["shortcuts"].append("")
                        config["shortcuts"][index] = shortcut
                        apply_gnome_shortcuts(config["shortcuts"])
            else:
                continue
            save_config(config)
        except (ValueError, RuntimeError) as error:
            _message(stdscr, str(error))


def _selected_action(stdscr: Any, path: Path) -> None:
    actions = [
        "1 Execute in a new terminal",
        "2 Add .sh script to startup",
        "3 Install as a .bashrc alias",
        "4 Information / open script folder",
    ]
    while True:
        _draw(
            stdscr,
            f"Actions: {path.name}",
            [*actions, "Q Back"],
            "Click an action or press its number",
        )
        key = stdscr.getch()
        if key == curses.KEY_MOUSE:
            try:
                _, _, mouse_y, _, mouse_state = curses.getmouse()
            except curses.error:
                continue
            if mouse_state & (curses.BUTTON1_CLICKED | curses.BUTTON1_PRESSED):
                if 2 <= mouse_y < 2 + len(actions):
                    key = ord(str(mouse_y - 1))
                else:
                    continue
            else:
                continue
        try:
            if key in (ord("q"), ord("Q"), 27):
                return
            if key == ord("1"):
                launch_in_new_terminal(path)
                _message(stdscr, "Opened a new terminal.")
            elif key == ord("2"):
                entry = add_to_startup(path)
                _message(stdscr, f"Added startup entry: {entry}")
            elif key == ord("3"):
                alias_name = _prompt(stdscr, "Alias name", path.stem)
                if alias_name is None:
                    continue
                bashrc = install_alias(path, alias_name)
                _message(stdscr, f"Added alias to {bashrc}. Run: source ~/.bashrc")
            elif key == ord("4"):
                while True:
                    script_type = (
                        "Bash" if path.suffix.lower() == ".sh" else "Python"
                    )
                    _draw(
                        stdscr,
                        "Script information",
                        [
                            f"Name: {path.name}",
                            f"Type: {script_type}",
                            f"Location: {path.resolve()}",
                            "",
                            "1 Open containing folder",
                            "Q Back",
                        ],
                        "Click Location / Open folder or press 1",
                    )
                    info_key = stdscr.getch()
                    if info_key == curses.KEY_MOUSE:
                        try:
                            _, _, mouse_y, _, mouse_state = curses.getmouse()
                        except curses.error:
                            continue
                        if mouse_state & (
                            curses.BUTTON1_CLICKED | curses.BUTTON1_PRESSED
                        ):
                            if mouse_y in (4, 6):
                                info_key = ord("1")
                            else:
                                continue
                        else:
                            continue
                    if info_key in (ord("q"), ord("Q"), 27):
                        break
                    if info_key == ord("1"):
                        try:
                            open_script_folder(path)
                            _message(stdscr, "Opened the script folder.")
                        except (OSError, RuntimeError) as error:
                            _message(stdscr, str(error))
                continue
        except (OSError, RuntimeError, ValueError) as error:
            _message(stdscr, str(error))


def _record_execution(config: dict[str, Any], path: Path) -> None:
    key = str(path)
    record = config["history"].get(key, {})
    config["history"][key] = {
        "count": int(record.get("count", 0)) + 1,
        "last_run": time.time(),
    }
    save_config(config)


def _run_selected_script(stdscr: Any, config: dict[str, Any], path: Path) -> None:
    curses.def_prog_mode()
    curses.endwin()
    try:
        exit_code = execute_script(path)
        _record_execution(config, path)
        input(f"\nScript exited with status {exit_code}. Press Enter to return...")
    except (OSError, RuntimeError) as error:
        input(f"\n{error}\nPress Enter to return...")
    curses.reset_prog_mode()
    curses.curs_set(0)


def _main_loop(stdscr: Any, config: dict[str, Any]) -> None:
    curses.curs_set(0)
    curses.noecho()
    try:
        curses.start_color()
        curses.use_default_colors()
        curses.init_pair(1, curses.COLOR_CYAN, -1)
        curses.init_pair(2, curses.COLOR_BLACK, curses.COLOR_CYAN)
        curses.init_pair(3, curses.COLOR_YELLOW, -1)
        color_enabled = True
    except curses.error:
        color_enabled = False
    curses.mousemask(curses.ALL_MOUSE_EVENTS)
    query = ""
    selected = 0
    last_clicked: tuple[int, float] | None = None
    while True:
        scripts = scan_scripts(config["script_directories"])
        matches = search_scripts(scripts, query, config)
        if matches:
            selected = min(selected, len(matches) - 1)
        else:
            selected = 0

        height, width = stdscr.getmaxyx()
        stdscr.erase()
        stdscr.addnstr(
            0,
            0,
            " RUN SCRIPT LINUX  /  SCRIPT MANAGER",
            max(0, width - 1),
            curses.A_BOLD | (curses.color_pair(1) if color_enabled else 0),
        )
        stdscr.addnstr(1, 0, "-" * max(0, width - 1), max(0, width - 1), curses.A_DIM)
        stdscr.addnstr(
            3,
            0,
            f" Search  > {query}",
            max(0, width - 1),
            curses.color_pair(3) if color_enabled else curses.A_BOLD,
        )
        stdscr.addnstr(4, 0, "-" * max(0, width - 1), max(0, width - 1), curses.A_DIM)
        list_top = 5
        list_height = max(0, height - list_top - 2)
        first_visible = max(0, selected - list_height + 1)
        visible_matches = matches[first_visible : first_visible + list_height]
        for index, path in enumerate(visible_matches):
            script_type = "Bash" if path.suffix.lower() == ".sh" else "Python"
            label = f"  {path.name}    {script_type}"
            is_selected = first_visible + index == selected
            attr = curses.A_BOLD if is_selected else curses.A_NORMAL
            if is_selected:
                attr |= curses.color_pair(2) if color_enabled else curses.A_REVERSE
            stdscr.addnstr(list_top + index, 0, label, max(0, width - 1), attr)
        if not matches:
            stdscr.addnstr(list_top, 0, "  No scripts found.", max(0, width - 1))
        stdscr.addnstr(
            height - 1,
            0,
            "Wheel/Up/Down scroll  Enter run  A/F2 actions  S/F3 settings  Double-click run  Right-click menu  Q quit",
            max(0, width - 1),
            curses.A_DIM,
        )
        stdscr.refresh()

        key = stdscr.getch()
        if key in (ord("Q"), curses.KEY_F0 + 10):
            return
        if key in (curses.KEY_UP,):
            selected = max(0, selected - 1)
        elif key in (curses.KEY_DOWN,):
            selected = min(max(0, len(matches) - 1), selected + 1)
        elif key in (curses.KEY_ENTER, 10, 13):
            if matches:
                _run_selected_script(stdscr, config, matches[selected])
        elif key in (ord("A"), curses.KEY_F0 + 2):
            if matches:
                _selected_action(stdscr, matches[selected])
        elif key in (ord("S"), curses.KEY_F0 + 3):
            _show_settings(stdscr, config)
            query = ""
            selected = 0
        elif key in (27,):
            query = ""
            selected = 0
        elif key in (curses.KEY_BACKSPACE, 127, 8):
            query = query[:-1]
            selected = 0
        elif key == curses.KEY_MOUSE:
            try:
                _, _, mouse_y, _, mouse_state = curses.getmouse()
            except curses.error:
                continue
            if mouse_state & getattr(curses, "BUTTON4_PRESSED", 0):
                selected = max(0, selected - 3)
                continue
            if mouse_state & getattr(curses, "BUTTON5_PRESSED", 0):
                selected = min(max(0, len(matches) - 1), selected + 3)
                continue
            if list_top <= mouse_y < list_top + list_height:
                clicked = first_visible + mouse_y - list_top
                if clicked >= len(matches):
                    continue
                selected = clicked
                if mouse_state & (
                    getattr(curses, "BUTTON3_CLICKED", 0)
                    | getattr(curses, "BUTTON3_PRESSED", 0)
                ):
                    _selected_action(stdscr, matches[selected])
                    last_clicked = None
                elif mouse_state & getattr(curses, "BUTTON1_DOUBLE_CLICKED", 0):
                    _run_selected_script(stdscr, config, matches[selected])
                    last_clicked = None
                elif mouse_state & getattr(curses, "BUTTON1_PRESSED", 0):
                    now = time.monotonic()
                    if last_clicked and last_clicked[0] == clicked and now - last_clicked[1] < 0.45:
                        _run_selected_script(stdscr, config, matches[selected])
                        last_clicked = None
                    else:
                        last_clicked = (clicked, now)
                elif mouse_state & getattr(curses, "BUTTON1_CLICKED", 0):
                    last_clicked = None
        elif 32 <= key <= 0x10FFFF:
            query += chr(key)
            selected = 0


def run_app() -> int:
    config = load_config()
    try:
        curses.wrapper(_run_curses, config)
    except (RuntimeError, OSError, curses.error) as error:
        print(f"{APP_NAME}: {error}", file=sys.stderr)
        return 1
    return 0


def _run_curses(stdscr: Any, config: dict[str, Any]) -> None:
    stdscr.keypad(True)
    if not config["script_directories"]:
        _setup_wizard(stdscr, config)
    _main_loop(stdscr, config)


def main() -> int:
    if len(sys.argv) > 1 and sys.argv[1] in {"--help", "-h"}:
        print("Usage: run-script-linux [--help]\nLaunch the interactive script finder.")
        return 0
    return run_app()


if __name__ == "__main__":
    raise SystemExit(main())
