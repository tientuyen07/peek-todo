import os
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PyQt5.QtCore import QEvent, QPoint, QPointF, Qt, qInstallMessageHandler  # noqa: E402
from PyQt5.QtGui import QKeyEvent, QMouseEvent, QTextCursor, QWindow  # noqa: E402
from PyQt5.QtTest import QTest  # noqa: E402
from PyQt5.QtWidgets import QApplication  # noqa: E402

import peektodo  # noqa: E402
from peektodo_db import Storage  # noqa: E402


def _quiet_offscreen(_mode, _context, message):
    # The offscreen platform cannot do window opacity/raise; that is expected in tests.
    if "This plugin does not support" not in message:
        sys.stderr.write(message + "\n")


qInstallMessageHandler(_quiet_offscreen)


class StorageTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "tasks.db"
        self.db = Storage(self.path)

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def test_done_tasks_go_last_and_tasks_move_within_their_group(self):
        a, _b, c = (self.db.add_task(text).id for text in ("A", "B", "C"))
        self.db.set_done(a, True)
        self.assertEqual([t.text for t in self.db.list_tasks()], ["B", "C", "A"])
        self.assertTrue(self.db.move(c, -1))
        self.assertEqual([t.text for t in self.db.list_tasks()], ["C", "B", "A"])
        self.assertFalse(self.db.move(c, -1))
        self.assertTrue(self.db.move_to(c, 5))  # past the end: last of the open tasks, still above done ones
        self.assertEqual([t.text for t in self.db.list_tasks()], ["B", "C", "A"])
        self.assertEqual(self.db.clear_done(), 1)

    def test_reminder_fires_once_and_data_persists(self):
        task = self.db.add_task("Họp 14:00")
        self.db.set_reminder(task.id, datetime(2026, 1, 1, 14, 0))
        self.assertEqual(self.db.due_reminders(datetime(2026, 1, 1, 13, 59)), [])
        self.assertEqual([t.id for t in self.db.due_reminders(datetime(2026, 1, 1, 14, 0))], [task.id])
        self.db.mark_reminded(task.id)
        self.assertEqual(self.db.due_reminders(datetime(2026, 1, 1, 15, 0)), [])
        self.assertTrue(self.db.get_task(task.id).alerting)

        self.db.set_setting("geometry", [10, 20, 300, 200])
        self.db.close()
        self.db = Storage(self.path)
        self.assertFalse(self.db.is_new)
        self.assertEqual(self.db.get_setting("geometry"), [10, 20, 300, 200])
        self.assertEqual(self.db.get_task(task.id).text, "Họp 14:00")

    def test_highlights_follow_trimmed_text_and_old_database_upgrades(self):
        task = self.db.add_task("  Gọi KH gấp  ", [(6, 8, "r")])  # legacy highlight key
        self.assertEqual((task.text, task.marks), ("Gọi KH gấp", ((4, 6, "bg=r"),)))

        old = Path(self.tmp.name) / "v1.db"
        conn = sqlite3.connect(old)
        conn.executescript(
            "CREATE TABLE tasks (id INTEGER PRIMARY KEY AUTOINCREMENT, text TEXT NOT NULL,"
            " done INTEGER NOT NULL DEFAULT 0, position INTEGER NOT NULL DEFAULT 0, remind_at TEXT,"
            " reminded INTEGER NOT NULL DEFAULT 0, created_at TEXT, done_at TEXT);"
            "CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);"
            "INSERT INTO tasks (text, position) VALUES ('Việc cũ', 1); PRAGMA user_version = 1;")
        conn.close()
        upgraded = Storage(old)
        self.assertFalse(upgraded.is_new)
        self.assertEqual([(t.text, t.marks) for t in upgraded.list_tasks()], [("Việc cũ", ())])
        upgraded.close()


class WindowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Storage(Path(self.tmp.name) / "tasks.db")
        self.window = peektodo.PeekWindow(self.db)
        self.window.show()

    def tearDown(self):
        self.window.hide()
        self.window.deleteLater()
        QTest.qWait(10)
        self.db.close()
        self.tmp.cleanup()

    def test_list_is_blurred_until_pointer_enters(self):
        window = self.window
        window.input.setPlainText("Gọi lại cho khách hàng")
        QTest.keyClick(window.input, Qt.Key_Return)
        self.assertEqual([r.task.text for r in window._rows], ["Gọi lại cho khách hàng"])
        self.assertTrue(window.blur.isEnabled())

        QApplication.sendEvent(window, QEvent(QEvent.Enter))
        QTest.qWait(peektodo.REVEAL_MS + 150)
        self.assertFalse(window.blur.isEnabled())
        self.assertAlmostEqual(window.windowOpacity(), 1.0, places=2)

        QApplication.sendEvent(window, QEvent(QEvent.Leave))
        QTest.qWait(peektodo.BLUR_MS + 150)
        self.assertTrue(window.blur.isEnabled())
        self.assertAlmostEqual(window.blur.blurRadius(), window.blur_level, places=1)

    def test_only_the_hovered_task_is_revealed_in_row_mode(self):
        window = self.window
        for text in ("Một", "Hai"):
            self.db.add_task(text)
        window.set_reveal_mode("row")
        QTest.qWait(100)  # let the rebuilt rows settle
        first, second = window._rows

        # The row reveal is driven by the real pointer position as a safety net, so pin
        # the pointer over the first row: with a stray position a later _sync_row_reveal
        # hides it again and the test flips depending on where the mouse happens to be.
        first_center = first.mapToGlobal(first.rect().center())
        real_cursor = peektodo.QCursor
        peektodo.QCursor = type("FakeCursor", (), {"pos": staticmethod(lambda: first_center)})
        try:
            QApplication.sendEvent(window, QEvent(QEvent.Enter))
            QApplication.sendEvent(first, QEvent(QEvent.Enter))
            QTest.qWait(peektodo.BLUR_MS + 150)
            self.assertFalse(window.blur.isEnabled())  # the list as a whole stays sharp
            self.assertTrue(first.is_revealed())
            self.assertFalse(second.is_revealed())
            self.assertTrue(second._fader.effect.isEnabled())

            far_away = first.mapToGlobal(QPoint(-400, -400))
            peektodo.QCursor = type("FakeCursor", (), {"pos": staticmethod(lambda: far_away)})
            QApplication.sendEvent(first, QEvent(QEvent.Leave))
            QTest.qWait(peektodo.BLUR_MS + 150)
            self.assertFalse(first.is_revealed())
        finally:
            peektodo.QCursor = real_cursor
        self.assertTrue(first._fader.effect.isEnabled())
        self.assertEqual(self.db.get_setting("reveal_mode"), "row")

    def test_hover_still_works_after_the_window_manager_drags_the_window(self):
        window = self.window
        for text in ("Một", "Hai"):
            self.db.add_task(text)
        window.set_reveal_mode("row")
        QTest.qWait(100)
        handle = window.windowHandle()

        def send(kind, widget, buttons, offset=QPoint(0, 0)):
            local = QPointF(widget.mapTo(window, widget.rect().center()) + offset)
            QApplication.sendEvent(handle, QMouseEvent(kind, local, local, QPointF(window.mapToGlobal(local.toPoint())),
                                                       Qt.LeftButton if kind != QEvent.MouseMove else Qt.NoButton,
                                                       buttons, Qt.NoModifier))

        # Drag the window by its title; the window manager then owns the drag and the release.
        original = QWindow.startSystemMove
        QWindow.startSystemMove = lambda _self: True
        try:
            send(QEvent.MouseButtonPress, window.title, Qt.LeftButton)
            send(QEvent.MouseMove, window.title, Qt.LeftButton, QPoint(30, 0))
            QTest.qWait(50)
        finally:
            QWindow.startSystemMove = original
        second = window._rows[1]
        send(QEvent.MouseMove, second, Qt.NoButton)
        QTest.qWait(peektodo.REVEAL_MS + 150)
        self.assertTrue(second.is_revealed())

        # Safety net: even if Qt misses the enter event, the polled pointer position reveals the task.
        first = window._rows[0]
        first_center = first.mapToGlobal(first.rect().center())
        window._pointer_inside = False
        real_cursor = peektodo.QCursor
        peektodo.QCursor = type("FakeCursor", (), {"pos": staticmethod(lambda: QPoint(first_center))})
        try:
            window._poll_pointer()
        finally:
            peektodo.QCursor = real_cursor
        QTest.qWait(peektodo.REVEAL_MS + 150)
        self.assertTrue(first.is_revealed())
        self.assertFalse(second.is_revealed())

    def test_drag_a_task_to_a_new_place_and_cancel_with_escape(self):
        window = self.window
        for text in ("Một", "Hai", "Ba"):
            self.db.add_task(text)
        window.refresh()
        QTest.qWait(50)
        handle = window.windowHandle()

        def send(kind, pos, buttons):
            local = QPointF(pos)
            QApplication.sendEvent(handle, QMouseEvent(kind, local, local, QPointF(window.mapToGlobal(pos)),
                                                       Qt.NoButton if kind == QEvent.MouseMove else Qt.LeftButton,
                                                       buttons, Qt.NoModifier))

        def drag(row, dy):
            start = row.mapTo(window, row.rect().center())
            send(QEvent.MouseButtonPress, start, Qt.LeftButton)
            for step in range(1, 11):  # small steps, like a real drag
                send(QEvent.MouseMove, start + QPoint(0, dy * step // 10), Qt.LeftButton)
            return start + QPoint(0, dy)

        def texts():
            return [t.text for t in self.db.list_tasks()]

        first, _second, third = window._rows
        end = drag(first, third.mapTo(window, third.rect().center()).y() + 6
                   - first.mapTo(window, first.rect().center()).y())
        self.assertEqual(texts(), ["Một", "Hai", "Ba"])  # nothing is saved before the drop
        self.assertEqual([r.task.text for r in window._rows], ["Hai", "Ba", "Một"])  # others made room
        send(QEvent.MouseButtonRelease, end, Qt.NoButton)
        self.assertEqual(texts(), ["Hai", "Ba", "Một"])
        self.assertIsNone(QApplication.overrideCursor())

        QTest.qWait(50)
        first, second, _third = window._rows
        end = drag(first, second.height() * 2)
        QApplication.sendEvent(window, QKeyEvent(QEvent.KeyPress, Qt.Key_Escape, Qt.NoModifier))
        self.assertEqual([r.task.text for r in window._rows], ["Hai", "Ba", "Một"])
        send(QEvent.MouseButtonRelease, end, Qt.NoButton)
        self.assertEqual(texts(), ["Hai", "Ba", "Một"])
        self.assertIsNone(window._reorder)
        self.assertIsNone(QApplication.overrideCursor())

    def test_formatting_survives_right_click_and_click_elsewhere_saves(self):
        window = self.window
        task = self.db.add_task("Review patch trước 15h")
        window.refresh()
        row = window._row(task.id)
        row.start_edit()
        editor = row.editor
        cursor = editor.textCursor()
        cursor.setPosition(0)
        cursor.movePosition(QTextCursor.EndOfWord, QTextCursor.KeepAnchor)
        editor.setTextCursor(cursor)

        # The editor ignores right presses, so they bubble up to the row: editing must go on.
        QTest.mousePress(editor.viewport(), Qt.RightButton)
        QTest.mouseRelease(editor.viewport(), Qt.RightButton)
        self.assertIs(window._editing_row, row)

        QTest.qWait(200)
        self.assertTrue(window.format_bar.isVisible())
        QTest.mouseClick(window.format_bar.flag_buttons["bold"], Qt.LeftButton)
        QTest.keyClick(editor, Qt.Key_H, Qt.ControlModifier)
        self.assertIs(window._editing_row, row)

        QTest.mouseClick(window.title, Qt.LeftButton)  # header does not take focus
        self.assertIsNone(window._editing_row)
        self.assertFalse(window.format_bar.isVisible())
        self.assertEqual(self.db.get_task(task.id).marks, ((0, 6, "bold,bg=y"),))

        QApplication.sendEvent(window, QEvent(QEvent.Leave))
        QTest.qWait(peektodo.BLUR_MS + 150)
        self.assertTrue(window.blur.isEnabled())


class ShortcutLabelTest(unittest.TestCase):
    def test_key_labels_use_the_native_spelling(self):
        """Menu text must teach the shortcut the user actually has (⌘B, not Ctrl+B)."""
        for sequence in ("Ctrl+N", "Ctrl+B", "Ctrl+Shift+S", "Ctrl++"):
            label = peektodo.key_label(sequence)
            self.assertTrue(label)
            self.assertNotIn("+", label.rstrip("+"))
        self.assertIn("B", peektodo.key_label("Ctrl+B"))

    def test_translated_strings_carry_platform_shortcuts(self):
        for lang in ("vi", "en"):
            peektodo.set_ui_language(lang)
            self.assertNotIn("{", peektodo.tr("fmt_bold"))
            self.assertNotIn("{", peektodo.tr("font_menu"))
            self.assertIn(peektodo.key_label("Ctrl+B"), peektodo.tr("fmt_bold"))
        peektodo.set_ui_language("vi")


class MacBackendTest(unittest.TestCase):
    """The Cocoa layer must be inert off Cocoa, and its files well-formed."""

    def test_no_cocoa_calls_when_the_platform_is_not_cocoa(self):
        from PyQt5.QtGui import QGuiApplication
        if QGuiApplication.platformName() == "cocoa":
            self.skipTest("a real Cocoa session is exercised on macOS by hand")
        self.assertFalse(peektodo.mac._is_cocoa())
        self.assertIsNone(peektodo.mac._ns_window(self.window_handle()))

    def window_handle(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        return peektodo.PeekWindow.__new__(peektodo.PeekWindow)  # no native handle at all

    def test_login_item_round_trip_keeps_the_data_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            agent = peektodo.mac._launch_agent(Path(tmp) / "peektodo.db")
            self.assertTrue(agent["RunAtLoad"])
            self.assertIn("--db", agent["ProgramArguments"])
            self.assertEqual(agent["LimitLoadToSessionType"], "Aqua")

    def test_notification_text_is_apple_script_escaped(self):
        # A task may contain a quote or a backslash; unescaped it breaks the script and
        # the reminder is silently lost.
        self.assertEqual(peektodo.mac._applescript_quote('Có "ngoặc"'), 'Có \\"ngoặc\\"')
        self.assertEqual(peektodo.mac._applescript_quote("C:\\path"), "C:\\\\path")


class PointerPollTest(unittest.TestCase):
    """Hover must keep working while another app has focus; that only happens if the
    pointer poll runs off X11 too (a non-active macOS window gets no enter event)."""

    def _with_platform(self, name, session=None):
        from PyQt5.QtGui import QGuiApplication
        original_platform = QGuiApplication.platformName
        original_session = os.environ.get("XDG_SESSION_TYPE")
        QGuiApplication.platformName = staticmethod(lambda: name)
        if session is None:
            os.environ.pop("XDG_SESSION_TYPE", None)
        else:
            os.environ["XDG_SESSION_TYPE"] = session
        try:
            return peektodo.pointer_poll_supported()
        finally:
            QGuiApplication.platformName = original_platform
            if original_session is None:
                os.environ.pop("XDG_SESSION_TYPE", None)
            else:
                os.environ["XDG_SESSION_TYPE"] = original_session

    def test_cocoa_polls_the_pointer(self):
        self.assertTrue(self._with_platform("cocoa"))

    def test_x11_polls_the_pointer(self):
        self.assertTrue(self._with_platform("xcb", "x11"))

    def test_wayland_and_offscreen_do_not(self):
        self.assertFalse(self._with_platform("xcb", "wayland"))
        self.assertFalse(self._with_platform("offscreen"))


class MarginHitTestTest(unittest.TestCase):
    """The 7px resize border must stay hit-testable on Cocoa.

    A translucent window whose margin is fully transparent is click-through on macOS:
    pressing the border activates the app behind the card and a border drag never
    resizes. Painting the ring at alpha 1 keeps it invisible but clickable.
    """

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _margin_alphas(self, is_mac):
        tmp = tempfile.TemporaryDirectory()
        db = Storage(Path(tmp.name) / "tasks.db")
        original = peektodo.IS_MAC
        peektodo.IS_MAC = is_mac
        window = peektodo.PeekWindow(db)
        window.resize(330, 300)
        window.show()
        self.app.processEvents()
        try:
            image = window.grab().toImage()
            margin = peektodo.MARGIN
            return {
                "left": image.pixelColor(2, image.height() // 2).alpha(),
                "right": image.pixelColor(image.width() - 3, image.height() // 2).alpha(),
                "top": image.pixelColor(image.width() // 2, 2).alpha(),
                "bottom": image.pixelColor(image.width() // 2, image.height() - 3).alpha(),
            }, image.pixelColor(margin + 10, margin + 10).alpha()
        finally:
            peektodo.IS_MAC = original
            window.hide()
            window.deleteLater()
            QTest.qWait(10)
            db.close()
            tmp.cleanup()

    def test_macos_margin_is_painted_almost_transparent(self):
        alphas, inside = self._margin_alphas(True)
        self.assertEqual(set(alphas.values()), {1})
        self.assertGreater(inside, 200)

    def test_linux_margin_stays_fully_transparent(self):
        alphas, _inside = self._margin_alphas(False)
        self.assertEqual(set(alphas.values()), {0})


if __name__ == "__main__":
    unittest.main()
