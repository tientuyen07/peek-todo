"""macOS integration for PeekTodo: window behaviour, notifications, tray, login item.

The Ubuntu build leans on X11 and freedesktop conventions: ``Qt.Tool`` keeps a
window off the dock, EWMH sticky state puts it on every workspace, ``notify-send``
raises the reminder and a ``.desktop`` file in ``~/.config/autostart`` starts the
app at login. None of that exists on macOS, so this module supplies the
equivalent through Cocoa:

- ``prepare_app``       : accessory activation policy -> no Dock tile, no Cmd-Tab entry.
- ``configure_window``  : the frameless "always on top" flag plus Cocoa overrides so the
                          window stops hiding when another app is focused and is visible
                          on every Space / over full-screen apps.
- ``notify``            : an AppleScript ``display notification`` banner (falls back to
                          the Qt tray balloon). ``NSUserNotification`` is no longer
                          presented by current macOS, and ``UNUserNotificationCenter``
                          throws without a real ``.app`` bundle.
- ``set_login_item``    : a LaunchAgent plist next to the freedesktop autostart file.

Everything except ``notify`` degrades to a no-op when PyObjC is missing, so the app
still starts.
"""
from __future__ import annotations

import plistlib
import shutil
import subprocess
import sys
from ctypes import c_void_p
from pathlib import Path
from typing import Optional

from PyQt5.QtWidgets import QSystemTrayIcon

# NSApplicationActivationPolicyAccessory: runs with a menu bar but no Dock tile or
# Cmd-Tab entry, which is what "a small always-on-top reminder" should be.
_ACCESSORY = 1
# NSWindowCollectionBehavior bits.
_CAN_JOIN_ALL_SPACES = 1 << 0
_STATIONARY = 1 << 4
_FULL_SCREEN_AUXILIARY = 1 << 8

_appkit = None
_objc = None


def _load_backend():
    """Import Cocoa lazily; returns False when PyObjC is unavailable."""
    global _appkit, _objc
    if _appkit is not None:
        return _appkit is not False
    try:
        import AppKit
        import objc
    except ImportError:
        _appkit = False
        return False
    _appkit, _objc = AppKit, objc
    return True


def available() -> bool:
    return _load_backend()


def _is_cocoa() -> bool:
    """True only for a real Cocoa session.

    ``winId()`` is an NSView pointer under the cocoa plugin, but under "offscreen"
    (tests, ``--install``) it is not, and handing it to AppKit crashes the process.
    """
    from PyQt5.QtGui import QGuiApplication
    return QGuiApplication.platformName() == "cocoa"


def _ns_window(widget):
    """The NSWindow behind a QWidget, or None while it has no native handle."""
    if not _is_cocoa() or not _load_backend():
        return None
    win_id = int(widget.winId())
    if not win_id:
        return None
    return _objc.objc_object(c_void_p=c_void_p(win_id)).window()


def prepare_app() -> None:
    """Run before the first window: hide the Dock tile and the Cmd-Tab entry."""
    if not _is_cocoa() or not _load_backend():
        return
    app = _appkit.NSApplication.sharedApplication()
    if app.activationPolicy() != _ACCESSORY:
        app.setActivationPolicy_(_ACCESSORY)


def configure_window(widget, all_workspaces: bool = True) -> bool:
    """Keep a frameless floating window on screen while other apps are focused.

    ``Qt.Tool`` (what the Ubuntu build uses to stay off the dock) maps to a Cocoa
    panel that sets ``hidesOnDeactivate``, so the list would vanish the moment the
    user clicks another app -- the opposite of a reminder. Turning that off and
    adding ``CanJoinAllSpaces`` reproduces the EWMH sticky behaviour the Ubuntu
    build gets from ``x11_set_sticky``. Returns True when the window was adjusted.
    """
    window = _ns_window(widget)
    if window is None:
        return False
    window.setHidesOnDeactivate_(False)
    behavior = window.collectionBehavior() | _FULL_SCREEN_AUXILIARY
    if all_workspaces:
        behavior |= _CAN_JOIN_ALL_SPACES | _STATIONARY
    else:  # leave the window on the Space it was opened on
        behavior &= ~(_CAN_JOIN_ALL_SPACES | _STATIONARY)
    window.setCollectionBehavior_(behavior)
    return True


