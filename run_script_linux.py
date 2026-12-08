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
    history: dict[str, dict[str, int | float]] = {}
    for path, record in config["history"].items():
        if not isinstance(path, str) or not isinstance(record, dict):
            continue
        try:
            count = max(0, int(record.get("count", 0)))
        except (TypeError, ValueError, OverflowError):
            count = 0
        try:
            last_run = max(0.0, float(record.get("last_run", 0)))
        except (TypeError, ValueError, OverflowError):
            last_run = 0.0
        history[path] = {"count": count, "last_run": last_run}
    config["history"] = history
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

    def count_for(path: Path) -> int:
        record = history.get(str(path), {})
        if not isinstance(record, dict):
            return 0
        try:
            return max(0, int(record.get("count", 0)))
        except (TypeError, ValueError, OverflowError):
            return 0

    def last_run_for(path: Path) -> float:
        record = history.get(str(path), {})
        if not isinstance(record, dict):
            return 0.0
        try:
            return max(0.0, float(record.get("last_run", 0)))
        except (TypeError, ValueError, OverflowError):
            return 0.0

    if mode == "mostly_executed":
        return sorted(
            scripts,
            key=lambda path: (
                -count_for(path),
                path.name.casefold(),
            ),
        )
    if mode == "recently_executed":
        return sorted(
            scripts,
            key=lambda path: (
                -last_run_for(path),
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
        raise RuntimeError(f"Could not open a terminal: {error}") from error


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
    active_shortcuts = [shortcut.strip() for shortcut in shortcuts if shortcut.strip()]
    if not shutil.which("gsettings"):
        raise RuntimeError("GNOME was detected, but gsettings is not installed.")
    if active_shortcuts and not shutil.which("gtk-launch"):
        raise RuntimeError("GNOME was detected, but gtk-launch is not installed.")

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
            shlex.join(["gtk-launch", APP_NAME]),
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


def _draw(
    stdscr: Any,
    title: str,
    lines: list[str],
    footer: str | list[str] = "",
    selected_index: int | None = None,
    app_header: bool = False,
    accent: int = curses.A_DIM,
    selection_attr: int = curses.A_REVERSE,
    selection_offset: int = 0,
    header_separator: bool = True,
) -> None:
    stdscr.erase()
    height, width = stdscr.getmaxyx()
    if height < 1 or width < 3:
        return

    horizontal = "├" + "─" * max(0, width - 3) + "┤"
    top_border = "╭" + "─" * max(0, width - 3) + "╮"
    bottom_border = "╰" + "─" * max(0, width - 3) + "╯"
    border_attr = accent if app_header else curses.A_DIM
    stdscr.addnstr(0, 0, top_border, width - 1, border_attr)
    if app_header and height > 2:
        stdscr.addnstr(
            1, 0, "│ RUN SCRIPT LINUX", width - 2, curses.A_BOLD | border_attr
        )
        stdscr.addnstr(1, width - 2, "│", 1, curses.A_BOLD | border_attr)
        stdscr.addnstr(2, 0, f"│ {title}", width - 1)
    elif height > 1:
        heading = f"│ {title} "
        heading += "─" * max(0, width - len(heading) - 2) + "│"
        stdscr.addnstr(1, 0, heading, width - 1, curses.A_BOLD)
    for row in range(2, height):
        stdscr.addch(row, 0, "│", border_attr)
        stdscr.addch(row, width - 2, "│", border_attr)

    content_offset = 4 if app_header else 2
    if app_header and header_separator and height > 3:
        stdscr.addnstr(3, 0, horizontal, width - 1, border_attr)
    footer_lines = footer.splitlines() if isinstance(footer, str) else footer
    reserved_rows = (
        5 + len(footer_lines) + (1 if footer_lines else 0)
        if app_header
        else 3 + len(footer_lines) + (1 if footer_lines else 0)
    )
    content_height = max(0, height - reserved_rows)
    for index, line in enumerate(lines[:content_height], start=content_offset):
        line_index = index - content_offset
        is_selected = line_index - selection_offset == selected_index
        if app_header and selected_index is not None:
            if line_index < selection_offset:
                stdscr.addnstr(index, 2, line, max(0, width - 4), curses.A_NORMAL)
            else:
                attr = (
                    selection_attr | curses.A_BOLD
                    if is_selected
                    else curses.A_NORMAL
                )
                marker = f"  {'' if is_selected else ' '} "
                stdscr.addnstr(index, 2, marker, 4, attr)
                stdscr.addnstr(index, 6, f"{line}  ", max(0, width - 8), attr)
        else:
            attr = curses.A_REVERSE | curses.A_BOLD if is_selected else curses.A_NORMAL
            if is_selected:
                stdscr.addnstr(
                    index,
                    2,
                    " " * max(0, width - 4),
                    max(0, width - 4),
                    attr,
                )
            stdscr.addnstr(index, 2, line, max(0, width - 4), attr)
    if height > 2:
        if footer_lines:
            footer_top = height - len(footer_lines) - 2
            stdscr.addnstr(footer_top, 0, horizontal, width - 1, border_attr)
            for index, line in enumerate(footer_lines):
                stdscr.addnstr(
                    footer_top + index + 1,
                    2,
                    line,
                    max(0, width - 4),
                    curses.A_DIM,
                )
        stdscr.addnstr(height - 1, 0, bottom_border, width - 1, border_attr)
    stdscr.refresh()


def _wait_for_terminal_size(stdscr: Any, minimum_height: int = 12) -> bool:
    while True:
        height, width = stdscr.getmaxyx()
        if height >= minimum_height and width >= 50:
            return True

        stdscr.erase()
        if height > 0 and width > 1:
            stdscr.addnstr(
                0,
                0,
                f"Run Script Linux needs a terminal at least 50x{minimum_height}.",
                width - 1,
            )
        if height > 2 and width > 1:
            stdscr.addnstr(2, 0, "Resize the terminal, or press q to quit.", width - 1)
        stdscr.refresh()
        if stdscr.getch() in (ord("q"), ord("Q")):
            return False


def _click_regions_for_text(
    lines: list[str], options: list[tuple[int, str, int]], line_offset: int = 2
) -> list[tuple[int, int, int, str, object]]:
    regions = []
    for line_index, label, key in options:
        if not 0 <= line_index < len(lines):
            continue
        x_start = lines[line_index].find(label)
        if x_start >= 0:
            regions.append(
                (
                    line_index + line_offset,
                    x_start + 2,
                    x_start + len(label) + 2,
                    "key",
                    key,
                )
            )
    return regions


def _handle_mouse_click(
    click_regions: list[tuple[int, int, int, str, object]]
) -> tuple[str, object] | None:
    try:
        _device_id, x, y, _z, button_state = curses.getmouse()
    except curses.error:
        return None

    click_mask = (
        getattr(curses, "BUTTON1_CLICKED", 0)
        | getattr(curses, "BUTTON1_DOUBLE_CLICKED", 0)
        | getattr(curses, "BUTTON1_RELEASED", 0)
    )
    if not click_mask or not button_state & click_mask:
        return None

    for region_y, x_start, x_end, kind, payload in reversed(click_regions):
        if region_y == y and x_start <= x < x_end:
            return kind, payload
    return None


def _is_exit_key(key: int) -> bool:
    f4_key = getattr(curses, "KEY_F4", curses.KEY_F0 + 4)
    return key in (f4_key, curses.KEY_F0 + 4)


def _prompt(stdscr: Any, label: str, default: str = "") -> str | None:
    height, width = stdscr.getmaxyx()
    row = height - 2
    column = 2
    available_width = max(0, width - 4)
    prompt = f"{label}{f' [{default}]' if default else ''}: "
    visible_prompt = prompt[:available_width]
    input_width = available_width - len(visible_prompt)
    value = ""

    def redraw() -> None:
        stdscr.addnstr(row, column, " " * available_width, available_width)
        stdscr.addnstr(row, column, visible_prompt + value, available_width)
        cursor_column = min(
            column + len(visible_prompt) + len(value),
            width - 3,
        )
        stdscr.move(row, cursor_column)

    curses.noecho()
    curses.curs_set(1)
    try:
        redraw()
        stdscr.refresh()
        while True:
            key = stdscr.get_wch()
            if isinstance(key, int):
                if key in (27, 3):
                    return None
                if key in (curses.KEY_ENTER, 10, 13):
                    break
                if key in (curses.KEY_BACKSPACE, 127, 8):
                    value = value[:-1]
                else:
                    continue
            elif key in ("\x1b", "\x03"):
                return None
            elif key in ("\n", "\r"):
                break
            elif key in ("\b", "\x7f"):
                value = value[:-1]
            elif key.isprintable() and len(value) < input_width:
                value += key
            else:
                continue
            redraw()
            stdscr.refresh()
    finally:
        curses.noecho()
        curses.curs_set(0)
    value = value.strip()
    if value.lower() == "cancel":
        return None
    return value or default


def _message(stdscr: Any, text: str) -> None:
    _draw(stdscr, APP_NAME, [text], "Press any key to continue")
    stdscr.getch()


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
    config["shortcuts"] = copy.deepcopy(DEFAULT_CONFIG["shortcuts"])
    save_config(config)
    apply_gnome_shortcuts(config["shortcuts"])
    _draw(
        stdscr,
        "Setup complete",
        [
            "On GNOME, press Super+Space to open Run Script Linux.",
            "On other desktops, add a keyboard shortcut for:",
            "~/.local/bin/run-script-linux",
            "",
            "Press any key to open the app now.",
        ],
    )
    stdscr.getch()


def _choose_sort_mode(
    stdscr: Any,
    sort_mode: str,
    accent: int,
    selection_attr: int,
) -> str | None:
    options = [
        ("Mostly executed", "mostly_executed"),
        ("Recently executed", "recently_executed"),
        ("None (discovery order)", "none"),
    ]
    selected = next(
        (index for index, (_, mode) in enumerate(options) if mode == sort_mode),
        0,
    )
    lines = [label for label, _ in options]

    while True:
        _draw(
            stdscr,
            "Change Sort List",
            lines,
            "[↑/↓] Navigate   [Enter] Select   [Esc] Back",
            selected_index=selected,
            app_header=True,
            accent=accent,
            selection_attr=selection_attr,
        )
        _height, width = stdscr.getmaxyx()
        click_regions = [
            (index + 4, 1, width - 2, "select", index)
            for index in range(len(options))
        ]
        key = stdscr.getch()
        if key == curses.KEY_MOUSE:
            click = _handle_mouse_click(click_regions)
            if click is None or click[0] != "select":
                continue
            selected = int(click[1])
        elif key == curses.KEY_UP:
            selected = max(0, selected - 1)
        elif key == curses.KEY_DOWN:
            selected = min(len(options) - 1, selected + 1)
        elif key in (curses.KEY_ENTER, 10, 13):
            return options[selected][1]
        elif key in (ord("q"), ord("Q"), 27):
            return None


def _show_settings(
    stdscr: Any,
    config: dict[str, Any],
    accent: int,
    selection_attr: int,
) -> None:
    while True:
        height, width = stdscr.getmaxyx()
        actions = [
            ("[1] Add folder", ord("1")),
            ("[2] Remove folder", ord("2")),
            ("[3] Change Max results", ord("3")),
            ("[4] Change Sort List", ord("4")),
            ("[Esc] Back", 27),
        ]
        footer_lines: list[str] = []
        footer_actions: list[list[tuple[str, int]]] = []
        max_line_width = max(1, width - 4)
        for label, key in actions:
            if (
                footer_lines
                and len(footer_lines[-1]) + 2 + len(label) <= max_line_width
            ):
                footer_lines[-1] += f"  {label}"
                footer_actions[-1].append((label, key))
            else:
                footer_lines.append(label)
                footer_actions.append([(label, key)])

        lines = [
            "Script folders:",
            *[
                f"  {index + 1}. {folder}"
                for index, folder in enumerate(config["script_directories"])
            ],
            f"Maximum results: {config['max_results']}",
            f"Sort: {config['sort_mode'].replace('_', ' ').title()}",
        ]
        _draw(
            stdscr,
            "Settings",
            lines,
            footer=footer_lines,
            app_header=True,
            accent=accent,
        )
        field_labels = [
            (0, "Script folders:"),
            (len(config["script_directories"]) + 1, "Maximum results:"),
            (len(config["script_directories"]) + 2, "Sort:"),
        ]
        visible_line_count = max(0, height - 6 - len(footer_lines))
        for line_index, label in field_labels:
            if line_index < visible_line_count:
                stdscr.addnstr(
                    line_index + 4,
                    2,
                    label,
                    len(label),
                    curses.A_BOLD | accent,
                )
        stdscr.refresh()
        click_regions = _click_regions_for_text(
            footer_lines,
            [
                (line_index, label, key)
                for line_index, line_actions in enumerate(footer_actions)
                for label, key in line_actions
            ],
            line_offset=height - len(footer_lines) - 1,
        )
        key = stdscr.getch()
        if key == curses.KEY_MOUSE:
            click = _handle_mouse_click(click_regions)
            if click is None or click[0] != "key":
                continue
            key = int(click[1])
        if key in (ord("q"), ord("Q"), 27):
            return
        try:
            if key == ord("1"):
                answer = _prompt(stdscr, "Folder to add")
                if answer is None:
                    continue
                if answer:
                    folder = Path(answer).expanduser()
                    if not folder.is_dir():
                        raise ValueError(f"Folder does not exist: {folder}")
                    resolved = str(folder.resolve())
                    if resolved not in config["script_directories"]:
                        config["script_directories"].append(resolved)
            elif key == ord("2"):
                answer = _prompt(stdscr, "Folder number to remove")
                if answer is None:
                    continue
                if answer and answer.isdigit():
                    index = int(answer) - 1
                    if 0 <= index < len(config["script_directories"]):
                        config["script_directories"].pop(index)
            elif key == ord("3"):
                answer = _prompt(stdscr, "Maximum results", str(config["max_results"]))
                if answer is None:
                    continue
                if answer:
                    config["max_results"] = max(1, min(200, int(answer)))
            elif key == ord("4"):
                sort_mode = _choose_sort_mode(
                    stdscr, config["sort_mode"], accent, selection_attr
                )
                if sort_mode is None:
                    continue
                config["sort_mode"] = sort_mode
            else:
                continue
            save_config(config)
        except (ValueError, RuntimeError) as error:
            _message(stdscr, str(error))


def _selected_action(
    stdscr: Any, path: Path, accent: int, selection_attr: int
) -> None:
    script_type = "Bash" if path.suffix.lower() == ".sh" else "Python"
    actions = [
        "Execute in a new terminal",
        "Add .sh script to startup",
        "Install as a .bashrc alias",
        "Open containing folder",
    ]
    selected = 0
    while True:
        if not _wait_for_terminal_size(stdscr, minimum_height=13):
            return
        _draw(
            stdscr,
            f"Actions: {path.name} ({script_type} script)",
            [f"Location: {path.resolve()}", "", *actions],
            "[↑/↓] Navigate   [Enter] Execute Action   [Esc] Back",
            selected_index=selected,
            app_header=True,
            accent=accent,
            selection_attr=selection_attr,
            selection_offset=2,
        )
        _height, width = stdscr.getmaxyx()
        click_regions = [
            (index + 6, 1, width - 2, "select", index)
            for index in range(len(actions))
        ]
        key = stdscr.getch()
        if key == curses.KEY_MOUSE:
            click = _handle_mouse_click(click_regions)
            if click is None or click[0] != "select":
                continue
            selected = int(click[1])
            continue
        if key == curses.KEY_UP:
            selected = max(0, selected - 1)
            continue
        if key == curses.KEY_DOWN:
            selected = min(len(actions) - 1, selected + 1)
            continue
        if key in (curses.KEY_ENTER, 10, 13):
            action_index = selected
        elif key in (ord("q"), ord("Q"), 27):
            return
        else:
            continue
        try:
            if action_index == 0:
                launch_in_new_terminal(path)
                _message(stdscr, "Opened a new terminal.")
            elif action_index == 1:
                entry = add_to_startup(path)
                _message(stdscr, f"Added startup entry: {entry}")
            elif action_index == 2:
                alias_name = _prompt(stdscr, "Alias name", path.stem)
                if alias_name is None:
                    continue
                bashrc = install_alias(path, alias_name)
                _message(stdscr, f"Added alias to {bashrc}. Run: source ~/.bashrc")
            elif action_index == 3:
                open_script_folder(path)
                _message(stdscr, "Opened the script folder.")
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
        print(f"\nScript exited with status {exit_code}.")
        try:
            input("Press Enter to close this window...")
        except EOFError:
            pass
    finally:
        curses.reset_prog_mode()
        curses.curs_set(0)


def _main_loop(stdscr: Any, config: dict[str, Any]) -> None:
    stdscr.keypad(True)
    curses.curs_set(0)
    curses.noecho()
    try:
        curses.start_color()
        curses.use_default_colors()
        curses.init_pair(1, curses.COLOR_GREEN, -1)
        curses.init_pair(2, curses.COLOR_BLACK, curses.COLOR_GREEN)
        color_enabled = True
    except curses.error:
        color_enabled = False
    curses.mousemask(curses.ALL_MOUSE_EVENTS)
    query = ""
    selected = 0
    while True:
        if not _wait_for_terminal_size(stdscr):
            return
        scripts = scan_scripts(config["script_directories"])
        matches = search_scripts(scripts, query, config)
        if matches:
            selected = min(selected, len(matches) - 1)
        else:
            selected = 0

        height, width = stdscr.getmaxyx()
        stdscr.erase()
        accent = curses.color_pair(1) if color_enabled else curses.A_DIM
        selection_attr = (
            curses.color_pair(2) if color_enabled else curses.A_REVERSE
        )
        horizontal = "├" + "─" * max(0, width - 3) + "┤"
        top_border = "╭" + "─" * max(0, width - 3) + "╮"
        bottom_border = "╰" + "─" * max(0, width - 3) + "╯"
        for row in range(2, height - 1):
            stdscr.addch(row, 0, "│", accent)
            stdscr.addch(row, width - 2, "│", accent)
        stdscr.addnstr(0, 0, top_border, width - 1, accent)
        stdscr.addnstr(1, 0, "│ RUN SCRIPT LINUX", width - 2, curses.A_BOLD | accent)
        stdscr.addch(1, width - 2, "│", curses.A_BOLD | accent)
        stdscr.addnstr(
            2,
            2,
            f"FOLDERS  {len(config['script_directories'])} configured"
            f"    LIBRARY  {len(scripts)} scripts"
            f"    SORT  {config['sort_mode'].replace('_', ' ').title()}",
            max(0, width - 4),
        )
        stdscr.addnstr(3, 0, horizontal, width - 1, accent)
        search_width = max(0, width - 3)
        search_label = "╭─ Type to filter"
        count_label = f"{len(matches)}/{config['max_results']}"
        top_suffix = f" {count_label} ╮"
        top_line = (
            search_label
            + " " * max(0, search_width - len(search_label) - len(top_suffix))
            + top_suffix
        )
        prompt = "╰─▸ "
        clear_hint = "[Esc] Clear"
        bottom_suffix = f" {clear_hint} ╯"
        query_width = max(0, search_width - len(prompt) - len(bottom_suffix))
        visible_query = query[:query_width]
        bottom_line = (
            prompt
            + visible_query
            + " "
            * max(
                0,
                search_width - len(prompt) - len(visible_query) - len(bottom_suffix),
            )
            + bottom_suffix
        )
        stdscr.addnstr(4, 1, top_line, search_width, curses.A_BOLD | accent)
        stdscr.addnstr(5, 1, bottom_line, search_width, curses.A_BOLD | accent)
        stdscr.addnstr(6, 0, horizontal, width - 1, accent)
        action_line = (
            "[↑/↓] Navigate   [Enter] Run   [F2] Action   [F3] Settings   [F4] Quit"
        )
        footer_lines = (
            [action_line]
            if len(action_line) <= width - 4
            else [
                "[↑/↓] Navigate   [Enter] Run",
                "[F2] Action   [F3] Settings   [F4] Quit",
            ]
        )
        list_top = 8 if len(footer_lines) == 1 else 7
        list_height = max(0, height - list_top - len(footer_lines) - 2)
        first_visible = max(0, selected - list_height + 1)
        type_width = min(12, max(1, width - 8))
        type_column = width - type_width - 2
        divider = type_column - 1
        name_width = max(1, divider - 2)
        if list_top == 8:
            stdscr.addnstr(7, 2, "SCRIPT FILE", min(name_width, 11), curses.A_BOLD | accent)
            stdscr.addnstr(7, type_column, "TYPE", min(type_width, 4), curses.A_BOLD | accent)
            stdscr.addch(7, divider, "|", accent)
        click_regions: list[tuple[int, int, int, str, object]] = []
        clear_start = 1 + search_width - len(bottom_suffix) + 2
        click_regions.append(
            (5, clear_start, clear_start + len(clear_hint), "key", 27)
        )
        for row_offset, path in enumerate(matches[first_visible : first_visible + list_height]):
            row = list_top + row_offset
            script_index = first_visible + row_offset
            is_selected = script_index == selected
            attr = curses.A_BOLD if is_selected else curses.A_NORMAL
            if is_selected:
                attr |= curses.color_pair(2) if color_enabled else curses.A_REVERSE
                stdscr.addnstr(row, 1, " " * max(0, width - 3), max(0, width - 3), attr)
            script_type = "Bash" if path.suffix.lower() == ".sh" else "Python"
            stdscr.addnstr(
                row, 2, f"{'' if is_selected else ' '} {path.name}", name_width, attr
            )
            stdscr.addnstr(row, type_column, script_type, type_width, attr)
            stdscr.addch(row, divider, "|", attr if is_selected else curses.A_DIM)
            click_regions.append((row, 1, width - 2, "select", script_index))
        if not matches and list_height:
            stdscr.addnstr(
                list_top, 2, "No scripts found.", max(0, width - 4), curses.A_DIM
            )
        if height > 3:
            footer_top = height - len(footer_lines) - 2
            stdscr.addnstr(footer_top, 0, horizontal, width - 1, accent)
            for index, line in enumerate(footer_lines):
                stdscr.addnstr(
                    footer_top + index + 1, 2, line, max(0, width - 4), curses.A_DIM
                )
            stdscr.addnstr(height - 1, 0, bottom_border, width - 1, accent)
            click_regions.extend(
                [
                    (row + footer_top - 1, x_start, x_end, kind, payload)
                    for row, x_start, x_end, kind, payload in _click_regions_for_text(
                        footer_lines,
                        [
                            (0, "[F2] Action", ord("A")),
                            (len(footer_lines) - 1, "[F3] Settings", ord("S")),
                            (
                                len(footer_lines) - 1,
                                "[F4] Quit",
                                getattr(curses, "KEY_F4", curses.KEY_F0 + 4),
                            ),
                        ],
                    )
                ]
            )
        stdscr.refresh()

        try:
            key = stdscr.getch()
        except KeyboardInterrupt:
            return
        if _is_exit_key(key):
            return
        if key == curses.KEY_UP:
            selected = max(0, selected - 1)
        elif key == curses.KEY_DOWN:
            selected = min(max(0, len(matches) - 1), selected + 1)
        elif key in (curses.KEY_ENTER, 10, 13):
            if matches:
                _run_selected_script(stdscr, config, matches[selected])
                return
        elif key in (ord("A"), curses.KEY_F0 + 2):
            if matches:
                _selected_action(stdscr, matches[selected], accent, selection_attr)
        elif key in (ord("S"), curses.KEY_F0 + 3):
            _show_settings(stdscr, config, accent, selection_attr)
            query = ""
            selected = 0
        elif key in (27,):
            query = ""
            selected = 0
        elif key in (curses.KEY_BACKSPACE, 127, 8):
            query = query[:-1]
            selected = 0
        elif key == curses.KEY_MOUSE:
            click = _handle_mouse_click(click_regions)
            if click is None:
                continue
            if click[0] == "select":
                selected = int(click[1])
                continue
            if click[0] == "key":
                clicked_key = int(click[1])
                if _is_exit_key(clicked_key):
                    return
                if clicked_key == ord("A"):
                    if matches:
                        _selected_action(
                            stdscr, matches[selected], accent, selection_attr
                        )
                    continue
                if clicked_key == ord("S"):
                    _show_settings(stdscr, config, accent, selection_attr)
                    query = ""
                    selected = 0
                    continue
                if clicked_key == 27:
                    query = ""
                    selected = 0
                    continue
            else:
                continue
        elif 32 <= key <= 0x10FFFF:
            query += chr(key)
            selected = 0


def run_app() -> int:
    config = load_config()
    try:
        curses.wrapper(_run_curses, config)
    except KeyboardInterrupt:
        return 0
    except (RuntimeError, OSError, curses.error) as error:
        print(f"{APP_NAME}: {error}", file=sys.stderr)
        return 1
    return 0


def _run_curses(stdscr: Any, config: dict[str, Any]) -> None:
    stdscr.keypad(True)
    curses.set_escdelay(50)
    if not _wait_for_terminal_size(stdscr):
        return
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
