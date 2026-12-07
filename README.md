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
command, then opens the first-run wizard. After you add script folders, the
wizard shows how to open the app with the default shortcut. The desktop entry
launches the TUI in the desktop's default terminal.

The wizard accepts multiple comma-separated script folders. It recursively
scans for `.sh` and `.py` files and ignores hidden subfolders. Settings and
execution history are stored in `~/.config/run-script-linux/config.json`.

## Use

- Type to search filenames; valid regular expressions are supported.
- The list shows each script's filename and type. Use Up/Down or click a row
  to select it; press Enter to run the selected script and close the TUI when
  it finishes.
- Press `A` or `F2`, or click `[A] ACTIONS`, to open the selected script's
  actions. Click an action in its menu to choose it. The
  Information action shows its location and opens its folder in the default
  file manager.
- Press `S` or `F3` to change folders or the result limit and sort order, or to
  view shortcut setup guidance.
- Press Escape to clear a search and `Q` to quit.

Scripts are executed with `bash` or the current Python interpreter. The default
result limit is 10; the default sort is most frequently executed.

## Keyboard shortcuts

On GNOME, `Super+Space` (Windows/Super key + Space) is registered as a user
custom keybinding and launches the installed desktop entry with
`gtk-launch run-script-linux`. If needed, you
can change it in Settings > Keyboard > View and Customize Shortcuts > Custom
Shortcuts (the entry is named "Run Script Linux 1"). On other desktop
environments, open Keyboard Shortcuts settings and add a custom shortcut using
the installed launcher command, `~/.local/bin/run-script-linux`. Some key
combinations may already be reserved by the desktop.

## Uninstall

Remove the desktop entry, command, and installed app directory:

```sh
./uninstall.sh
```

The app's GNOME keyboard shortcuts are removed as part of uninstall. Other
configuration, startup entries, and aliases are left untouched. To remove
those app-managed files too:

```sh
./uninstall.sh --purge
```