# ------------------------------------------------------------- notifications
def _applescript_quote(text: str) -> str:
    return text.replace("\\", "\\\\").replace('"', '\\"')


def notify(title: str, body: str, tray: Optional[QSystemTrayIcon] = None) -> bool:
    """Raise a reminder as a Notification Centre banner.

    ``NSUserNotification`` is still in AppKit but macOS no longer presents it
    (``deliveredNotifications`` shows the object with ``presented`` false, and no
    banner appears), and ``UNUserNotificationCenter`` needs a real ``.app`` bundle:
    a bare interpreter has no ``mainBundle.bundleURL`` and the call throws. AppleScript's
    ``display notification`` is the one path that reliably draws the banner for a script
    launched from a terminal or a LaunchAgent, so it is the primary here.
    """
    script = (f'display notification "{_applescript_quote(body)}" '
              f'with title "{_applescript_quote(title)}"')
    try:
        done = subprocess.run(["osascript", "-e", script], capture_output=True, text=True,
                              timeout=10)
        if done.returncode == 0:
            return True
    except (OSError, subprocess.SubprocessError):
        pass
    if tray is not None:  # menu-bar balloon, works without Notification permission
        tray.showMessage(title, body, QSystemTrayIcon.Information, 15000)
        return True
    return False


# ---------------------------------------------------------------- login item
def login_item_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / "com.tientuyen07.peektodo.plist"


def _launch_agent(db_path: Path) -> dict:
    return {
        "Label": "com.tientuyen07.peektodo",
        "ProgramArguments": [sys.executable, str(Path(__file__).resolve().parent / "peektodo.py"),
                             "--db", str(db_path)],
        "RunAtLoad": True,
        "ProcessType": "Interactive",
        "LimitLoadToSessionType": "Aqua",
    }


def set_login_item(enabled: bool, db_path: Path) -> Optional[Path]:
    """Create or remove the LaunchAgent that starts PeekTodo at login.

    Returns the plist path touched, or None when everything was already as asked.
    """
    path = login_item_path()
    if not enabled:
        if not path.exists():
            return None
        path.unlink()
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(plistlib.dumps(_launch_agent(db_path)))
    return path


def login_item_enabled() -> bool:
    return login_item_path().exists()


def install_launcher(app_name: str, icon: Path) -> Optional[Path]:
    """Build a minimal .app bundle in ~/Applications so Spotlight/Dock can launch it.

    A LaunchAgent alone would autostart the app but leave it unreachable from the
    Dock and Spotlight, which the freedesktop .desktop file provides on Ubuntu.
    """
    bundle = Path.home() / "Applications" / f"{app_name}.app"
    macos = bundle / "Contents" / "MacOS"
    resources = bundle / "Contents" / "Resources"
    macos.mkdir(parents=True, exist_ok=True)
    resources.mkdir(parents=True, exist_ok=True)
    if icon.exists():
        (resources / "peektodo.png").write_bytes(icon.read_bytes())
    info = {
        "CFBundleName": app_name,
        "CFBundleDisplayName": app_name,
        "CFBundleIdentifier": "com.tientuyen07.peektodo",
        "CFBundleExecutable": "peektodo",
        "CFBundleIconFile": "peektodo.png",
        "CFBundlePackageType": "APPL",
        "CFBundleShortVersionString": "1.0",
        "LSMinimumSystemVersion": "11.0",
        "LSUIElement": True,  # menu-bar app: no Dock tile
        "NSHighResolutionCapable": True,
    }
    (bundle / "Contents" / "Info.plist").write_bytes(plistlib.dumps(info))
    launcher = macos / "peektodo"
    launcher.write_text(
        "#!/bin/sh\n"
        f'exec "{sys.executable}" "{Path(__file__).resolve().parent / "peektodo.py"}" "$@"\n',
        encoding="utf-8",
    )
    launcher.chmod(0o755)
    return bundle


def uninstall_launcher(app_name: str) -> Optional[Path]:
    bundle = Path.home() / "Applications" / f"{app_name}.app"
    if bundle.exists():
        shutil.rmtree(bundle)
        return bundle
    return None
