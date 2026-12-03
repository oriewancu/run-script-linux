#!/usr/bin/env bash
set -euo pipefail

APP_NAME="run-script-linux"
DATA_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/$APP_NAME"
BIN_FILE="${HOME}/.local/bin/$APP_NAME"
DESKTOP_FILE="${XDG_DATA_HOME:-$HOME/.local/share}/applications/$APP_NAME.desktop"
CONFIG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/$APP_NAME"
AUTOSTART_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/autostart"

usage() {
    cat <<'EOF'
Usage: ./uninstall.sh [--purge]

Remove the installed Run Script Linux command and desktop entry.

Options:
  --purge  Also remove app configuration, startup entries created by the app,
           and its .bashrc alias block.
  -h, --help  Show this help.
EOF
}

purge=false
case "${1:-}" in
    "")
        ;;
    --purge)
        purge=true
        ;;
    -h|--help)
        usage
        exit 0
        ;;
    *)
        printf 'Unknown option: %s\n' "$1" >&2
        usage >&2
        exit 2
        ;;
esac

remove_managed_alias_block() {
    local bashrc="${HOME}/.bashrc"
    [[ -f "$bashrc" ]] || return 0
    [[ -n "$(command -v python3 || true)" ]] || return 0

    python3 - "$bashrc" <<'PY'
from pathlib import Path
import re
import sys

path = Path(sys.argv[1])
begin = "# >>> run-script-linux aliases >>>"
end = "# <<< run-script-linux aliases <<<"
pattern = re.compile(
    rf"(?ms)^{re.escape(begin)}\n.*?^{re.escape(end)}\n?"
)
contents = path.read_text(encoding="utf-8")
updated = pattern.sub("", contents).rstrip()
if updated:
    path.write_text(updated + "\n", encoding="utf-8")
else:
    path.write_text("", encoding="utf-8")
PY
}

remove_gnome_shortcuts() {
    command -v gsettings >/dev/null 2>&1 || return 0

    local media_schema="org.gnome.settings-daemon.plugins.media-keys"
    local custom_schema="$media_schema.custom-keybinding"
    local raw owned_path
    local -a paths=()
    local -a owned_paths=()

    if ! raw="$(gsettings get "$media_schema" custom-keybindings 2>/dev/null)"; then
        printf 'Could not read GNOME custom shortcuts; they were not removed.\n' >&2
        return 1
    fi
    raw="${raw#@as }"
    raw="${raw//\'/\"}"

    while IFS= read -r owned_path; do
        [[ -n "$owned_path" ]] && owned_paths+=("$owned_path")
    done < <(python3 - "$raw" <<'PY'
import json
import sys

try:
    paths = json.loads(sys.argv[1])
except (json.JSONDecodeError, TypeError):
    raise SystemExit(0)

for path in paths:
    if isinstance(path, str) and "/run-script-linux/" in path:
        print(path)
PY
)

    (( ${#owned_paths[@]} == 0 )) && return 0

    for owned_path in "${owned_paths[@]}"; do
        gsettings reset "$custom_schema:$owned_path" name 2>/dev/null || true
        gsettings reset "$custom_schema:$owned_path" command 2>/dev/null || true
        gsettings reset "$custom_schema:$owned_path" binding 2>/dev/null || true
    done

    while IFS= read -r owned_path; do
        [[ -n "$owned_path" ]] && paths+=("$owned_path")
    done < <(python3 - "$raw" <<'PY'
import json
import sys

try:
    paths = json.loads(sys.argv[1])
except (json.JSONDecodeError, TypeError):
    raise SystemExit(0)

for path in paths:
    if isinstance(path, str) and "/run-script-linux/" not in path:
        print(path)
PY
)

    gsettings set "$media_schema" custom-keybindings "$(python3 - "${paths[@]}" <<'PY'
import json
import sys

print(json.dumps(sys.argv[1:], ensure_ascii=False))
PY
)" 2>/dev/null || true
}

printf 'Removing %s...\n' "$APP_NAME"
rm -f -- "$BIN_FILE" "$DESKTOP_FILE"
rm -rf -- "$DATA_DIR"

if "$purge"; then
    rm -rf -- "$CONFIG_DIR"
    if [[ -d "$AUTOSTART_DIR" ]]; then
        find "$AUTOSTART_DIR" -maxdepth 1 -type f \
            -name 'run-script-linux-*.desktop' -delete
    fi
    remove_managed_alias_block
fi
remove_gnome_shortcuts

printf 'Run Script Linux was uninstalled.\n'
if ! "$purge"; then
    printf 'Use --purge to also remove configuration and app-managed shortcuts, aliases, and startup entries.\n'
fi
