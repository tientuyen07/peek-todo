#!/usr/bin/env python3
"""PeekTodo - a small always-on-top to-do list for Ubuntu.

The task list stays blurred until the mouse pointer is over the window, so it
keeps reminding you without exposing details to anyone looking at your screen.
Tasks and settings are stored in SQLite (~/.local/share/peektodo/peektodo.db).
"""
from __future__ import annotations

import argparse
import ctypes
import hashlib
import html
import os
import re
import signal
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import List, Optional, Tuple

# GNOME on Wayland ignores "always on top" for native Wayland windows; XWayland honours it.
if os.environ.get("DISPLAY") and not os.environ.get("QT_QPA_PLATFORM"):
    os.environ["QT_QPA_PLATFORM"] = "xcb"

IS_MAC = sys.platform == "darwin"

from PyQt5.QtCore import (QDate, QDateTime, QEasingCurve, QEvent, QLocale, QObject, QPoint, QPointF,
                          QProcess, QRect, QRectF, QSize, Qt, QTime, QTimer, QVariantAnimation, pyqtSignal)
from PyQt5.QtGui import (QColor, QCursor, QFont, QFontMetrics, QGuiApplication, QIcon, QKeySequence,
                         QLinearGradient, QMouseEvent, QPainter, QPainterPath, QPen, QPixmap, QTextCharFormat,
                         QTextCursor, QTextFormat)
from PyQt5.QtNetwork import QLocalServer, QLocalSocket
from PyQt5.QtWidgets import (QAbstractButton, QActionGroup, QApplication, QDateTimeEdit, QDialog,
                             QDialogButtonBox, QFrame, QGraphicsBlurEffect, QGraphicsDropShadowEffect,
                             QHBoxLayout, QLabel, QMenu,
                             QMessageBox, QScrollArea, QShortcut, QSizePolicy, QSystemTrayIcon, QTextEdit,
                             QToolButton, QVBoxLayout, QWidget)

sys.path.insert(0, str(Path(__file__).resolve().parent))
from peektodo_db import (STYLE_FLAGS, Marks, Storage, Task, clean_text, data_dir,  # noqa: E402
                         default_db_path, format_style, parse_style)

if sys.platform == "darwin":
    import peektodo_mac as mac
else:  # the module only exists to translate Linux conventions into Cocoa ones
    mac = None

APP_ID = "peektodo"
APP_NAME = "PeekTodo"


def pointer_poll_supported() -> bool:
    """Whether reading the real pointer position every POINTER_POLL_MS is reliable here.

    Wayland forbids it and the offscreen test platform has no pointer; X11 and macOS both
    allow it, and on macOS the poll is what makes hover work while another app has focus —
    a non-active window never receives an enter event.
    """
    platform = QGuiApplication.platformName()
    if platform == "cocoa":
        return True
    return platform == "xcb" and os.environ.get("XDG_SESSION_TYPE") != "wayland"


MARGIN = 7              # invisible border around the card, used to grab-resize the frameless window
CORNER = 18             # length of the diagonal-resize zones along that border
REVEAL_MS = 90          # fade-in when the pointer enters
BLUR_MS = 110           # blur when the pointer leaves; starts immediately
POINTER_POLL_MS = 150   # safety net for missed enter/leave events (X11 and macOS)
REMINDER_CHECK_MS = 15_000
DEFAULT_FONT_PT = 11
STYLE_PROP = QTextFormat.UserProperty + 1  # canonical style string of a formatted text run

# ------------------------------------------------------------------ language
LANGUAGES = [("vi", "Tiếng Việt"), ("en", "English")]
_lang = "vi"

STRINGS = {
    "title": ("Nhắc việc", "To-do"),
    "left": ("· còn {n}", "· {n} left"),
    "all_done": ("· xong hết", "· all done"),
    "alert_tip": ("Có việc đã đến giờ nhắc", "A reminder is due"),
    "empty": ("Chưa có việc nào.\nGõ vào ô bên dưới rồi nhấn Enter.", "No tasks yet.\nType below and press Enter."),
    "placeholder": ("Thêm việc mới… (Enter)", "Add a task… (Enter)"),
    "input_tip": ("Enter: lưu · Shift+Enter: xuống dòng · Bôi đen chữ để hiện thanh định dạng",
                  "Enter: save · Shift+Enter: new line · Select text to show the format bar"),
    "options": ("Tuỳ chọn", "Options"),
    "resize_tip": ("Kéo để đổi kích thước", "Drag to resize"),
    "delete": ("Xoá", "Delete"),
    "remind_tip": ("Nhắc lúc {when}", "Reminder at {when}"),
    "tomorrow": ("mai {t}", "tomorrow {t}"),
    "yesterday": ("hôm qua {t}", "yesterday {t}"),
    "new_task": ("Thêm việc mới", "New task"),
    "hide_done": ("Ẩn việc đã xong", "Hide completed tasks"),
    "clear_done_n": ("Xoá {n} việc đã xong", "Delete {n} completed"),
    "clear_done": ("Xoá việc đã xong", "Delete completed"),
    "clear_done_q": ("Xoá {n} việc đã xong?", "Delete {n} completed task(s)?"),
    "cancel": ("Huỷ", "Cancel"),
    "blur_menu": ("Làm mờ chữ khi rời chuột", "Blur when the pointer leaves"),
    "reveal_row_only": ("Chỉ hiện rõ việc đang trỏ chuột", "Reveal only the task under the pointer"),
    "blur_off": ("Tắt", "Off"),
    "blur_light": ("Nhẹ", "Light"),
    "blur_medium": ("Vừa", "Medium"),
    "blur_strong": ("Mạnh", "Strong"),
    "opacity_menu": ("Độ trong suốt khi rời chuột", "Transparency when the pointer leaves"),
    "opaque": ("0% (không trong suốt)", "0% (opaque)"),
    "theme_menu": ("Giao diện", "Theme"),
    "theme_dark": ("Tối", "Dark"),
    "theme_light": ("Sáng", "Light"),
    "theme_sticky": ("Giấy nhớ vàng", "Yellow sticky note"),
    "font_menu": ("Cỡ chữ ({zoom_mod} + lăn chuột)", "Font size ({zoom_mod} + wheel)"),
    "font_small": ("Nhỏ", "Small"),
    "font_medium": ("Vừa", "Medium"),
    "font_large": ("Lớn", "Large"),
    "font_xlarge": ("Rất lớn", "Extra large"),
    "language_menu": ("Ngôn ngữ / Language", "Language / Ngôn ngữ"),
    "on_top": ("Luôn nổi trên cùng", "Always on top"),
    "all_workspaces": ("Hiện trên mọi workspace", "Show on all workspaces"),
    "autostart": ("Khởi động cùng Ubuntu", "Start at login"),
    "autostart_mac": ("Khởi động cùng macOS", "Start at login"),
    "to_tray": ("Ẩn xuống khay hệ thống", "Hide to system tray"),
    "quit": ("Thoát", "Quit"),
    "show_hide": ("Hiện / Ẩn", "Show / Hide"),
    "edit": ("Sửa", "Edit"),
    "mark_done": ("Đánh dấu đã xong", "Mark as done"),
    "mark_undone": ("Đánh dấu chưa xong", "Mark as not done"),
    "remind_menu": ("Nhắc lúc", "Remind me"),
    "move_up": ("Chuyển lên", "Move up"),
    "move_down": ("Chuyển xuống", "Move down"),
    "in_15": ("Sau 15 phút", "In 15 minutes"),
    "in_30": ("Sau 30 phút", "In 30 minutes"),
    "in_60": ("Sau 1 giờ", "In 1 hour"),
    "tomorrow_9": ("9:00 sáng mai", "Tomorrow at 9:00"),
    "pick_time": ("Chọn ngày giờ…", "Pick date and time…"),
    "no_reminder": ("Bỏ nhắc", "Remove reminder"),
    "set_reminder": ("Đặt giờ nhắc", "Set reminder"),
    "set": ("Đặt nhắc", "Set"),
    "notify_title": ("Nhắc việc", "Reminder"),
    "highlight_menu": ("Tô sáng", "Highlight"),
    "hl_y": ("Vàng", "Yellow"),
    "hl_r": ("Đỏ", "Red"),
    "hl_g": ("Xanh lá", "Green"),
    "hl_b": ("Xanh dương", "Blue"),
    "hl_clear": ("Bỏ tô sáng", "Remove highlight"),
    "text_color": ("Màu chữ", "Text color"),
    "color_default": ("Mặc định", "Default"),
    "fc_r": ("Đỏ", "Red"),
    "fc_o": ("Cam", "Orange"),
    "fc_g": ("Xanh lá", "Green"),
    "fc_b": ("Xanh dương", "Blue"),
    "fc_p": ("Tím", "Purple"),
    "fmt_bold": ("Đậm ({bold})", "Bold ({bold})"),
    "fmt_italic": ("Nghiêng ({italic})", "Italic ({italic})"),
    "fmt_underline": ("Gạch chân ({underline})", "Underline ({underline})"),
    "fmt_strike": ("Gạch ngang ({strike})", "Strikethrough ({strike})"),
    "clear_format": ("Xoá định dạng", "Clear formatting"),
    "undo": ("Hoàn tác", "Undo"),
    "redo": ("Làm lại", "Redo"),
    "cut": ("Cắt", "Cut"),
    "copy": ("Sao chép", "Copy"),
    "paste": ("Dán", "Paste"),
    "select_all": ("Chọn tất cả", "Select all"),
    "example_1": ("Di chuột vào đây để đọc rõ danh sách việc", "Hover here to read your tasks"),
    "example_2": ("Nhấp đúp để sửa, kéo để đổi thứ tự, chuột phải để đặt giờ nhắc hoặc xoá",
                  "Double-click to edit, drag to reorder, right-click to set a reminder or delete"),
    "example_3": ("Khi sửa: bôi đen chữ để hiện thanh định dạng (đậm, nghiêng, màu chữ, tô sáng)",
                  "While editing: select text to show the format bar (bold, italic, colors)"),
    "example_4": ("Kéo tiêu đề để di chuyển, kéo mép cửa sổ để đổi kích thước",
                  "Drag the title to move, drag the edges to resize"),
    "cli_desc": ("Danh sách việc luôn nổi trên cùng, làm mờ khi không trỏ chuột.",
                 "Always-on-top to-do list that blurs while the pointer is away."),
    "cli_db": ("file SQLite (mặc định: {path})", "SQLite file (default: {path})"),
    "cli_install": ("tạo shortcut trong menu ứng dụng và bật tự khởi động khi đăng nhập",
                    "add an app-menu launcher and start at login"),
    "cli_no_autostart": ("dùng với --install: không tự khởi động", "with --install: do not start at login"),
    "cli_uninstall": ("xoá shortcut và autostart (giữ dữ liệu)", "remove the launcher and autostart (keeps data)"),
    "installed_launcher": ("Đã tạo shortcut trong menu ứng dụng: {path}", "Added the app-menu launcher: {path}"),
    "installed_autostart": ("Đã bật tự khởi động khi đăng nhập: {path}", "Enabled start at login: {path}"),
    "removed": ("Đã xoá {path}", "Removed {path}"),
    "data_kept": ("Dữ liệu vẫn được giữ tại {path}", "Your data is kept at {path}"),
}


def shortcut_labels() -> dict:
    """Placeholders a translated string can carry for platform-native key names."""
    # A bare modifier has no QKeySequence spelling, so read the native name from a
    # real sequence: "Ctrl+B" -> "Ctrl+B" on Ubuntu, "⌘B" on macOS ("⇧⌘S" with Shift).
    zoom_mod = key_label("Ctrl+B").rstrip("B")
    return {"zoom_mod": zoom_mod, "bold": key_label("Ctrl+B"), "italic": key_label("Ctrl+I"),
            "underline": key_label("Ctrl+U"), "strike": key_label("Ctrl+Shift+S")}


def tr(key: str, **values) -> str:
    vi, en = STRINGS[key]
    text = en if _lang == "en" else vi
    if "{" not in text:
        return text
    return text.format(**{**shortcut_labels(), **values})


def set_ui_language(code: str) -> None:
    global _lang
    _lang = code if code in dict(LANGUAGES) else "vi"


def key_label(sequence: str) -> str:
    """Shortcut text the way this platform writes it: Ctrl+B on Ubuntu, cmd-B on macOS."""
    return QKeySequence(sequence).toString(QKeySequence.NativeText)


# Choice lists: (label key or literal label, value)
BLUR_LEVELS = [("blur_off", 0), ("blur_light", 4), ("blur_medium", 7), ("blur_strong", 11)]
OPACITY_LEVELS = [("opaque", 1.0), ("15%", 0.85), ("30%", 0.7), ("45%", 0.55), ("60%", 0.4)]
FONT_SIZES = [("font_small", 9), ("font_medium", 11), ("font_large", 13), ("font_xlarge", 16)]

