#!/usr/bin/env bash
set -euo pipefail

APP_NAME="run-script-linux"
SOURCE_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
INSTALL_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/$APP_NAME"
CONFIG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/$APP_NAME"
BIN_DIR="${HOME}/.local/bin"
APPLICATIONS_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"

has_terminal() {
    local terminal
    for terminal in \
        gnome-terminal konsole xfce4-terminal x-terminal-emulator xterm; do
        if command -v "$terminal" >/dev/null 2>&1; then
            return 0
        fi
    done
    return 1
}

install_packages() {
    local packages=("$@")
    local manager=""
    local manager_args=()

    if command -v apt-get >/dev/null 2>&1; then
        manager="apt-get"
        manager_args=(install -y)
    elif command -v dnf >/dev/null 2>&1; then
        manager="dnf"
        manager_args=(install -y)
    elif command -v pacman >/dev/null 2>&1; then
        manager="pacman"
        manager_args=(-S --needed --noconfirm)
    elif command -v zypper >/dev/null 2>&1; then
        manager="zypper"
        manager_args=(install -y)
    else
        printf 'No supported package manager found. Install these packages manually: %s\n' "${packages[*]}" >&2
        exit 1
    fi

    printf 'Missing requirements: %s\n' "${packages[*]}"
    if [[ "${EUID}" -eq 0 ]]; then
        "$manager" "${manager_args[@]}" "${packages[@]}"
    elif [[ -n "${SUDO_ASKPASS:-}" ]]; then
        sudo -A "$manager" "${manager_args[@]}" "${packages[@]}"
    else
        sudo "$manager" "${manager_args[@]}" "${packages[@]}"
    fi
}

required_packages=()
if command -v apt-get >/dev/null 2>&1; then
    package_manager="apt-get"
elif command -v dnf >/dev/null 2>&1; then
    package_manager="dnf"
elif command -v pacman >/dev/null 2>&1; then
    package_manager="pacman"
elif command -v zypper >/dev/null 2>&1; then
    package_manager="zypper"
else
    package_manager=""
fi
if ! command -v python3 >/dev/null 2>&1; then
    case "$package_manager" in
        pacman) required_packages+=(python) ;;
        apt-get|dnf|zypper) required_packages+=(python3) ;;
        *) required_packages+=(python3) ;;
    esac
elif ! python3 -c 'import curses' >/dev/null 2>&1; then
    case "$package_manager" in
        apt-get|zypper) required_packages+=(python3-curses) ;;
        pacman|dnf) ;;
        *) required_packages+=(python3-curses) ;;
    esac
fi
if ! has_terminal; then
    required_packages+=(xterm)
fi

if ((${#required_packages[@]})); then
    install_packages "${required_packages[@]}"
fi

if ! command -v python3 >/dev/null 2>&1 || ! python3 -c 'import curses' >/dev/null 2>&1; then
    printf 'Python 3 with curses is required to run %s.\n' "$APP_NAME" >&2
    exit 1
fi
if ! has_terminal; then
    printf 'A supported terminal emulator is required to launch the desktop app.\n' >&2
    exit 1
fi

mkdir -p \
    "$INSTALL_DIR" \
    "$INSTALL_DIR/scripts" \
    "$CONFIG_DIR" \
    "$BIN_DIR" \
    "$APPLICATIONS_DIR"
install -m 755 "$SOURCE_DIR/run_script_linux.py" "$INSTALL_DIR/run_script_linux.py"

if [[ -d "$SOURCE_DIR/scripts" ]]; then
    cp -a -n "$SOURCE_DIR/scripts/." "$INSTALL_DIR/scripts/"
fi

python3 - "$CONFIG_DIR/config.json" "$INSTALL_DIR/scripts" <<'PY'
import json
import os
from pathlib import Path
import sys
import tempfile

config_path = Path(sys.argv[1])
scripts_directory = str(Path(sys.argv[2]).resolve())

try:
    config = json.loads(config_path.read_text(encoding="utf-8")) if config_path.exists() else {}
except (OSError, UnicodeError, json.JSONDecodeError) as error:
    raise SystemExit(f"Could not read {config_path}: {error}")

if not isinstance(config, dict):
    raise SystemExit(f"Invalid configuration format in {config_path}")

directories = config.setdefault("script_directories", [])
if not isinstance(directories, list):
    raise SystemExit(f"Invalid script_directories in {config_path}")

configured_directories = {
    str(Path(directory).expanduser().resolve())
    for directory in directories
    if isinstance(directory, str)
}
if scripts_directory not in configured_directories:
    directories.append(scripts_directory)

temporary_path = None
try:
    with tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", dir=config_path.parent, delete=False
    ) as config_file:
        json.dump(config, config_file, indent=2)
        config_file.write("\n")
        temporary_path = Path(config_file.name)
    os.replace(temporary_path, config_path)
except OSError as error:
    raise SystemExit(f"Could not save {config_path}: {error}")
finally:
    if temporary_path is not None and temporary_path.exists():
        temporary_path.unlink()
PY

cat > "$BIN_DIR/$APP_NAME" <<EOF
#!/usr/bin/env sh
exec python3 "$INSTALL_DIR/run_script_linux.py" "\$@"
EOF
chmod 755 "$BIN_DIR/$APP_NAME"

desktop_quote() {
    local value="$1"
    value="${value//\\/\\\\}"
    value="${value//\"/\\\"}"
    value="${value//\`/\\\`}"
    value="${value//\$/\\\$}"
    printf '"%s"' "$value"
}

cat > "$APPLICATIONS_DIR/$APP_NAME.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Run Script Linux
Comment=Find and run your shell and Python scripts
Exec=$(desktop_quote "$BIN_DIR/$APP_NAME")
Terminal=true
Categories=Utility;Development;
EOF
chmod 644 "$APPLICATIONS_DIR/$APP_NAME.desktop"

printf 'Installed %s in %s\n' "$APP_NAME" "$INSTALL_DIR"

"$BIN_DIR/$APP_NAME"
