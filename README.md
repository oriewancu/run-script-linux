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
- Use Up/Down to select a result and Enter to run it.
- Press `A` for actions: run in a new terminal, add a `.sh` script to startup,
  or add an alias to `~/.bashrc`.
- Press `S` to change folders, the result limit, sort order, or shortcuts.
- Press Escape to clear a search and `Q` to quit.

Scripts are executed with `bash` or the current Python interpreter. The default
result limit is 10; the default sort is most frequently executed.

## Keyboard shortcuts

On GNOME, configured shortcuts are registered as user custom keybindings.
Other desktop environments store the shortcut choices in app settings but may
require adding the installed launcher manually in their keyboard-shortcuts
settings. `Super+Space` may already be assigned by the desktop (for example, to
switch input sources); if so, choose another shortcut in the wizard or app
settings.

## Uninstall

Remove the desktop entry, command, and installed app directory:

```sh
rm -f ~/.local/share/applications/run-script-linux.desktop \
  ~/.local/bin/run-script-linux
rm -rf ~/.local/share/run-script-linux
```

Configuration, startup entries, and any aliases are left untouched.