# Highlight colours (background, text) chosen to stay readable on every theme.
HIGHLIGHTS = {
    "y": ("#FFD43B", "#2B2300"),
    "r": ("#FF8787", "#3B0A0A"),
    "g": ("#8CE99A", "#0B2E13"),
    "b": ("#8EC5FF", "#06213F"),
}

# Text colours: (on the dark theme, on light backgrounds).
TEXT_COLORS = {
    "r": ("#FF6B6B", "#D92D20"),
    "o": ("#FFA94D", "#C2410C"),
    "g": ("#51CF66", "#2B8A3E"),
    "b": ("#4DABF7", "#1C64D9"),
    "p": ("#CC5DE8", "#8B2FC9"),
}

THEMES = {
    "dark": {"label": "theme_dark", "bg": (30, 32, 37, 235), "border": (255, 255, 255, 34),
             "text": "#ECEFF4", "dim": "#98A2B3", "accent": "#5AA9FF", "danger": "#FF6B6B",
             "field": (255, 255, 255, 20), "field_strong": (255, 255, 255, 70), "hover": (255, 255, 255, 16),
             "menu": "#2A2D33"},
    "light": {"label": "theme_light", "bg": (250, 250, 252, 242), "border": (0, 0, 0, 40),
              "text": "#1F2328", "dim": "#667085", "accent": "#1A73E8", "danger": "#D93025",
              "field": (0, 0, 0, 14), "field_strong": (0, 0, 0, 70), "hover": (0, 0, 0, 12), "menu": "#FFFFFF"},
    "sticky": {"label": "theme_sticky", "bg": (255, 240, 150, 245), "border": (125, 95, 0, 80),
               "text": "#3B3000", "dim": "#7D6A21", "accent": "#B26A00", "danger": "#C62828",
               "field": (125, 95, 0, 26), "field_strong": (125, 95, 0, 90), "hover": (125, 95, 0, 22),
               "menu": "#FFF7C9"},
}


def rgba(color) -> str:
    if isinstance(color, str):
        return color
    return "rgba({}, {}, {}, {})".format(*color)


def format_when(when: datetime, now: datetime) -> str:
    days = (when.date() - now.date()).days
    clock = when.strftime("%H:%M")
    if days == 0:
        return clock
    if days == 1:
        return tr("tomorrow", t=clock)
    if days == -1:
        return tr("yesterday", t=clock)
    return when.strftime("%H:%M %d/%m")


def text_color(key: str, theme_key: str, on_highlight: bool = False) -> str:
    dark_bg = theme_key == "dark" and not on_highlight
    return TEXT_COLORS[key][0 if dark_bg else 1]


def char_format(attrs: dict, theme_key: str) -> QTextCharFormat:
    """Editor format for a style; the style string is kept in STYLE_PROP so it can be read back."""
    fmt = QTextCharFormat()
    style = format_style(attrs)
    if not style:
        return fmt
    fmt.setProperty(STYLE_PROP, style)
    if attrs.get("bold"):
        fmt.setFontWeight(QFont.Bold)
    if attrs.get("italic"):
        fmt.setFontItalic(True)
    if attrs.get("underline"):
        fmt.setFontUnderline(True)
    if attrs.get("strike"):
        fmt.setFontStrikeOut(True)
    bg, fg = attrs.get("bg"), attrs.get("fg")
    if bg in HIGHLIGHTS:
        fmt.setBackground(QColor(HIGHLIGHTS[bg][0]))
    if fg in TEXT_COLORS:
        fmt.setForeground(QColor(text_color(fg, theme_key, bg in HIGHLIGHTS)))
    elif bg in HIGHLIGHTS:
        fmt.setForeground(QColor(HIGHLIGHTS[bg][1]))
    return fmt


def span_css(attrs: dict, theme_key: str, done: bool) -> str:
    css = []
    if attrs.get("bold"):
        css.append("font-weight: bold")
    if attrs.get("italic"):
        css.append("font-style: italic")
    decorations = [d for flag, d in (("underline", "underline"), ("strike", "line-through")) if attrs.get(flag)]
    if decorations:
        if done:
            decorations.append("line-through")
        css.append("text-decoration: " + " ".join(dict.fromkeys(decorations)))
    bg, fg = attrs.get("bg"), attrs.get("fg")
    if bg in HIGHLIGHTS:
        c = QColor(HIGHLIGHTS[bg][0])
        css.append(f"background-color: rgba({c.red()}, {c.green()}, {c.blue()}, 90)" if done
                   else f"background-color: {HIGHLIGHTS[bg][0]}")
    if not done:  # finished tasks keep the dimmed text colour
        if fg in TEXT_COLORS:
            css.append(f"color: {text_color(fg, theme_key, bg in HIGHLIGHTS)}")
        elif bg in HIGHLIGHTS:
            css.append(f"color: {HIGHLIGHTS[bg][1]}")
    return "; ".join(css)


def task_html(text: str, marks: Marks, theme_key: str, done: bool = False) -> str:
    """Rich text for a task label."""
    def esc(part: str) -> str:
        return html.escape(part, quote=False).replace("\n", "<br>")

    out, pos = [], 0
    for start, end, style in marks:
        out.append(esc(text[pos:start]))
        out.append(f'<span style="{span_css(parse_style(style), theme_key, done)}">{esc(text[start:end])}</span>')
        pos = end
    out.append(esc(text[pos:]))
    return '<span style="white-space: pre-wrap;">' + "".join(out) + "</span>"


def letter_icon(letter: str, color: str, size: int = 64, bold: bool = False, italic: bool = False,
                underline: bool = False, strike: bool = False, bar: Optional[str] = None) -> QPixmap:
    """A letter drawn with the given font style; `bar` adds a coloured stripe under it."""
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setRenderHint(QPainter.TextAntialiasing)
    font = QFont(QApplication.font())
    font.setPixelSize(int(size * (0.62 if bar else 0.72)))
    font.setBold(bold)
    font.setItalic(italic)
    font.setUnderline(underline)
    font.setStrikeOut(strike)
    p.setFont(font)
    p.setPen(QColor(color))
    text_rect = QRectF(0, 0, size, size * (0.78 if bar else 1.0))
    p.drawText(text_rect, Qt.AlignCenter, letter)
    if bar:
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(bar))
        p.drawRoundedRect(QRectF(size * 0.16, size * 0.78, size * 0.68, size * 0.14), size * 0.05, size * 0.05)
    p.end()
    return pm


