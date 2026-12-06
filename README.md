# PeekTodo — a floating reminder panel for your desktop

A small always-on-top to-do list that runs on **Ubuntu** and **macOS**:

- Floats above every other window, shows on every workspace/Space, and takes no room in the dock.
- The task list **blurs** as soon as the pointer leaves the card and sharpens when it comes back. You can instead reveal **only the task under the pointer** (⋮ menu → *Reveal only the task under the pointer*).
- **Rich text**: select text while adding or editing a task and a floating format bar appears (bold, italic, underline, strikethrough, four highlight colours, text colour, clear formatting).
- UI in Vietnamese or English (⋮ menu → *Language*).
- Drag the edges or corners (or the dotted grip in the bottom-right) to resize freely.
- Data lives in SQLite: `~/.local/share/peektodo/peektodo.db` on Linux, `~/Library/Application Support/peektodo/peektodo.db` on macOS (honours `XDG_DATA_HOME`).

## Running and installing

### Ubuntu

All you need is Python 3 and PyQt5 (`sudo apt install python3-pyqt5` — usually already installed on Ubuntu).

```bash
python3 peektodo.py                 # try it
python3 peektodo.py --install       # add an app-menu launcher + start at login
python3 peektodo.py --install --no-autostart
python3 peektodo.py --uninstall     # remove launcher/autostart, keep your data
```

### macOS

Requires Python 3.9+ with PyQt5 (an arm64 wheel is on PyPI) plus PyObjC to talk to Cocoa:

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install "PyQt5>=5.15,<6" pyobjc-framework-Cocoa
python peektodo.py                  # try it
python peektodo.py --install        # build ~/Applications/PeekTodo.app + start at login
python peektodo.py --uninstall      # remove the .app and the login item, keep your data
```

On macOS the app is a **menu-bar app**: no Dock icon, absent from Cmd-Tab, and its icon sits at the
right end of the menu bar — click it to show or hide the window.

Launching it again while it is already running only brings the existing window to the front; a second
copy is never started.

## Using it

| Action | How |
|---|---|
| Add a task | Type in the bottom field and press Enter (`Ctrl+N` / `⌘N` to focus, `Shift+Enter` for a new line) |
| Mark done | Click the circle on the left |
| Edit | Double-click the task. Enter or a click elsewhere saves, Esc cancels |
| Format text | While adding/editing: select text → the format bar appears above; or right-click → *Highlight* / *Text color* / *Clear formatting*. Shortcuts: `Ctrl/⌘+B` bold, `Ctrl/⌘+I` italic, `Ctrl/⌘+U` underline, `Ctrl/⌘+Shift+S` strikethrough, `Ctrl/⌘+H` yellow highlight |
| Delete | The × button that appears when you hover the task |
| Reorder | Press and hold a task, drag up or down, release to drop (`Esc` cancels; dragging near an edge auto-scrolls). Or right-click → *Move up/down* |
| Set a reminder | Right-click the task → *Remind me* |
| Move the window | Drag the title or any empty space |
| Font size | `Ctrl/⌘` + mouse wheel, or `Ctrl/⌘` `+`/`-`/`0` |
| Options | The ⋮ button, or right-click the title: blur strength, reveal-only-hovered, transparency, theme (Dark/Light/Yellow sticky note), font size, language, hide completed, always on top, show on all workspaces, start at login, quit |

When a reminder comes due the app shows a system notification (GNOME Notifications on Ubuntu,
Notification Centre on macOS), puts a dot on the title, and turns the task's reminder time red.

## Notes

- **Ubuntu/Wayland**: the app runs through XWayland, because GNOME only honours "always on top" for X11 windows.
- **macOS**: `Qt.Tool` — the trick that keeps the window off the dock on Ubuntu — is a panel that hides itself as soon as you click another app, so the macOS build uses a frameless window plus `NSApplicationActivationPolicyAccessory` and enables `CanJoinAllSpaces` on its own. That code lives in `peektodo_mac.py`; without PyObjC the app still runs, it just loses the floating-window and login-item behaviour.
- **Hovering while another app has focus**: on macOS a window that is not focused receives **no** enter event, so bluntly reading the list on hover relies on a pointer poll (`pointer_poll_supported()`), which runs on X11 and macOS and stays off on Wayland/offscreen.
- The system-tray / menu-bar icon shows and hides the window.
- **The 7px resize border**: on macOS a fully transparent region of a layered window is **click-through** — pressing the border activates the app behind the card and a border drag never resizes. `paintEvent` therefore paints the border ring at alpha 1/255: invisible, but it accepts the mouse. Only the ring is painted, so the rounded corners and drop shadow stay intact; nothing extra is painted on Linux.
- **Notifications on macOS**: `NSUserNotification` still exists in AppKit, but current macOS no longer presents it (the object lands in `deliveredNotifications` with `presented = false` and no banner appears). `UNUserNotificationCenter` needs a real `.app` bundle — plain Python raises `bundleProxyForCurrentProcess is nil`. So `notify()` shells out to `osascript` (`display notification`) and escapes `"` and `\` in the task text itself; if `osascript` fails it falls back to the tray balloon.
- Tests: `python3 -m unittest discover -s tests` (Linux/macOS, uses the Qt offscreen platform).

---

Vietnamese: [README.vi.md](README.vi.md)
