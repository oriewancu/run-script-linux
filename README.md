# Run Script Linux

Run and manage shell (`.sh`) and Python (`.py`) scripts from a terminal-based
launcher. The application uses Python's standard library and does not require
third-party Python packages.

## Install

From a terminal, run:

```sh
./install.sh
```

The installer checks for Python 3, its `curses` module, and a terminal
emulator, then offers to install missing OS packages using the detected package
manager. It installs a desktop-menu entry and a `~/.local/bin/run-script-linux`
command, then opens the first-run wizard. The desktop entry launches the TUI
in the desktop's default terminal.

The wizard accepts multiple comma-separated script folders. It recursively
scans for `.sh` and `.py` files and ignores hidden subfolders. Settings and
execution history are stored in `~/.config/run-script-linux/config.json`.

## Use

- Type to search filenames; valid regular expressions are supported.
- The list shows each script's filename and type. Use Up/Down or the mouse
  wheel to scroll; Enter or a double-click runs the selected script.
- Press `A` or `F2`, or right-click a script, to open its actions. The
  Information action shows its location and opens its folder in the default
  file manager.
- Press `S` or `F3` to change folders, the result limit, sort order, or
  shortcuts. Choose a shortcut slot and press the desired key combination to
  assign it.
- Press Escape to clear a search and `Q` to quit.

Scripts are executed with `bash` or the current Python interpreter. The default
result limit is 10; the default sort is most frequently executed.

## Keyboard shortcuts

On GNOME, configured shortcuts are registered as user custom keybindings.
Other desktop environments store the shortcut choices in app settings but may
require adding the installed launcher manually in their keyboard-shortcuts
settings. Assignment can capture Ctrl/Alt and single-key combinations. The
desktop intercepts Super keys, so they cannot be captured in the terminal; use
the initial setup's text field or enter a Super shortcut manually in GNOME
Keyboard settings. `Super+Space` may already be assigned by the desktop (for
example, to switch input sources); if so, choose another shortcut.

## Uninstall

Remove the desktop entry, command, and installed app directory:

```sh
rm -f ~/.local/share/applications/run-script-linux.desktop \
  ~/.local/bin/run-script-linux
rm -rf ~/.local/share/run-script-linux
```

Configuration, startup entries, and any aliases are left untouched.