def draw_glyph(kind: str, color: str, size: int = 64) -> QPixmap:
    """Small icons drawn in code, so they follow the theme colour."""
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    c = QColor(color)
    s = float(size)
    pen = QPen(c, s * 0.09, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    if kind == "menu":
        p.setPen(Qt.NoPen)
        p.setBrush(c)
        for y in (0.25, 0.5, 0.75):
            p.drawEllipse(QPointF(s / 2, s * y), s * 0.08, s * 0.08)
    elif kind == "close":
        p.setPen(pen)
        p.drawLine(QPointF(s * 0.3, s * 0.3), QPointF(s * 0.7, s * 0.7))
        p.drawLine(QPointF(s * 0.7, s * 0.3), QPointF(s * 0.3, s * 0.7))
    elif kind == "clock":
        p.setPen(pen)
        p.drawEllipse(QRectF(s * 0.14, s * 0.14, s * 0.72, s * 0.72))
        p.drawLine(QPointF(s * 0.5, s * 0.5), QPointF(s * 0.5, s * 0.3))
        p.drawLine(QPointF(s * 0.5, s * 0.5), QPointF(s * 0.64, s * 0.6))
    elif kind == "swatch":
        p.setPen(QPen(QColor(0, 0, 0, 60), s * 0.04))
        p.setBrush(c)
        p.drawRoundedRect(QRectF(s * 0.12, s * 0.12, s * 0.76, s * 0.76), s * 0.18, s * 0.18)
    elif kind == "dot":
        p.setPen(QPen(QColor(0, 0, 0, 70), s * 0.04))
        p.setBrush(c)
        p.drawEllipse(QRectF(s * 0.14, s * 0.14, s * 0.72, s * 0.72))
    elif kind == "nodot":  # "no colour": an empty circle with a slash
        p.setPen(QPen(c, s * 0.07))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(QRectF(s * 0.16, s * 0.16, s * 0.68, s * 0.68))
        p.drawLine(QPointF(s * 0.28, s * 0.72), QPointF(s * 0.72, s * 0.28))
    elif kind == "clear_format":  # a "T" with a slash
        p.setPen(QPen(c, s * 0.09, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(QPointF(s * 0.24, s * 0.24), QPointF(s * 0.68, s * 0.24))
        p.drawLine(QPointF(s * 0.46, s * 0.24), QPointF(s * 0.46, s * 0.8))
        p.setPen(QPen(c, s * 0.07, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(QPointF(s * 0.2, s * 0.84), QPointF(s * 0.82, s * 0.42))
    p.end()
    return pm


def app_icon_pixmap(size: int = 256) -> QPixmap:
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    s = float(size)
    grad = QLinearGradient(0, 0, s, s)
    grad.setColorAt(0.0, QColor("#4C8DFF"))
    grad.setColorAt(1.0, QColor("#7B5CFF"))
    p.setPen(Qt.NoPen)
    p.setBrush(grad)
    p.drawRoundedRect(QRectF(s * 0.06, s * 0.06, s * 0.88, s * 0.88), s * 0.2, s * 0.2)
    # First row is sharp: a ticked circle and a bar.
    p.setBrush(QColor("white"))
    p.drawEllipse(QRectF(s * 0.19, s * 0.22, s * 0.17, s * 0.17))
    p.setPen(QPen(QColor("#5B74FF"), s * 0.03, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.setBrush(Qt.NoBrush)
    check = QPainterPath(QPointF(s * 0.235, s * 0.305))
    check.lineTo(s * 0.265, s * 0.335)
    check.lineTo(s * 0.315, s * 0.272)
    p.drawPath(check)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor("white"))
    p.drawRoundedRect(QRectF(s * 0.42, s * 0.27, s * 0.39, s * 0.075), s * 0.037, s * 0.037)
    # Next rows look blurred: stacked translucent bars.
    p.setBrush(QColor(255, 255, 255, 34))
    for top in (0.5, 0.68):
        for i in range(6):
            g = s * 0.011 * i
            p.drawRoundedRect(QRectF(s * 0.2 - g, s * top - g, s * 0.6 + 2 * g, s * 0.07 + 2 * g),
                              s * 0.035 + g, s * 0.035 + g)
    p.end()
    return pm


def build_stylesheet(t: dict, pt: int) -> str:
    small = max(pt - 2, 7)
    return f"""
    #card {{ background: {rgba(t['bg'])}; border: 1px solid {rgba(t['border'])}; border-radius: 12px; }}
    #card QLabel {{ color: {t['text']}; background: transparent; }}
    #card QLabel#count, #card QLabel#empty {{ color: {t['dim']}; }}
    #title {{ font-size: {pt + 1}pt; font-weight: bold; }}
    #count {{ font-size: {max(pt - 1, 7)}pt; }}
    #taskText, #empty {{ font-size: {pt}pt; }}
    #taskText[done="true"] {{ color: {t['dim']}; text-decoration: line-through; }}
    #taskRow {{ background: transparent; border-radius: 8px; }}
    #taskRow:hover {{ background: {rgba(t['hover'])}; }}
    #card QTextEdit {{ background: {rgba(t['field'])}; color: {t['text']}; border: 1px solid transparent;
        border-radius: 8px; padding: 2px 4px; font-size: {pt}pt;
        selection-background-color: {t['accent']}; selection-color: white; }}
    #card QTextEdit#editInput {{ padding: 0px 2px; border-radius: 5px; }}
    #card QTextEdit:focus {{ border: 1px solid {t['accent']}; }}
    #card QToolButton {{ background: transparent; border: none; border-radius: 6px; padding: 2px;
        color: {t['dim']}; }}
    #card QToolButton:hover {{ background: {rgba(t['hover'])}; }}
    #card QToolButton#badge {{ font-size: {small}pt; padding: 1px 3px; }}
    #card QToolButton#badge[alert="true"] {{ color: {t['danger']}; font-weight: bold; }}
    #card QScrollArea, #listViewport, #listHost {{ background: transparent; border: none; }}
    #card QScrollBar:vertical {{ background: transparent; width: 6px; margin: 0px; }}
    #card QScrollBar::handle:vertical {{ background: {rgba(t['field_strong'])}; border-radius: 3px;
        min-height: 24px; }}
    #card QScrollBar::add-line:vertical, #card QScrollBar::sub-line:vertical {{ height: 0px;
        border: none; background: none; }}
    #card QScrollBar::add-page:vertical, #card QScrollBar::sub-page:vertical {{ background: none; }}
    QMenu {{ background: {t['menu']}; color: {t['text']}; border: 1px solid {rgba(t['border'])};
        padding: 4px; }}
    QMenu::item {{ padding: 5px 18px 5px 26px; border-radius: 4px; }}
    QMenu::item:selected {{ background: {t['accent']}; color: white; }}
    QMenu::item:disabled {{ color: {t['dim']}; }}
    QMenu::separator {{ height: 1px; background: {rgba(t['border'])}; margin: 4px 6px; }}
    #formatBar {{ background: {t['menu']}; border: 1px solid {rgba(t['border'])}; border-radius: 8px; }}
    #formatBar QToolButton {{ background: transparent; border: none; border-radius: 5px; padding: 2px; }}
    #formatBar QToolButton:hover {{ background: {rgba(t['field_strong'])}; }}
    #formatBar QToolButton:checked {{ background: {t['accent']}; }}
    #formatSep {{ background: {rgba(t['border'])}; }}
    """


def edges_at(pos: QPoint, width: int, height: int):
    """Window edges under `pos` (window coordinates); empty when not on the resize border."""
    x, y = pos.x(), pos.y()
    left, right = x < MARGIN, x >= width - MARGIN
    top, bottom = y < MARGIN, y >= height - MARGIN
    if left or right:
        top, bottom = top or y < CORNER, bottom or y >= height - CORNER
    if top or bottom:
        left, right = left or x < CORNER, right or x >= width - CORNER
    edges = Qt.Edges()
    for flag, on in ((Qt.LeftEdge, left), (Qt.RightEdge, right), (Qt.TopEdge, top), (Qt.BottomEdge, bottom)):
        if on:
            edges |= flag
    return edges


def cursor_for_edges(edges) -> Qt.CursorShape:
    e = int(edges)
    left, right = e & int(Qt.LeftEdge), e & int(Qt.RightEdge)
    top, bottom = e & int(Qt.TopEdge), e & int(Qt.BottomEdge)
    if (left and top) or (right and bottom):
        return Qt.SizeFDiagCursor
    if (right and top) or (left and bottom):
        return Qt.SizeBDiagCursor
    if left or right:
        return Qt.SizeHorCursor
    if top or bottom:
        return Qt.SizeVerCursor
    return Qt.ArrowCursor


class _XClientMessageEvent(ctypes.Structure):
    _fields_ = [("type", ctypes.c_int), ("serial", ctypes.c_ulong), ("send_event", ctypes.c_int),
                ("display", ctypes.c_void_p), ("window", ctypes.c_ulong), ("message_type", ctypes.c_ulong),
                ("format", ctypes.c_int), ("data", ctypes.c_long * 5)]


class _XEvent(ctypes.Union):
    _fields_ = [("xclient", _XClientMessageEvent), ("pad", ctypes.c_long * 24)]


def x11_set_sticky(win_id: int, sticky: bool) -> bool:
    """Ask the X11 window manager to show the window on every workspace (EWMH sticky state)."""
    try:
        xlib = ctypes.cdll.LoadLibrary("libX11.so.6")
    except OSError:
        return False
    xlib.XOpenDisplay.argtypes = [ctypes.c_char_p]
    xlib.XOpenDisplay.restype = ctypes.c_void_p
    xlib.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
    xlib.XInternAtom.restype = ctypes.c_ulong
    xlib.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
    xlib.XDefaultRootWindow.restype = ctypes.c_ulong
    xlib.XSendEvent.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_long,
                                ctypes.POINTER(_XEvent)]
    xlib.XFlush.argtypes = [ctypes.c_void_p]
    xlib.XCloseDisplay.argtypes = [ctypes.c_void_p]
    dpy = xlib.XOpenDisplay(None)
    if not dpy:
        return False
    try:
        ev = _XEvent()
        ev.xclient.type = 33  # ClientMessage
        ev.xclient.send_event = 1
        ev.xclient.display = dpy
        ev.xclient.window = win_id
        ev.xclient.message_type = xlib.XInternAtom(dpy, b"_NET_WM_STATE", 0)
        ev.xclient.format = 32
        ev.xclient.data[0] = 1 if sticky else 0  # _NET_WM_STATE_ADD / _NET_WM_STATE_REMOVE
        ev.xclient.data[1] = xlib.XInternAtom(dpy, b"_NET_WM_STATE_STICKY", 0)
        ev.xclient.data[3] = 1  # source indication: application
        mask = (1 << 20) | (1 << 19)  # SubstructureRedirectMask | SubstructureNotifyMask
        ok = xlib.XSendEvent(dpy, xlib.XDefaultRootWindow(dpy), 0, mask, ctypes.byref(ev))
        xlib.XFlush(dpy)
        return bool(ok)
    finally:
        xlib.XCloseDisplay(dpy)


class CheckCircle(QAbstractButton):
    def __init__(self, checked: bool, theme: dict, size: int) -> None:
        super().__init__()
        self._theme = theme
        self.setCheckable(True)
        self.setChecked(checked)
        self.setFixedSize(size, size)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)

    def enterEvent(self, event) -> None:
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1.5, 1.5, -1.5, -1.5)
        accent = QColor(self._theme["accent"])
        if self.isChecked():
            p.setPen(Qt.NoPen)
            p.setBrush(accent)
            p.drawEllipse(r)
            p.setPen(QPen(QColor("white"), max(1.6, r.width() * 0.12), Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.setBrush(Qt.NoBrush)
            tick = QPainterPath(QPointF(r.left() + r.width() * 0.28, r.top() + r.height() * 0.53))
            tick.lineTo(r.left() + r.width() * 0.44, r.top() + r.height() * 0.69)
            tick.lineTo(r.left() + r.width() * 0.73, r.top() + r.height() * 0.36)
            p.drawPath(tick)
        else:
            p.setPen(QPen(accent if self.underMouse() else QColor(self._theme["dim"]), 1.6))
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(r)


class StatusDot(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self._color = QColor("#5AA9FF")
        self.setFixedSize(10, 10)

    def set_color(self, color: str) -> None:
        self._color = QColor(color)
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(self._color)
        p.drawEllipse(QRectF(1, 1, 8, 8))


class ResizeGrip(QWidget):
    """Bottom-right handle; the whole window border can also be dragged."""

    def __init__(self, window: "PeekWindow") -> None:
        super().__init__()
        self._window = window
        self._color = QColor("#98A2B3")
        self.setFixedSize(14, 14)
        self.setCursor(Qt.SizeFDiagCursor)

    def set_color(self, color: str) -> None:
        self._color = QColor(color)
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(self._color)
        for x, y in ((11, 11), (7, 11), (11, 7), (3, 11), (7, 7), (11, 3)):
            p.drawEllipse(QPointF(x, y), 1.3, 1.3)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self._window.begin_resize(Qt.RightEdge | Qt.BottomEdge, event.globalPos())
        event.accept()

    def mouseMoveEvent(self, event) -> None:
        self._window.drag_to(event.globalPos())
        event.accept()

    def mouseReleaseEvent(self, event) -> None:
        self._window.end_drag()
        event.accept()


class RichEdit(QTextEdit):
    """Auto-growing task editor.

    Enter submits, Shift+Enter breaks the line, Esc cancels; selected text can
    be formatted (bold, italic, colours…) from the format bar, shortcuts or the
    context menu.
    """
    submitted = pyqtSignal()
    cancelled = pyqtSignal()
    focusLost = pyqtSignal()
    styleChanged = pyqtSignal()

    def __init__(self, theme_key: str, max_lines: int = 6) -> None:
        super().__init__()
        self.theme_key = theme_key
        self._max_lines = max_lines
        self.setAcceptRichText(False)  # pasted text comes in plain
        self.setTabChangesFocus(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.document().setDocumentMargin(2)
        self.document().documentLayout().documentSizeChanged.connect(self._fit_height)

    # ------------------------------------------------------------- content
    def content(self) -> Tuple[str, Marks]:
        parts: List[str] = []
        marks = []
        pos = 0
        block = self.document().begin()
        first = True
        while block.isValid():
            if not first:
                parts.append("\n")
                pos += 1
            first = False
            it = block.begin()
            while not it.atEnd():
                fragment = it.fragment()
                if fragment.isValid():
                    text = fragment.text().replace("\u2028", "\n").replace("\u2029", "\n").replace("\xa0", " ")
                    style = fragment.charFormat().property(STYLE_PROP)
                    if style and text:
                        marks.append((pos, pos + len(text), style))
                    parts.append(text)
                    pos += len(text)
                it += 1
            block = block.next()
        return "".join(parts), tuple(marks)

    def set_content(self, text: str, marks: Marks = ()) -> None:
        self.clear()
        cursor = QTextCursor(self.document())
        pos = 0
        for start, end, style in marks:
            cursor.insertText(text[pos:start], QTextCharFormat())
            cursor.insertText(text[start:end], char_format(parse_style(style), self.theme_key))
            pos = end
        cursor.insertText(text[pos:], QTextCharFormat())
        self.setTextCursor(cursor)

    def set_theme(self, theme_key: str) -> None:
        if theme_key != self.theme_key:
            self.theme_key = theme_key
            text, marks = self.content()
            self.set_content(text, marks)

    # ---------------------------------------------------------- formatting
    def _selection(self) -> Optional[QTextCursor]:
        cursor = self.textCursor()
        if not cursor.hasSelection():
            cursor.select(QTextCursor.WordUnderCursor)
        return cursor if cursor.hasSelection() else None

    def _runs(self, cursor: QTextCursor):
        """(start, end, attrs) of the differently styled runs inside the selection."""
        probe = QTextCursor(self.document())
        runs = []
        for pos in range(cursor.selectionStart(), cursor.selectionEnd()):
            probe.setPosition(pos + 1)  # charFormat() describes the character before the cursor
            style = probe.charFormat().property(STYLE_PROP) or ""
            if runs and runs[-1][2] == style:
                runs[-1][1] = pos + 1
            else:
                runs.append([pos, pos + 1, style])
        return [(start, end, parse_style(style)) for start, end, style in runs]

    def _restyle(self, change) -> None:
        cursor = self._selection()
        if cursor is None:
            return
        edit = QTextCursor(self.document())
        edit.beginEditBlock()  # one undo step
        for start, end, attrs in self._runs(cursor):
            edit.setPosition(start)
            edit.setPosition(end, QTextCursor.KeepAnchor)
            edit.setCharFormat(char_format(change(dict(attrs)), self.theme_key))
        edit.endEditBlock()
        self.styleChanged.emit()

    def selection_has(self, flag: str, value=True) -> bool:
        cursor = self.textCursor()
        if not cursor.hasSelection():
            return False
        return all(attrs.get(flag) == value for _s, _e, attrs in self._runs(cursor))

    def toggle_flag(self, flag: str) -> None:
        on = not self.selection_has(flag)
        self._restyle(lambda attrs: {**attrs, flag: on})

    def set_color(self, kind: str, key: Optional[str]) -> None:
        """kind is "fg" (text colour) or "bg" (highlight); key None removes it."""
        self._restyle(lambda attrs: {**attrs, kind: key})

    def toggle_highlight(self, key: str = "y") -> None:
        self.set_color("bg", None if self.selection_has("bg", key) else key)

    def clear_format(self) -> None:
        self._restyle(lambda attrs: {})

    # ---------------------------------------------------------------- size
    def _fit_height(self, *_args) -> None:
        doc = self.document()
        overhead = max(2, self.height() - self.viewport().height())
        line = QFontMetrics(doc.defaultFont()).lineSpacing()
        limit = line * self._max_lines + 2 * doc.documentMargin()
        target = int(min(doc.size().height(), limit) + overhead + 0.999)
        if target != self.height():
            self.setFixedHeight(target)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._fit_height()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._fit_height()

    # -------------------------------------------------------------- events
    def keyPressEvent(self, event) -> None:
        key, mods = event.key(), event.modifiers()
        ctrl, shift = bool(mods & Qt.ControlModifier), bool(mods & Qt.ShiftModifier)
        shortcuts = {(Qt.Key_B, False): lambda: self.toggle_flag("bold"),
                     (Qt.Key_I, False): lambda: self.toggle_flag("italic"),
                     (Qt.Key_U, False): lambda: self.toggle_flag("underline"),
                     (Qt.Key_S, True): lambda: self.toggle_flag("strike"),
                     (Qt.Key_H, False): lambda: self.toggle_highlight("y")}
        if key in (Qt.Key_Return, Qt.Key_Enter):
            if shift:
                self.insertPlainText("\n")
            else:
                self.submitted.emit()
            event.accept()
        elif key == Qt.Key_Escape:
            self.cancelled.emit()
            event.accept()
        elif ctrl and (key, shift) in shortcuts:
            shortcuts[(key, shift)]()
            event.accept()
        else:
            super().keyPressEvent(event)

    def focusOutEvent(self, event) -> None:
        super().focusOutEvent(event)
        if event.reason() != Qt.PopupFocusReason:  # menus opened while editing do not end it
            self.focusLost.emit()

    def contextMenuEvent(self, event) -> None:
        menu = QMenu(self)
        add_format_menus(menu, self)
        has_selection = self.textCursor().hasSelection()
        doc = self.document()
        menu.addSeparator()
        for item in (("undo", self.undo, doc.isUndoAvailable()), ("redo", self.redo, doc.isRedoAvailable()),
                     None, ("cut", self.cut, has_selection), ("copy", self.copy, has_selection),
                     ("paste", self.paste, self.canPaste()), None,
                     ("select_all", self.selectAll, not doc.isEmpty())):
            if item is None:
                menu.addSeparator()
                continue
            name, slot, enabled = item
            menu.addAction(tr(name), slot).setEnabled(enabled)
        menu.exec_(event.globalPos())
        menu.deleteLater()


def add_highlight_actions(menu: QMenu, editor: RichEdit) -> None:
    for key, (background, _foreground) in HIGHLIGHTS.items():
        action = menu.addAction(QIcon(draw_glyph("dot", background)), tr(f"hl_{key}"))
        action.triggered.connect(lambda _checked=False, k=key: editor.set_color("bg", k))
    menu.addSeparator()
    menu.addAction(QIcon(draw_glyph("nodot", THEMES[editor.theme_key]["dim"])), tr("hl_clear"),
                   lambda: editor.set_color("bg", None))


def add_text_color_actions(menu: QMenu, editor: RichEdit) -> None:
    for key in TEXT_COLORS:
        action = menu.addAction(QIcon(draw_glyph("dot", text_color(key, editor.theme_key))), tr(f"fc_{key}"))
        action.triggered.connect(lambda _checked=False, k=key: editor.set_color("fg", k))
    menu.addSeparator()
    menu.addAction(QIcon(draw_glyph("nodot", THEMES[editor.theme_key]["dim"])), tr("color_default"),
                   lambda: editor.set_color("fg", None))


def add_format_menus(menu: QMenu, editor: RichEdit) -> None:
    add_highlight_actions(menu.addMenu(tr("highlight_menu")), editor)
    add_text_color_actions(menu.addMenu(tr("text_color")), editor)
    menu.addAction(tr("clear_format"), editor.clear_format)


class FormatBar(QWidget):
    """Floating toolbar shown above selected text while editing.

    It is a tooltip-type window: it never takes keyboard focus, so clicking
    its buttons keeps the editor (and its selection) active.
    """

    FLAG_ICONS = (("bold", "B", "fmt_bold"), ("italic", "I", "fmt_italic"),
                  ("underline", "U", "fmt_underline"), ("strike", "S", "fmt_strike"))

    def __init__(self, window: "PeekWindow") -> None:
        super().__init__(window, Qt.ToolTip | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.editor: Optional[RichEdit] = None
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        frame = QFrame()
        frame.setObjectName("formatBar")
        outer.addWidget(frame)
        row = QHBoxLayout(frame)
        row.setContentsMargins(4, 3, 4, 3)
        row.setSpacing(1)

        self.flag_buttons = {}
        for flag, _letter, _tip in self.FLAG_ICONS:
            button = self._button(lambda _checked=False, f=flag: self._run(lambda e: e.toggle_flag(f)))
            button.setCheckable(True)
            self.flag_buttons[flag] = button
            row.addWidget(button)
        row.addWidget(self._separator())
        self.highlight_buttons = {}
        for key in HIGHLIGHTS:
            button = self._button(lambda _checked=False, k=key: self._run(lambda e: e.set_color("bg", k)))
            self.highlight_buttons[key] = button
            row.addWidget(button)
        self.no_highlight = self._button(lambda: self._run(lambda e: e.set_color("bg", None)))
        row.addWidget(self.no_highlight)
        row.addWidget(self._separator())
        self.color_button = self._button(self._open_text_colors)
        row.addWidget(self.color_button)
        self.clear_button = self._button(lambda: self._run(lambda e: e.clear_format()))
        row.addWidget(self.clear_button)

    @staticmethod
    def _button(slot) -> QToolButton:
        button = QToolButton()
        button.setFocusPolicy(Qt.NoFocus)
        button.setIconSize(QSize(16, 16))
        button.setCursor(Qt.PointingHandCursor)
        button.clicked.connect(slot)
        return button

    @staticmethod
    def _separator() -> QFrame:
        line = QFrame()
        line.setObjectName("formatSep")
        line.setFixedSize(1, 16)
        return line

    def apply_theme(self, theme_key: str) -> None:
        theme = THEMES[theme_key]
        for flag, letter, _tip in self.FLAG_ICONS:
            self.flag_buttons[flag].setIcon(QIcon(letter_icon(letter, theme["text"], **{flag: True})))
        for key, button in self.highlight_buttons.items():
            button.setIcon(QIcon(draw_glyph("dot", HIGHLIGHTS[key][0])))
        self.no_highlight.setIcon(QIcon(draw_glyph("nodot", theme["dim"])))
        self.color_button.setIcon(QIcon(letter_icon("A", theme["text"], bar=text_color("r", theme_key))))
        self.clear_button.setIcon(QIcon(draw_glyph("clear_format", theme["text"])))

    def apply_language(self) -> None:
        for flag, _letter, tip in self.FLAG_ICONS:
            self.flag_buttons[flag].setToolTip(tr(tip))
        for key, button in self.highlight_buttons.items():
            button.setToolTip(f"{tr('highlight_menu')}: {tr(f'hl_{key}')}")
        self.no_highlight.setToolTip(tr("hl_clear"))
        self.color_button.setToolTip(tr("text_color"))
        self.clear_button.setToolTip(tr("clear_format"))

    def _run(self, action) -> None:
        if self.editor is not None:
            action(self.editor)

    def _open_text_colors(self) -> None:
        if self.editor is None:
            return
        menu = QMenu(self)
        add_text_color_actions(menu, self.editor)
        menu.exec_(self.color_button.mapToGlobal(QPoint(0, self.color_button.height())))
        menu.deleteLater()

    def show_for(self, editor: RichEdit) -> None:
        self.editor = editor
        for flag, button in self.flag_buttons.items():
            button.setChecked(editor.selection_has(flag))
        self.adjustSize()
        self.move(self._position(editor))
        self.show()
        self.raise_()

    def dismiss(self) -> None:
        self.editor = None
        self.hide()

    def _position(self, editor: RichEdit) -> QPoint:
        cursor = editor.textCursor()
        start = QTextCursor(cursor)
        start.setPosition(cursor.selectionStart())
        end = QTextCursor(cursor)
        end.setPosition(cursor.selectionEnd())
        top_left = editor.viewport().mapToGlobal(editor.cursorRect(start).topLeft())
        screen = QGuiApplication.screenAt(top_left) or QGuiApplication.primaryScreen()
        area = screen.availableGeometry()
        size = self.sizeHint()
        x = top_left.x() - 6
        y = top_left.y() - size.height() - 6
        if y < area.top():  # no room above the selection: go below it
            y = editor.viewport().mapToGlobal(editor.cursorRect(end).bottomLeft()).y() + 6
        x = max(area.left(), min(x, area.right() - size.width()))
        return QPoint(x, y)


class BlurFader(QObject):
    """Blur effect on one widget that fades quickly between clear (0) and blurred (1)."""

    def __init__(self, widget: QWidget, radius: float, blurred: bool = True) -> None:
        super().__init__(widget)
        self.effect = QGraphicsBlurEffect(widget)
        self.effect.setBlurHints(QGraphicsBlurEffect.QualityHint)
        widget.setGraphicsEffect(self.effect)
        self._radius = float(radius)
        self._target = self._amount = 1.0 if blurred else 0.0
        self._anim = QVariantAnimation(self)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.valueChanged.connect(self._apply)
        self._apply(self._amount)

    @property
    def blurred(self) -> bool:
        return self._target > 0.5

    def set_radius(self, radius: float) -> None:
        self._radius = float(radius)
        self._apply(self._amount)

    def set_now(self, amount: float) -> None:
        self._anim.stop()
        self._target = float(amount)
        self._apply(amount)

    def fade_to(self, amount: float) -> None:
        if amount == self._target and (self._anim.state() == QVariantAnimation.Running
                                       or abs(self._amount - amount) < 1e-3):
            return
        self._target = amount
        self._anim.stop()
        self._anim.setDuration(BLUR_MS if amount > self._amount else REVEAL_MS)
        self._anim.setStartValue(self._amount)
        self._anim.setEndValue(float(amount))
        self._anim.start()

    def _apply(self, amount) -> None:
        self._amount = float(amount)
        radius = self._radius * self._amount
        if radius < 0.3:
            self.effect.setEnabled(False)
        else:
            self.effect.setBlurRadius(radius)
            self.effect.setEnabled(True)


class DragGhost(QWidget):
    """Picture of the task being dragged; it follows the pointer."""

    def __init__(self, parent: QWidget, pixmap: QPixmap, theme: dict) -> None:
        super().__init__(parent)
        self._pixmap = pixmap
        self._theme = theme
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.resize(pixmap.size() / pixmap.devicePixelRatio())
        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(18)
        shadow.setOffset(0, 4)
        shadow.setColor(QColor(0, 0, 0, 120))
        self.setGraphicsEffect(shadow)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(self._theme["menu"]))
        p.drawRoundedRect(r, 8, 8)
        p.drawPixmap(0, 0, self._pixmap)
        p.setPen(QPen(QColor(self._theme["accent"]), 1))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(r, 8, 8)


class DropSlot(QWidget):
    """Covers the dragged task where it sits in the list, showing where it will be dropped."""

    def __init__(self, row: QWidget, theme: dict) -> None:
        super().__init__(row)
        self._theme = theme
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setGeometry(row.rect())
        self.show()
        self.raise_()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        accent = QColor(self._theme["accent"])
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(*self._theme["bg"][:3]))  # hides the task underneath
        p.drawRoundedRect(r, 8, 8)
        accent.setAlpha(30)
        p.setBrush(accent)
        accent.setAlpha(170)
        p.setPen(QPen(accent, 1.2, Qt.DashLine))
        p.drawRoundedRect(r, 8, 8)


class TaskRow(QFrame):
    toggled = pyqtSignal(int, bool)
    edited = pyqtSignal(int, str, object)
    deleteRequested = pyqtSignal(int)
    menuRequested = pyqtSignal(int, QPoint)
    reminderMenuRequested = pyqtSignal(int, QPoint)
    editingChanged = pyqtSignal(object, bool)
    reorderStarted = pyqtSignal(object, QPoint)  # row, global position of the press
    reorderMoved = pyqtSignal(QPoint)
    reorderEnded = pyqtSignal(bool)  # True: dropped

    def __init__(self, task: Task, theme_key: str, font_pt: int, blur_radius: Optional[float] = None,
                 blurred: bool = True) -> None:
        super().__init__()
        self.task = task
        self.theme_key = theme_key
        theme = THEMES[theme_key]
        self.editor: Optional[RichEdit] = None
        self._fader: Optional[BlurFader] = None
        self._press_pos: Optional[QPoint] = None
        self._dragging = False
        self.setObjectName("taskRow")
        self.setAttribute(Qt.WA_Hover, True)

        font = QFont(QApplication.font())
        font.setPointSizeF(font_pt)
        line = QFontMetrics(font).height()
        box = max(14, round(line * 0.95))

        layout = QHBoxLayout(self)
        layout.setContentsMargins(6, 4, 4, 4)
        layout.setSpacing(8)

        self.check = CheckCircle(task.done, theme, box)
        self.check.toggled.connect(lambda on: self.toggled.emit(self.task.id, on))
        check_col = QVBoxLayout()
        check_col.setContentsMargins(0, max(0, (line - box) // 2), 0, 0)
        check_col.addWidget(self.check)
        check_col.addStretch(1)
        layout.addLayout(check_col)

        self.label = QLabel(task_html(task.text, task.marks, theme_key, task.done))
        self.label.setObjectName("taskText")
        self.label.setTextFormat(Qt.RichText)
        self.label.setTextInteractionFlags(Qt.NoTextInteraction)  # else it swallows the drag's mouse moves
        self.label.setWordWrap(True)
        self.label.setProperty("done", task.done)
        policy = self.label.sizePolicy()
        policy.setHorizontalPolicy(QSizePolicy.Ignored)  # long words must not widen the window
        self.label.setSizePolicy(policy)
        layout.addWidget(self.label, 1)

        if task.remind_at:
            badge = QToolButton()
            badge.setObjectName("badge")
            badge.setProperty("alert", task.alerting)
            badge.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
            badge.setIcon(QIcon(draw_glyph("clock", theme["danger"] if task.alerting else theme["dim"])))
            badge.setIconSize(QSize(11, 11))
            badge.setText(format_when(task.remind_at, datetime.now()))
            badge.setToolTip(tr("remind_tip", when=task.remind_at.strftime("%H:%M %d/%m/%Y")))
            badge.setCursor(Qt.PointingHandCursor)
            badge.clicked.connect(lambda: self.reminderMenuRequested.emit(self.task.id, QCursor.pos()))
            layout.addWidget(badge, 0, Qt.AlignTop)

        self.delete_btn = QToolButton()
        self.delete_btn.setIcon(QIcon(draw_glyph("close", theme["dim"])))
        self.delete_btn.setIconSize(QSize(12, 12))
        self.delete_btn.setToolTip(tr("delete"))
        self.delete_btn.setCursor(Qt.PointingHandCursor)
        self.delete_btn.clicked.connect(lambda: self.deleteRequested.emit(self.task.id))
        policy = self.delete_btn.sizePolicy()
        policy.setRetainSizeWhenHidden(True)
        self.delete_btn.setSizePolicy(policy)
        self.delete_btn.hide()
        layout.addWidget(self.delete_btn, 0, Qt.AlignTop)
        if blur_radius is not None:  # "reveal only the task under the pointer" mode
            self._fader = BlurFader(self, blur_radius, blurred)

    def set_revealed(self, revealed: bool) -> None:
        if self._fader is not None:
            self._fader.fade_to(0.0 if revealed else 1.0)

    def reveal_now(self) -> None:
        if self._fader is not None:
            self._fader.set_now(0.0)

    def is_revealed(self) -> bool:
        return self._fader is not None and not self._fader.blurred

    def set_blur_radius(self, radius: float) -> None:
        if self._fader is not None:
            self._fader.set_radius(radius)

    def enterEvent(self, event) -> None:
        self.delete_btn.show()
        self.set_revealed(True)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self.delete_btn.hide()
        if self.editor is None and QApplication.activePopupWidget() is None:  # keep it clear for its menu
            self.set_revealed(False)
        super().leaveEvent(event)

    # Pressing on a task and moving the pointer drags it to a new place in the list.
    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and self.editor is None:
            self._press_pos = QPoint(event.globalPos())
            self._dragging = False
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._press_pos is None or not event.buttons() & Qt.LeftButton:
            super().mouseMoveEvent(event)
            return
        if not self._dragging and ((event.globalPos() - self._press_pos).manhattanLength()
                                   >= QApplication.startDragDistance()):
            self._dragging = True
            self.reorderStarted.emit(self, self._press_pos)
        if self._dragging:
            self.reorderMoved.emit(QPoint(event.globalPos()))
        event.accept()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() != Qt.LeftButton or self._press_pos is None:
            super().mouseReleaseEvent(event)
            return
        dragging = self._dragging
        self.stop_drag()
        if dragging:
            self.reorderEnded.emit(True)
        event.accept()

    def stop_drag(self) -> None:
        """Ignore the rest of the current press (the drag was cancelled)."""
        self._press_pos = None
        self._dragging = False

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self.start_edit()
            event.accept()
        else:
            super().mouseDoubleClickEvent(event)

    def contextMenuEvent(self, event) -> None:
        self.menuRequested.emit(self.task.id, event.globalPos())
        event.accept()

    def start_edit(self) -> None:
        if self.editor is not None:
            return
        self.set_revealed(True)
        editor = RichEdit(self.theme_key, max_lines=8)
        editor.setObjectName("editInput")
        editor.setToolTip(tr("input_tip"))
        editor.set_content(self.task.text, self.task.marks)
        editor.submitted.connect(lambda: self.finish_edit(True))
        editor.cancelled.connect(lambda: self.finish_edit(False))
        editor.focusLost.connect(lambda: self.finish_edit(True))
        self.editor = editor
        self.layout().replaceWidget(self.label, editor)
        self.label.hide()
        editor.show()  # layouts only show new children on the next event loop pass; focus needs it now
        self.editingChanged.emit(self, True)
        editor.setFocus(Qt.OtherFocusReason)
        editor.selectAll()

    def finish_edit(self, commit: bool) -> None:
        editor, self.editor = self.editor, None
        if editor is None:  # already finished (e.g. focus-out right after Enter)
            return
        text, marks = clean_text(*editor.content())
        self.layout().replaceWidget(editor, self.label)
        self.label.show()
        editor.hide()
        editor.deleteLater()
        changed = commit and bool(text) and (text, marks) != (self.task.text, self.task.marks)
        if changed:  # show the new text right away; the list is rebuilt a moment later
            self.label.setText(task_html(text, marks, self.theme_key, self.task.done))
        self.editingChanged.emit(self, False)
        if changed:
            self.edited.emit(self.task.id, text, marks)


class _OutsideClickFilter(QObject):
    """Installed on the application only while a task is being edited."""

    def __init__(self, window: "PeekWindow") -> None:
        super().__init__(window)
        self._window = window

    def eventFilter(self, obj, event) -> bool:
        if event.type() == QEvent.MouseButtonPress and isinstance(obj, QWidget):
            self._window.on_press_while_editing(obj, event.globalPos())
        return False


class _EscapeFilter(QObject):
    """Installed on the application only while a task is being dragged: Esc cancels the drag."""

    def __init__(self, window: "PeekWindow") -> None:
        super().__init__(window)
        self._window = window

    def eventFilter(self, obj, event) -> bool:
        if event.type() == QEvent.KeyPress and event.key() == Qt.Key_Escape:
            self._window.cancel_reorder()
            return True
        return False


class _Reorder:
    """A task being dragged to a new place in the list."""

    def __init__(self, row: TaskRow, ghost: DragGhost, slot: DropSlot, grab_y: int, origin: int) -> None:
        self.row = row
        self.ghost = ghost
        self.slot = slot
        self.grab_y = grab_y    # where the task was grabbed, from its top edge
        self.origin = origin    # index in the list before the drag
        self.pos = QPoint()     # last pointer position (global)


class PeekWindow(QWidget):
    def __init__(self, db: Storage, icon_path: Optional[Path] = None) -> None:
        super().__init__()
        self.db = db
        self.icon_path = icon_path
        get = db.get_setting
        theme = get("theme", "dark")
        self.theme_key = theme if theme in THEMES else "dark"
        self.lang = get("lang", "vi")
        set_ui_language(self.lang)
        self.blur_level = max(0, int(get("blur", 7)))
        self.idle_opacity = min(1.0, max(0.2, float(get("idle_opacity", 1.0))))
        self.font_pt = max(8, min(24, int(get("font_pt", DEFAULT_FONT_PT))))
        self.hide_done = bool(get("hide_done", False))
        self.on_top = bool(get("on_top", True))
        self.all_workspaces = bool(get("all_workspaces", True))
        self.reveal_mode = "row" if get("reveal_mode", "all") == "row" else "all"

        self._all_tasks: List[Task] = []
        self._rows: List[TaskRow] = []
        self._pointer_inside = False
        self._editing_row: Optional[TaskRow] = None
        self._click_filter = _OutsideClickFilter(self)
        self._reorder: Optional[_Reorder] = None
        self._escape_filter = _EscapeFilter(self)
        self._modal_depth = 0
        self._reveal = 0.0  # 0 = idle (blurred), 1 = revealed
        self._refresh_pending = False
        self._last_refresh_day = None
        self._drag_mode: Optional[str] = None  # "pending-move" | "move" | "resize"
        self._drag_edges = Qt.Edges()
        self._drag_origin = QPoint()
        self._drag_geom = QRect()
        self._server: Optional[QLocalServer] = None
        self.tray: Optional[QSystemTrayIcon] = None

        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(QIcon(app_icon_pixmap(128)))
        self.setWindowFlags(self._window_flags())
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setMouseTracking(True)
        self.setMinimumSize(220, 140)

        self._anim = QVariantAnimation(self)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.valueChanged.connect(self._apply_reveal)
        self._geom_timer = self._single_shot(600, self._save_geometry)
        self._refresh_timer = self._single_shot(220, self._refresh_when_idle)
        self._bar_timer = self._single_shot(120, self._update_format_bar)
        self._scroll_timer = QTimer(self)  # scrolls the list while a task is dragged near its edges
        self._scroll_timer.setInterval(25)
        self._scroll_timer.timeout.connect(self._auto_scroll)

        self._build_ui()
        self.format_bar = FormatBar(self)
        self._setup_tray()
        self.apply_theme()
        self.apply_language()
        self._restore_geometry()
        self._apply_reveal(0.0)

        self._reminder_timer = QTimer(self)
        self._reminder_timer.setInterval(REMINDER_CHECK_MS)
        self._reminder_timer.timeout.connect(self.check_reminders)
        self._reminder_timer.start()
        QTimer.singleShot(1500, self.check_reminders)

        # Safety net for hover: on X11 and macOS the real pointer position is cheap to read, so
        # hover keeps working even when Qt misses enter/leave events — a window that is not the
        # active app gets no enter event at all on macOS, and this card is meant to be read
        # while you work in another window.
        self._pointer_timer = QTimer(self)
        self._pointer_timer.setInterval(POINTER_POLL_MS)
        self._pointer_timer.timeout.connect(self._poll_pointer)
        if pointer_poll_supported():
            self._pointer_timer.start()

        for keys, slot in (("Ctrl+N", self.focus_input), ("Ctrl+=", lambda: self.zoom(1)),
                           ("Ctrl++", lambda: self.zoom(1)), ("Ctrl+-", lambda: self.zoom(-1)),
                           ("Ctrl+0", lambda: self.set_font_size(DEFAULT_FONT_PT))):
            QShortcut(QKeySequence(keys), self, activated=slot)

    def _single_shot(self, msec: int, slot) -> QTimer:
        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.setInterval(msec)
        timer.timeout.connect(slot)
        return timer

    def _window_flags(self):
        if IS_MAC:
            # Qt.Tool keeps the window off the dock on Ubuntu, but on macOS it is a
            # Cocoa panel that hides as soon as another app is focused. A borderless
            # NSWindow with the accessory activation policy stays put instead.
            flags = Qt.Window | Qt.FramelessWindowHint
            if self.on_top:
                flags |= Qt.WindowStaysOnTopHint
            return flags
        flags = Qt.Tool | Qt.FramelessWindowHint
        if self.on_top:
            flags |= Qt.WindowStaysOnTopHint
        return flags

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(MARGIN, MARGIN, MARGIN, MARGIN)
        self.card = QFrame()
        self.card.setObjectName("card")
        self.card.setCursor(Qt.ArrowCursor)  # do not inherit the resize cursor of the border
        outer.addWidget(self.card)

        box = QVBoxLayout(self.card)
        box.setContentsMargins(10, 8, 8, 8)
        box.setSpacing(6)

        header = QHBoxLayout()
        header.setSpacing(6)
        self.dot = StatusDot()
        self.title = QLabel()
        self.title.setObjectName("title")
        self.count = QLabel()
        self.count.setObjectName("count")
        self.menu_btn = QToolButton()
        self.menu_btn.setIconSize(QSize(16, 16))
        self.menu_btn.setCursor(Qt.PointingHandCursor)
        self.menu_btn.clicked.connect(self._open_main_menu_from_button)
        header.addWidget(self.dot)
        header.addWidget(self.title)
        header.addWidget(self.count)
        header.addStretch(1)
        header.addWidget(self.menu_btn)
        box.addLayout(header)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.viewport().setObjectName("listViewport")
        self.scroll.viewport().setAutoFillBackground(False)
        self.scroll.viewport().installEventFilter(self)
        self.list_host = QWidget()
        self.list_host.setObjectName("listHost")
        self.list_layout = QVBoxLayout(self.list_host)
        self.list_layout.setContentsMargins(0, 0, 2, 0)
        self.list_layout.setSpacing(1)
        self.empty_label = QLabel()
        self.empty_label.setObjectName("empty")
        self.empty_label.setAlignment(Qt.AlignCenter)
        self.empty_label.setWordWrap(True)
        self.list_layout.addWidget(self.empty_label)
        self.list_layout.addStretch(1)
        self.scroll.setWidget(self.list_host)
        self.scroll.verticalScrollBar().valueChanged.connect(lambda _value: self._bar_timer.start())
        box.addWidget(self.scroll, 1)

        # The whole list is blurred while the pointer is away.
        self.blur = QGraphicsBlurEffect(self.scroll)
        self.blur.setBlurHints(QGraphicsBlurEffect.QualityHint)
        self.scroll.setGraphicsEffect(self.blur)

        footer = QHBoxLayout()
        footer.setSpacing(4)
        self.input = RichEdit(self.theme_key, max_lines=4)
        self.input.setObjectName("addInput")
        self.input.submitted.connect(self._add_from_input)
        self.input.cancelled.connect(self._cancel_input)
        self._watch_editor(self.input)
        self.grip = ResizeGrip(self)
        footer.addWidget(self.input, 1)
        footer.addWidget(self.grip, 0, Qt.AlignBottom)
        box.addLayout(footer)

    def apply_theme(self) -> None:
        theme = THEMES[self.theme_key]
        self.setStyleSheet(build_stylesheet(theme, self.font_pt))
        self.menu_btn.setIcon(QIcon(draw_glyph("menu", theme["dim"])))
        self.grip.set_color(theme["dim"])
        self.input.set_theme(self.theme_key)
        self.format_bar.apply_theme(self.theme_key)
        self.refresh()

    def apply_language(self) -> None:
        self.title.setText(tr("title"))
        self.menu_btn.setToolTip(tr("options"))
        self.grip.setToolTip(tr("resize_tip"))
        self.empty_label.setText(tr("empty"))
        self.input.setPlaceholderText(tr("placeholder"))
        self.input.setToolTip(tr("input_tip"))
        self.format_bar.apply_language()
        if self.tray is not None:
            for action, key in self._tray_actions:
                action.setText(tr(key))
        self.refresh()

    # ------------------------------------------------------------ task list
    def refresh(self) -> None:
        if self._editing_row is not None or self._reorder is not None:  # would destroy the editor/drag
            self._refresh_pending = True
            return
        self._refresh_pending = False
        theme = THEMES[self.theme_key]
        bar = self.scroll.verticalScrollBar()
        keep = bar.value()
        self._all_tasks = self.db.list_tasks()
        visible = [t for t in self._all_tasks if not (self.hide_done and t.done)]
        revealed_ids = {row.task.id for row in self._rows if row.is_revealed()}
        for row in self._rows:
            row.hide()
            row.deleteLater()
        self._rows = []
        row_blur = self.blur_level if self.reveal_mode == "row" else None
        for index, task in enumerate(visible):
            row = TaskRow(task, self.theme_key, self.font_pt, row_blur, task.id not in revealed_ids)
            row.toggled.connect(self._on_toggled)
            row.edited.connect(self._on_edited)
            row.deleteRequested.connect(self._delete)
            row.menuRequested.connect(self._open_row_menu)
            row.reminderMenuRequested.connect(self._open_reminder_menu)
            row.editingChanged.connect(self._on_editing_changed)
            row.reorderStarted.connect(self._start_reorder)
            row.reorderMoved.connect(self._move_reorder)
            row.reorderEnded.connect(self._end_reorder)
            self.list_layout.insertWidget(index, row)
            self._rows.append(row)
        self.empty_label.setVisible(not visible)
        if row_blur is not None:  # once the new rows are laid out, reveal the one under the pointer
            QTimer.singleShot(60, self._sync_row_reveal)

        remaining = sum(not t.done for t in self._all_tasks)
        if not self._all_tasks:
            self.count.setText("")
        elif remaining == 0:
            self.count.setText(tr("all_done"))
        else:
            self.count.setText(tr("left", n=remaining))
        alert = any(t.alerting for t in self._all_tasks)
        self.dot.set_color(theme["danger"] if alert else theme["accent"])
        self.dot.setToolTip(tr("alert_tip") if alert else "")
        self._last_refresh_day = datetime.now().date()
        QTimer.singleShot(0, lambda: bar.setValue(keep))

    def _refresh_when_idle(self) -> None:
        if QApplication.mouseButtons() != Qt.NoButton:  # never rebuild rows in the middle of a click
            self._refresh_timer.start()
            return
        self.refresh()

    def _row(self, task_id: int) -> Optional[TaskRow]:
        return next((r for r in self._rows if r.task.id == task_id), None)

    def _add_from_input(self) -> None:
        text, marks = clean_text(*self.input.content())
        if not text:
            return
        task = self.db.add_task(text, marks)
        self.input.clear()
        self.refresh()
        row = self._row(task.id)
        if row is not None:
            QTimer.singleShot(0, lambda: self.scroll.ensureWidgetVisible(row))

    def _cancel_input(self) -> None:
        self.input.clear()
        self.input.clearFocus()

    def focus_input(self) -> None:
        self.bring_to_front()
        self.input.setFocus(Qt.ShortcutFocusReason)

    def _on_toggled(self, task_id: int, done: bool) -> None:
        self.db.set_done(task_id, done)
        self._refresh_timer.start()  # let the tick animation show before the row moves

    def _set_done(self, task_id: int, done: bool) -> None:
        self.db.set_done(task_id, done)
        self.refresh()

    def _on_edited(self, task_id: int, text: str, marks) -> None:
        self.db.update_text(task_id, text, marks)
        self._refresh_timer.start()

    def _edit_row(self, task_id: int) -> None:
        row = self._row(task_id)
        if row is not None:
            row.start_edit()

    def _delete(self, task_id: int) -> None:
        self.db.delete_task(task_id)
        self.refresh()

    def _move(self, task_id: int, step: int) -> None:
        if self.db.move(task_id, step):
            self.refresh()

    def _on_editing_changed(self, row: TaskRow, editing: bool) -> None:
        app = QApplication.instance()
        if editing:
            if self._editing_row is not None and self._editing_row is not row:
                self._editing_row.finish_edit(True)
            self._editing_row = row
            self._watch_editor(row.editor)
            app.installEventFilter(self._click_filter)
            self._update_reveal()
            return
        if self._editing_row is row:
            self._editing_row = None
            app.removeEventFilter(self._click_filter)
        self.format_bar.dismiss()
        if self._refresh_pending:
            self._refresh_timer.start()
        self._resync_pointer()

    def on_press_while_editing(self, widget: QWidget, global_pos: QPoint) -> None:
        """A click anywhere else in the window ends the inline edit (and saves it)."""
        row = self._editing_row
        editor = row.editor if row is not None else None
        if editor is None or widget.window() is not self:
            return
        # Use the pointer position, not the receiver: the editor ignores right/middle presses,
        # which then propagate to its parents.
        if editor.rect().contains(editor.mapFromGlobal(global_pos)):
            return
        row.finish_edit(True)

    # ----------------------------------------------------------- format bar
    def _watch_editor(self, editor: RichEdit) -> None:
        editor.selectionChanged.connect(self._bar_timer.start)
        editor.styleChanged.connect(self._update_format_bar)
        editor.focusLost.connect(self._bar_timer.start)

    def _active_editor(self) -> Optional[RichEdit]:
        row = self._editing_row
        if row is not None and row.editor is not None:
            return row.editor
        return self.input if self.input.hasFocus() else None

    def _update_format_bar(self) -> None:
        editor = self._active_editor()
        if (editor is None or not self.isVisible() or self._reorder is not None
                or not editor.textCursor().hasSelection()):
            self.format_bar.dismiss()
            return
        if QApplication.mouseButtons() & Qt.LeftButton:  # still dragging out the selection
            self._bar_timer.start()
            return
        self.format_bar.show_for(editor)

    def changeEvent(self, event) -> None:
        if (event.type() == QEvent.ActivationChange and not self.isActiveWindow()
                and self._editing_row is not None and QApplication.activePopupWidget() is None
                and self._modal_depth == 0):
            self._editing_row.finish_edit(True)  # the user switched to another application
        super().changeEvent(event)

    def clear_done(self) -> None:
        n_done = sum(t.done for t in self._all_tasks)
        if not n_done:
            return
        box = QMessageBox(QMessageBox.Question, APP_NAME, tr("clear_done_q", n=n_done),
                          QMessageBox.Yes | QMessageBox.No, self)
        box.button(QMessageBox.Yes).setText(tr("delete"))
        box.button(QMessageBox.No).setText(tr("cancel"))
        box.setDefaultButton(QMessageBox.No)
        if self._run_modal(box) == QMessageBox.Yes:
            self.db.clear_done()
            self.refresh()
        box.deleteLater()

    # ------------------------------------------------------------ reminders
    def _set_reminder(self, task_id: int, when: Optional[datetime]) -> None:
        self.db.set_reminder(task_id, when)
        self.refresh()
        if when is not None and when <= datetime.now():
            QTimer.singleShot(0, self.check_reminders)

    def check_reminders(self) -> None:
        now = datetime.now()
        due = self.db.due_reminders(now)
        for task in due:
            self.db.mark_reminded(task.id)
            self._notify(tr("notify_title"), task.text)
        if due or now.date() != self._last_refresh_day:
            self.refresh()

    def _notify(self, title: str, body: str) -> None:
        if IS_MAC:
            mac.notify(title, body, self.tray)  # includes the menu-bar balloon fallback
            return
        args = ["-a", APP_NAME, "-u", "critical"]
        if self.icon_path:
            args += ["-i", str(self.icon_path)]
        started = QProcess.startDetached("notify-send", args + ["--", title, body])
        if isinstance(started, tuple):
            started = started[0]
        if not started and self.tray is not None:
            self.tray.showMessage(title, body, QSystemTrayIcon.Information, 15000)

    def _pick_reminder(self, task_id: int) -> None:
        task = self.db.get_task(task_id)
        if task is None:
            return
        start = task.remind_at or (datetime.now() + timedelta(minutes=30)).replace(second=0, microsecond=0)
        dialog = QDialog(self)
        dialog.setWindowTitle(tr("set_reminder"))
        layout = QVBoxLayout(dialog)
        text = QLabel(task.text)
        text.setTextFormat(Qt.PlainText)
        text.setWordWrap(True)
        editor = QDateTimeEdit(QDateTime(QDate(start.year, start.month, start.day), QTime(start.hour, start.minute)))
        editor.setCalendarPopup(True)
        editor.setDisplayFormat("HH:mm   dd/MM/yyyy")
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText(tr("set"))
        buttons.button(QDialogButtonBox.Cancel).setText(tr("cancel"))
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(text)
        layout.addWidget(editor)
        layout.addWidget(buttons)
        if self._run_modal(dialog) == QDialog.Accepted:
            self._set_reminder(task_id, editor.dateTime().toPyDateTime().replace(second=0, microsecond=0))
        dialog.deleteLater()

    # ----------------------------------------------------------------- menus
    def _exec_menu(self, menu: QMenu, pos: QPoint) -> None:
        menu.exec_(pos)
        menu.deleteLater()
        self._resync_pointer()

    def _run_modal(self, dialog) -> int:
        self._modal_depth += 1
        self._update_reveal()
        try:
            return dialog.exec_()
        finally:
            self._modal_depth -= 1
            self._resync_pointer()

    def _open_main_menu_from_button(self) -> None:
        self._exec_menu(self.build_main_menu(), self.menu_btn.mapToGlobal(QPoint(0, self.menu_btn.height())))

    def contextMenuEvent(self, event) -> None:
        self._exec_menu(self.build_main_menu(), event.globalPos())

    def build_main_menu(self) -> QMenu:
        menu = QMenu(self)
        menu.addAction(tr("new_task") + "\t" + key_label("Ctrl+N"), self.focus_input)
        menu.addSeparator()
        self._add_toggle(menu, tr("hide_done"), self.hide_done, self.set_hide_done)
        n_done = sum(t.done for t in self._all_tasks)
        clear = menu.addAction(tr("clear_done_n", n=n_done) if n_done else tr("clear_done"), self.clear_done)
        clear.setEnabled(n_done > 0)
        menu.addSeparator()
        self._add_choices(menu, tr("blur_menu"), BLUR_LEVELS, self.blur_level, self.set_blur_level)
        self._add_toggle(menu, tr("reveal_row_only"), self.reveal_mode == "row",
                         lambda on: self.set_reveal_mode("row" if on else "all"))
        self._add_choices(menu, tr("opacity_menu"), OPACITY_LEVELS, self.idle_opacity, self.set_idle_opacity)
        self._add_choices(menu, tr("theme_menu"), [(t["label"], k) for k, t in THEMES.items()], self.theme_key,
                          self.set_theme)
        self._add_choices(menu, tr("font_menu"), FONT_SIZES, self.font_pt, self.set_font_size)
        self._add_choices(menu, tr("language_menu"), [(name, code) for code, name in LANGUAGES], self.lang,
                          self.set_language)
        menu.addSeparator()
        self._add_toggle(menu, tr("on_top"), self.on_top, self.set_on_top)
        if IS_MAC or QGuiApplication.platformName() == "xcb":
            self._add_toggle(menu, tr("all_workspaces"), self.all_workspaces, self.set_all_workspaces)
        self._add_toggle(menu, tr("autostart_mac" if IS_MAC else "autostart"), autostart_active(), self.set_autostart)
        if self.tray is not None:
            menu.addAction(tr("to_tray"), self.hide)
        menu.addSeparator()
        menu.addAction(tr("quit"), self.quit_app)
        return menu

    @staticmethod
    def _add_toggle(menu: QMenu, text: str, checked: bool, setter) -> None:
        action = menu.addAction(text)
        action.setCheckable(True)
        action.setChecked(checked)
        # Deferred so the menu is fully closed before the window may be re-created.
        action.toggled.connect(lambda on: QTimer.singleShot(0, lambda: setter(on)))

    @staticmethod
    def _add_choices(menu: QMenu, title: str, choices, current, setter) -> None:
        sub = menu.addMenu(title)
        group = QActionGroup(sub)
        for label, value in choices:
            action = sub.addAction(tr(label) if label in STRINGS else label)
            action.setCheckable(True)
            if isinstance(value, float):
                action.setChecked(abs(value - float(current)) < 1e-6)
            else:
                action.setChecked(value == current)
            action.setActionGroup(group)
            action.triggered.connect(lambda _checked=False, v=value: QTimer.singleShot(0, lambda: setter(v)))

    def _open_row_menu(self, task_id: int, pos: QPoint) -> None:
        task = self.db.get_task(task_id)
        if task is None:
            return
        menu = QMenu(self)
        menu.addAction(tr("edit"), lambda: self._edit_row(task_id))
        menu.addAction(tr("mark_undone") if task.done else tr("mark_done"),
                       lambda: self._set_done(task_id, not task.done))
        reminder = menu.addMenu(QIcon(draw_glyph("clock", THEMES[self.theme_key]["text"])), tr("remind_menu"))
        self._fill_reminder_menu(reminder, task)
        menu.addSeparator()
        menu.addAction(tr("move_up"), lambda: self._move(task_id, -1))
        menu.addAction(tr("move_down"), lambda: self._move(task_id, 1))
        menu.addSeparator()
        menu.addAction(tr("delete"), lambda: self._delete(task_id))
        self._exec_menu(menu, pos)

    def _open_reminder_menu(self, task_id: int, pos: QPoint) -> None:
        task = self.db.get_task(task_id)
        if task is not None:
            menu = QMenu(self)
            self._fill_reminder_menu(menu, task)
            self._exec_menu(menu, pos)

    def _fill_reminder_menu(self, menu: QMenu, task: Task) -> None:
        now = datetime.now().replace(second=0, microsecond=0)
        presets = (("in_15", now + timedelta(minutes=15)),
                   ("in_30", now + timedelta(minutes=30)),
                   ("in_60", now + timedelta(hours=1)),
                   ("tomorrow_9", (now + timedelta(days=1)).replace(hour=9, minute=0)))
        for key, when in presets:
            menu.addAction(tr(key), lambda _checked=False, w=when: self._set_reminder(task.id, w))
        menu.addSeparator()
        menu.addAction(tr("pick_time"), lambda: self._pick_reminder(task.id))
        if task.remind_at:
            menu.addAction(tr("no_reminder"), lambda: self._set_reminder(task.id, None))

    # -------------------------------------------------------------- settings
    def set_theme(self, key: str) -> None:
        if key in THEMES:
            self.theme_key = key
            self.db.set_setting("theme", key)
            self.apply_theme()

    def set_language(self, code: str) -> None:
        self.lang = code
        self.db.set_setting("lang", code)
        set_ui_language(code)
        self.apply_language()

    def set_blur_level(self, radius: int) -> None:
        self.blur_level = int(radius)
        self.db.set_setting("blur", self.blur_level)
        self._apply_reveal(self._reveal)
        for row in self._rows:
            row.set_blur_radius(self.blur_level)

    def set_reveal_mode(self, mode: str) -> None:
        self.reveal_mode = "row" if mode == "row" else "all"
        self.db.set_setting("reveal_mode", self.reveal_mode)
        self._apply_reveal(self._reveal)
        self.refresh()

    def set_idle_opacity(self, opacity: float) -> None:
        self.idle_opacity = float(opacity)
        self.db.set_setting("idle_opacity", self.idle_opacity)
        self._apply_reveal(self._reveal)

    def set_font_size(self, pt: int) -> None:
        pt = max(8, min(24, int(pt)))
        if pt != self.font_pt:
            self.font_pt = pt
            self.db.set_setting("font_pt", pt)
            self.apply_theme()

    def zoom(self, step: int) -> None:
        self.set_font_size(self.font_pt + step)

    def set_hide_done(self, on: bool) -> None:
        self.hide_done = bool(on)
        self.db.set_setting("hide_done", self.hide_done)
        self.refresh()

    def set_on_top(self, on: bool) -> None:
        self.on_top = bool(on)
        self.db.set_setting("on_top", self.on_top)
        geometry, visible = self.geometry(), self.isVisible()
        self.setWindowFlags(self._window_flags())  # hides and re-creates the native window
        self.setGeometry(geometry)
        if visible:
            self.show()
            if IS_MAC:  # a re-created NSWindow loses the Cocoa overrides
                mac.configure_window(self, self.all_workspaces)

    def set_all_workspaces(self, on: bool) -> None:
        self.all_workspaces = bool(on)
        self.db.set_setting("all_workspaces", self.all_workspaces)
        self._apply_workspace_state()

    def set_autostart(self, on: bool) -> None:
        if IS_MAC:
            mac.set_login_item(on, self.db.path)
            return
        if on:
            write_desktop_file(autostart_path(), self.icon_path or ensure_icon(), autostart=True)
        elif autostart_path().exists():
            autostart_path().unlink()

    def _apply_workspace_state(self) -> None:
        if IS_MAC:
            if self.isVisible():
                mac.configure_window(self, self.all_workspaces)
            return
        if QGuiApplication.platformName() == "xcb" and self.isVisible():
            x11_set_sticky(int(self.winId()), self.all_workspaces)

    # ------------------------------------------------- blur / reveal on hover
    def enterEvent(self, event) -> None:
        self._pointer_inside = True
        self._update_reveal()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._pointer_inside = False
        self.setCursor(Qt.ArrowCursor)
        row = self._editing_row
        over_bar = self.format_bar.isVisible() and self.format_bar.geometry().contains(QCursor.pos())
        if (row is not None and row.editor is not None and not row.editor.hasFocus() and not over_bar
                and QApplication.activePopupWidget() is None and self._modal_depth == 0):
            row.finish_edit(True)  # nobody is typing into it any more
        self._update_reveal()
        super().leaveEvent(event)

    def _resync_pointer(self) -> None:
        """Re-read the pointer position after menus/dialogs, which steal enter/leave events."""
        self._pointer_inside = self.isVisible() and self.frameGeometry().contains(QCursor.pos())
        self._update_reveal()
        self._sync_row_reveal()

    def _poll_pointer(self) -> None:
        if self.isVisible() and self._modal_depth == 0 and QApplication.activePopupWidget() is None:
            self._resync_pointer()

    def _sync_row_reveal(self) -> None:
        if self.reveal_mode != "row" or QApplication.activePopupWidget() is not None:
            return
        pos = QCursor.pos()
        dragging = self._reorder is not None  # the whole list is readable while reordering
        for row in self._rows:
            over = self._pointer_inside and row.isVisible() and row.rect().contains(row.mapFromGlobal(pos))
            row.set_revealed(over or dragging or row.editor is not None)

    def _keep_revealed(self) -> bool:
        return (self._pointer_inside or self._editing_row is not None or self._reorder is not None
                or self._modal_depth > 0 or QApplication.activePopupWidget() is not None)

    def _update_reveal(self) -> None:
        self._animate_reveal(1.0 if self._keep_revealed() else 0.0)

    def _animate_reveal(self, target: float) -> None:
        running = self._anim.state() == QVariantAnimation.Running
        if (running and self._anim.endValue() == target) or (not running and abs(self._reveal - target) < 1e-3):
            return
        self._anim.stop()
        self._anim.setDuration(REVEAL_MS if target > self._reveal else BLUR_MS)
        self._anim.setStartValue(float(self._reveal))
        self._anim.setEndValue(float(target))
        self._anim.start()

    def _apply_reveal(self, value) -> None:
        self._reveal = float(value)
        # In "row" mode each task row has its own blur, so the list as a whole stays sharp.
        radius = self.blur_level * (1.0 - self._reveal) if self.reveal_mode == "all" else 0.0
        if radius < 0.3:
            self.blur.setEnabled(False)  # crisp text, no offscreen rendering
        else:
            self.blur.setBlurRadius(radius)
            self.blur.setEnabled(True)
        self.setWindowOpacity(self.idle_opacity + (1.0 - self.idle_opacity) * self._reveal)

    # ---------------------------------------------------- drag to reorder
    def _start_reorder(self, row: TaskRow, press_pos: QPoint) -> None:
        if self._reorder is not None or row not in self._rows:
            return
        theme = THEMES[self.theme_key]
        self.format_bar.dismiss()
        row.delete_btn.hide()
        row.reveal_now()  # the picture must be sharp even when only one task is revealed
        ghost = DragGhost(self, row.grab(), theme)
        slot = DropSlot(row, theme)
        self._reorder = _Reorder(row, ghost, slot, row.mapFromGlobal(press_pos).y(), self._rows.index(row))
        QApplication.setOverrideCursor(Qt.ClosedHandCursor)
        QApplication.instance().installEventFilter(self._escape_filter)
        self._scroll_timer.start()
        self._update_reveal()
        self._sync_row_reveal()
        ghost.show()
        self._move_reorder(press_pos)

    def _move_reorder(self, global_pos: QPoint) -> None:
        state = self._reorder
        if state is None:
            return
        state.pos = QPoint(global_pos)
        viewport = self.scroll.viewport()
        top = viewport.mapTo(self, QPoint(0, 0)).y()
        height = state.ghost.height()
        y = self.mapFromGlobal(global_pos).y() - state.grab_y
        y = max(top - height // 2, min(y, top + viewport.height() - height // 2))  # keep it over the list
        state.ghost.move(state.row.mapTo(self, QPoint(0, 0)).x(), y)
        state.ghost.raise_()
        self._place_slot(y + height / 2)

    def _place_slot(self, center: float) -> None:
        """Move the dragged task, within its group, to where its picture is; the others make room."""
        row = self._reorder.row

        def middle(other: TaskRow) -> int:
            return other.mapTo(self, other.rect().center()).y()

        while True:
            i = self._rows.index(row)
            above = self._rows[i - 1] if i > 0 else None
            below = self._rows[i + 1] if i + 1 < len(self._rows) else None
            if above is not None and above.task.done == row.task.done and center < middle(above):
                target = i - 1
            elif below is not None and below.task.done == row.task.done and center > middle(below):
                target = i + 1
            else:
                return
            self._move_row_widget(row, target)

    def _move_row_widget(self, row: TaskRow, index: int) -> None:
        # The row stays visible while it moves, so it keeps receiving the pointer events of the drag.
        self._rows.remove(row)
        self._rows.insert(index, row)
        self.list_layout.removeWidget(row)
        self.list_layout.insertWidget(index, row)
        self.list_layout.activate()

    def _auto_scroll(self) -> None:
        state = self._reorder
        if state is None:
            return
        viewport = self.scroll.viewport()
        y = viewport.mapFromGlobal(state.pos).y()
        edge = 28
        if y < edge:
            step = -min(14, max(2, (edge - y) // 2))
        elif y > viewport.height() - edge:
            step = min(14, max(2, (y - viewport.height() + edge) // 2))
        else:
            return
        bar = self.scroll.verticalScrollBar()
        before = bar.value()
        bar.setValue(before + step)
        if bar.value() != before:
            self._move_reorder(state.pos)

    def cancel_reorder(self) -> None:
        self._end_reorder(False)

    def _end_reorder(self, dropped: bool) -> None:
        state, self._reorder = self._reorder, None
        if state is None:
            return
        self._scroll_timer.stop()
        QApplication.instance().removeEventFilter(self._escape_filter)
        QApplication.restoreOverrideCursor()
        for widget in (state.ghost, state.slot):
            widget.hide()
            widget.deleteLater()
        row = state.row
        if dropped:
            group = [r for r in self._rows if r.task.done == row.task.done]
            self.db.move_to(row.task.id, group.index(row))
            self.refresh()
        else:
            row.stop_drag()
            self._move_row_widget(row, state.origin)
            if self._refresh_pending:  # the button is still down: rebuild after it is released
                self._refresh_timer.start()
        self._resync_pointer()

    # ------------------------------------------------------ move and resize
    def _forget_press_after_system_drag(self) -> None:
        """The window manager takes over the drag and keeps the button release, so Qt would go on
        treating the pressed widget as grabbing the mouse: no hover/enter events for other widgets
        until the next click. Give Qt the release it never received."""
        handle = self.windowHandle()
        if handle is None:
            return
        global_pos = QCursor.pos()
        local = QPointF(handle.mapFromGlobal(global_pos))
        QApplication.sendEvent(handle, QMouseEvent(QEvent.MouseButtonRelease, local, local, QPointF(global_pos),
                                                   Qt.LeftButton, Qt.NoButton, Qt.NoModifier))

    def begin_resize(self, edges, global_pos: QPoint) -> None:
        handle = self.windowHandle()
        if handle is not None and handle.startSystemResize(Qt.Edges(edges)):
            self._drag_mode = None
            QTimer.singleShot(0, self._forget_press_after_system_drag)
            return
        self._drag_mode = "resize"  # fallback when the platform cannot resize for us
        self._drag_edges = Qt.Edges(edges)
        self._drag_origin = QPoint(global_pos)
        self._drag_geom = QRect(self.geometry())

    def drag_to(self, global_pos: QPoint) -> None:
        if self._drag_mode == "pending-move":
            if (global_pos - self._drag_origin).manhattanLength() < QApplication.startDragDistance():
                return
            handle = self.windowHandle()
            if handle is not None and handle.startSystemMove():
                self._drag_mode = None
                QTimer.singleShot(0, self._forget_press_after_system_drag)
                return
            self._drag_mode = "move"
        delta = global_pos - self._drag_origin
        if self._drag_mode == "move":
            self.move(self._drag_geom.topLeft() + delta)
        elif self._drag_mode == "resize":
            g = QRect(self._drag_geom)
            e = int(self._drag_edges)
            min_w, min_h = self.minimumWidth(), self.minimumHeight()
            if e & int(Qt.LeftEdge):
                g.setLeft(min(g.left() + delta.x(), g.right() - min_w + 1))
            if e & int(Qt.RightEdge):
                g.setRight(max(g.right() + delta.x(), g.left() + min_w - 1))
            if e & int(Qt.TopEdge):
                g.setTop(min(g.top() + delta.y(), g.bottom() - min_h + 1))
            if e & int(Qt.BottomEdge):
                g.setBottom(max(g.bottom() + delta.y(), g.top() + min_h - 1))
            self.setGeometry(g)

    def end_drag(self) -> None:
        self._drag_mode = None

    def mousePressEvent(self, event) -> None:
        if event.button() != Qt.LeftButton:
            super().mousePressEvent(event)
            return
        edges = edges_at(event.pos(), self.width(), self.height())
        if int(edges):
            self.begin_resize(edges, event.globalPos())
        else:  # header, labels and empty space: drag to move the window
            self._drag_mode = "pending-move"
            self._drag_origin = QPoint(event.globalPos())
            self._drag_geom = QRect(self.geometry())
        event.accept()

    def mouseMoveEvent(self, event) -> None:
        if self._drag_mode:
            self.drag_to(event.globalPos())
        elif not event.buttons():
            self.setCursor(cursor_for_edges(edges_at(event.pos(), self.width(), self.height())))
        event.accept()

    def mouseReleaseEvent(self, event) -> None:
        self.end_drag()
        event.accept()

    def eventFilter(self, obj, event) -> bool:
        if event.type() == QEvent.Wheel and event.modifiers() & Qt.ControlModifier:
            self.zoom(1 if event.angleDelta().y() > 0 else -1)
            return True
        return super().eventFilter(obj, event)

    def wheelEvent(self, event) -> None:
        if event.modifiers() & Qt.ControlModifier:
            self.zoom(1 if event.angleDelta().y() > 0 else -1)
            event.accept()
        else:
            super().wheelEvent(event)

    # ------------------------------------------------------- window state
    def _restore_geometry(self) -> None:
        saved = self.db.get_setting("geometry")
        if isinstance(saved, list) and len(saved) == 4:
            rect = QRect(*(int(v) for v in saved))
            if (rect.width() >= self.minimumWidth() and rect.height() >= self.minimumHeight()
                    and QGuiApplication.screenAt(rect.center()) is not None):
                self.setGeometry(rect)
                return
        screen = QGuiApplication.primaryScreen()
        area = screen.availableGeometry() if screen else QRect(0, 0, 1280, 800)
        width, height = 330, 300
        self.setGeometry(area.right() - width - 24, area.top() + 72, width, height)

    def _save_geometry(self) -> None:
        g = self.geometry()
        self.db.set_setting("geometry", [g.x(), g.y(), g.width(), g.height()])

    def moveEvent(self, event) -> None:
        super().moveEvent(event)
        self._geom_timer.start()
        bar = getattr(self, "format_bar", None)
        if bar is not None and bar.isVisible():
            self._bar_timer.start()

    def paintEvent(self, event) -> None:
        """Paint the resize margin so macOS stops passing those clicks to the app behind.

        A translucent window whose margin is fully transparent is click-through on Cocoa:
        the 7px border that drags a resize never sees the press, and the click lands in
        whatever is behind the card. A 1/255 fill is invisible but hit-testable, so only
        the margin ring is painted and the card keeps its rounded, clean edges.
        """
        if IS_MAC:
            painter = QPainter(self)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(0, 0, 0, 1))
            inner = self.rect().adjusted(MARGIN, MARGIN, -MARGIN, -MARGIN)
            for strip in (QRect(0, 0, self.width(), inner.top()),
                          QRect(0, inner.bottom() + 1, self.width(), self.height() - inner.bottom() - 1),
                          QRect(0, inner.top(), inner.left(), inner.height()),
                          QRect(inner.right() + 1, inner.top(), self.width() - inner.right() - 1,
                                inner.height())):
                painter.fillRect(strip, painter.brush())
            painter.end()
        super().paintEvent(event)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._geom_timer.start()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        QTimer.singleShot(200, self._apply_workspace_state)

    def hideEvent(self, event) -> None:
        if self._reorder is not None:
            self.cancel_reorder()
        bar = getattr(self, "format_bar", None)
        if bar is not None:
            bar.dismiss()
        super().hideEvent(event)

    def closeEvent(self, event) -> None:  # Alt+F4
        self._save_geometry()
        event.accept()
        QTimer.singleShot(0, QApplication.quit)

    def bring_to_front(self) -> None:
        self.show()
        self.raise_()
        self.activateWindow()

    def toggle_visible(self) -> None:
        if self.isVisible():
            self.hide()
        else:
            self.bring_to_front()

    def quit_app(self) -> None:
        if self._editing_row is not None:
            self._editing_row.finish_edit(True)
        self._save_geometry()
        if self.tray is not None:
            self.tray.hide()
        QApplication.quit()

    def _setup_tray(self) -> None:
        self._tray_actions = []
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        self.tray = QSystemTrayIcon(QIcon(app_icon_pixmap(64)), self)
        self.tray.setToolTip(APP_NAME)
        self._tray_menu = QMenu()
        for key, slot in (("show_hide", self.toggle_visible), ("new_task", self.focus_input), (None, None),
                          ("quit", self.quit_app)):
            if key is None:
                self._tray_menu.addSeparator()
            else:
                self._tray_actions.append((self._tray_menu.addAction(tr(key), slot), key))
        self.tray.setContextMenu(self._tray_menu)
        self.tray.activated.connect(
            lambda reason: self.toggle_visible() if reason == QSystemTrayIcon.Trigger else None)
        self.tray.show()

    def listen_for_instances(self, key: str) -> None:
        """Starting the app again just brings this window to the front."""
        QLocalServer.removeServer(key)
        server = QLocalServer(self)
        if server.listen(key):
            server.newConnection.connect(self._on_instance_ping)
            self._server = server

    def _on_instance_ping(self) -> None:
        while self._server.hasPendingConnections():
            conn = self._server.nextPendingConnection()
            conn.disconnected.connect(conn.deleteLater)
        self.bring_to_front()


# ------------------------------------------------------------ desktop files
def _xdg_dir(env: str, fallback: str) -> Path:
    return Path(os.environ.get(env) or Path.home() / fallback)


def launcher_path() -> Path:
    return _xdg_dir("XDG_DATA_HOME", ".local/share") / "applications" / f"{APP_ID}.desktop"


def autostart_path() -> Path:
    return _xdg_dir("XDG_CONFIG_HOME", ".config") / "autostart" / f"{APP_ID}.desktop"


def autostart_active() -> bool:
    """Whether the app is set to start at login on this platform."""
    return mac.login_item_enabled() if IS_MAC else autostart_path().exists()


def _desktop_quote(arg: str) -> str:
    """Quote one Exec= argument as required by the freedesktop Desktop Entry spec."""
    arg = arg.replace("%", "%%")
    if re.fullmatch(r"[\w@+=:,./-]+", arg):
        return arg
    escaped = re.sub(r'(["`$\\])', r"\\\1", arg)
    return '"' + escaped.replace("\\", "\\\\") + '"'


def desktop_entry(icon: Path, autostart: bool = False) -> str:
    command = " ".join(_desktop_quote(a) for a in (sys.executable, str(Path(__file__).resolve())))
    lines = [
        "[Desktop Entry]",
        "Type=Application",
        f"Name={APP_NAME}",
        "GenericName=To-do reminder",
        "GenericName[vi]=Nhắc việc",
        "Comment=Always-on-top to-do list that blurs while the pointer is away",
        "Comment[vi]=Danh sách việc luôn nổi trên màn hình, tự làm mờ khi không trỏ chuột",
        f"Exec={command}",
        f"Icon={icon}",
        "Terminal=false",
        "Categories=Utility;",
        "Keywords=todo;task;reminder;nhac viec;",
        "StartupNotify=false",
    ]
    if autostart:
        lines += ["X-GNOME-Autostart-enabled=true", "X-GNOME-Autostart-Delay=3"]
    return "\n".join(lines) + "\n"


def write_desktop_file(path: Path, icon: Path, autostart: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(desktop_entry(icon, autostart), encoding="utf-8")


def ensure_icon() -> Path:
    path = data_dir() / f"{APP_ID}.png"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        app_icon_pixmap(256).save(str(path), "PNG")
    return path


def install(autostart: bool) -> int:
    icon = ensure_icon()
    if IS_MAC:
        bundle = mac.install_launcher(APP_NAME, icon)
        print(tr("installed_launcher", path=bundle))
        if autostart:
            path = mac.set_login_item(True, default_db_path())
            print(tr("installed_autostart", path=path))
        return 0
    write_desktop_file(launcher_path(), icon)
    print(tr("installed_launcher", path=launcher_path()))
    if autostart:
        write_desktop_file(autostart_path(), icon, autostart=True)
        print(tr("installed_autostart", path=autostart_path()))
    return 0


def uninstall() -> int:
    if IS_MAC:
        for path in (mac.uninstall_launcher(APP_NAME), mac.set_login_item(False, default_db_path())):
            if path is not None:
                print(tr("removed", path=path))
        print(tr("data_kept", path=default_db_path()))
        return 0
    for path in (launcher_path(), autostart_path()):
        if path.exists():
            path.unlink()
            print(tr("removed", path=path))
    print(tr("data_kept", path=default_db_path()))
    return 0


def seed_examples(db: Storage) -> None:
    for key in ("example_1", "example_2", "example_3", "example_4"):
        text = tr(key)
        phrase = "thanh định dạng" if _lang == "vi" else "format bar"
        start = text.find(phrase) if key == "example_3" else -1
        db.add_task(text, [(start, start + len(phrase), "bold,bg=y")] if start >= 0 else ())


# ---------------------------------------------------------------------- main
def instance_key(db_path: Path) -> str:
    digest = hashlib.sha1(str(db_path).encode("utf-8")).hexdigest()[:12]
    return f"{APP_ID}-{os.getuid()}-{digest}"


def ping_running_instance(key: str) -> bool:
    sock = QLocalSocket()
    sock.connectToServer(key)
    if not sock.waitForConnected(500):
        return False
    sock.write(b"show")
    sock.waitForBytesWritten(500)
    sock.disconnectFromServer()
    return True


def main(argv=None) -> int:
    set_ui_language("vi" if QLocale.system().name().lower().startswith("vi") else "en")  # CLI messages
    parser = argparse.ArgumentParser(prog=APP_ID, description=tr("cli_desc"))
    parser.add_argument("--db", type=Path, help=tr("cli_db", path=default_db_path()))
    parser.add_argument("--install", action="store_true", help=tr("cli_install"))
    parser.add_argument("--no-autostart", action="store_true", help=tr("cli_no_autostart"))
    parser.add_argument("--uninstall", action="store_true", help=tr("cli_uninstall"))
    args = parser.parse_args(argv)

    if args.install or args.uninstall:
        os.environ["QT_QPA_PLATFORM"] = "offscreen"  # only needed to render the icon
        _app = QGuiApplication(sys.argv[:1])
        return uninstall() if args.uninstall else install(autostart=not args.no_autostart)

    if IS_MAC:
        mac.prepare_app()  # menu-bar app: no Dock tile, before the first window exists
    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    app = QApplication(sys.argv[:1])
    app.setApplicationName(APP_ID)
    app.setApplicationDisplayName(APP_NAME)
    app.setDesktopFileName(APP_ID)
    app.setQuitOnLastWindowClosed(False)
    app.setStyle("Fusion")

    db_path = (args.db or default_db_path()).expanduser().resolve()
    key = instance_key(db_path)
    if ping_running_instance(key):
        return 0

    db = Storage(db_path)
    set_ui_language(db.get_setting("lang", "vi"))
    if db.is_new:
        seed_examples(db)
    window = PeekWindow(db, ensure_icon())
    window.listen_for_instances(key)
    app.aboutToQuit.connect(window._save_geometry)
    window.show()
    signal.signal(signal.SIGINT, signal.SIG_DFL)  # Ctrl+C in a terminal; data is saved on every change
    code = app.exec_()
    db.close()
    return code


if __name__ == "__main__":
    sys.exit(main())
