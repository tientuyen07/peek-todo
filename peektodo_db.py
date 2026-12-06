"""SQLite storage for PeekTodo: tasks and settings."""
from __future__ import annotations

import json
import os
import sqlite3
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, List, Optional, Tuple

SCHEMA_VERSION = 2
TIME_FMT = "%Y-%m-%d %H:%M:%S"

# Formatted ranges of a task text: (start, end, style), end exclusive, sorted, not overlapping.
# A style is a canonical string such as "bold,italic,fg=r,bg=y".
Marks = Tuple[Tuple[int, int, str], ...]
STYLE_FLAGS = ("bold", "italic", "underline", "strike")
STYLE_COLORS = ("fg", "bg")


def parse_style(style) -> dict:
    attrs: dict = {}
    for token in str(style or "").split(","):
        token = token.strip()
        if not token:
            continue
        if "=" in token:
            key, value = token.split("=", 1)
            if key in STYLE_COLORS and value:
                attrs[key] = value
        elif token in STYLE_FLAGS:
            attrs[token] = True
        else:  # older versions stored only a bare highlight colour key
            attrs["bg"] = token
    return attrs


def format_style(attrs: dict) -> str:
    tokens = [flag for flag in STYLE_FLAGS if attrs.get(flag)]
    tokens += [f"{key}={attrs[key]}" for key in STYLE_COLORS if attrs.get(key)]
    return ",".join(tokens)


def data_dir() -> Path:
    base = os.environ.get("XDG_DATA_HOME")
    if not base:  # macOS has no XDG_DATA_HOME; use the platform's app-support directory
        if sys.platform == "darwin":
            base = os.path.join(os.path.expanduser("~"), "Library", "Application Support")
        else:
            base = os.path.join(os.path.expanduser("~"), ".local", "share")
    return Path(base) / "peektodo"


def default_db_path() -> Path:
    return data_dir() / "peektodo.db"


def _to_text(value: Optional[datetime]) -> Optional[str]:
    return value.strftime(TIME_FMT) if value else None


def _from_text(value: Optional[str]) -> Optional[datetime]:
    return datetime.strptime(value, TIME_FMT) if value else None


def normalize_marks(text: str, marks: Optional[Iterable]) -> Marks:
    """Clip ranges to the text, drop unstyled ones and merge touching ranges of the same style."""
    cleaned = []
    for item in marks or ():
        try:
            start, end, style = int(item[0]), int(item[1]), format_style(parse_style(item[2]))
        except (TypeError, ValueError, IndexError):
            continue
        start, end = max(0, start), min(len(text), end)
        if start < end and style:
            cleaned.append([start, end, style])
    cleaned.sort()
    merged: List[list] = []
    for start, end, key in cleaned:
        if merged and start <= merged[-1][1]:
            if key == merged[-1][2]:
                merged[-1][1] = max(merged[-1][1], end)
                continue
            start = merged[-1][1]
            if start >= end:
                continue
        merged.append([start, end, key])
    return tuple((s, e, k) for s, e, k in merged)


def clean_text(text: str, marks: Optional[Iterable] = ()) -> Tuple[str, Marks]:
    """Strip surrounding whitespace and shift the highlighted ranges accordingly."""
    lead = len(text) - len(text.lstrip())
    stripped = text.strip()
    shifted = [(m[0] - lead, m[1] - lead, m[2]) for m in marks or ()]
    return stripped, normalize_marks(stripped, shifted)


@dataclass(frozen=True)
class Task:
    id: int
    text: str
    done: bool
    position: int
    remind_at: Optional[datetime]
    reminded: bool
    marks: Marks = ()

    @property
    def alerting(self) -> bool:
        """The reminder has fired and the task is still open."""
        return self.reminded and not self.done


class Storage:
    def __init__(self, path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.path))
        self.conn.row_factory = sqlite3.Row
        self.is_new = self._migrate()

    def _migrate(self) -> bool:
        version = self.conn.execute("PRAGMA user_version").fetchone()[0]
        if version < 1:
            self.conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS tasks (
                    id         INTEGER PRIMARY KEY AUTOINCREMENT,
                    text       TEXT    NOT NULL,
                    done       INTEGER NOT NULL DEFAULT 0,
                    position   INTEGER NOT NULL DEFAULT 0,
                    remind_at  TEXT,
                    reminded   INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
                    done_at    TEXT
                );
                CREATE TABLE IF NOT EXISTS settings (
                    key   TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                """
            )
        if version < 2:
            self.conn.executescript("ALTER TABLE tasks ADD COLUMN marks TEXT NOT NULL DEFAULT '[]';")
        if version < SCHEMA_VERSION:
            self.conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        return version == 0

    def close(self) -> None:
        self.conn.close()

    # ----------------------------------------------------------------- tasks
    @staticmethod
    def _task(row: sqlite3.Row) -> Task:
        try:
            marks = normalize_marks(row["text"], json.loads(row["marks"] or "[]"))
        except ValueError:
            marks = ()
        return Task(row["id"], row["text"], bool(row["done"]), row["position"],
                    _from_text(row["remind_at"]), bool(row["reminded"]), marks)

    def list_tasks(self) -> List[Task]:
        """Open tasks first (in user order), then finished ones."""
        rows = self.conn.execute("SELECT * FROM tasks ORDER BY done, position, id")
        return [self._task(r) for r in rows]

    def get_task(self, task_id: int) -> Optional[Task]:
        row = self.conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        return self._task(row) if row else None

    def add_task(self, text: str, marks: Iterable = ()) -> Task:
        text, marks = clean_text(text, marks)
        if not text:
            raise ValueError("task text is empty")
        with self.conn:
            cur = self.conn.execute(
                "INSERT INTO tasks (text, marks, position) "
                "VALUES (?, ?, (SELECT COALESCE(MAX(position), 0) + 1 FROM tasks))",
                (text, json.dumps(marks)),
            )
        return self.get_task(cur.lastrowid)

    def update_text(self, task_id: int, text: str, marks: Iterable = ()) -> None:
        text, marks = clean_text(text, marks)
        if text:
            with self.conn:
                self.conn.execute("UPDATE tasks SET text = ?, marks = ? WHERE id = ?",
                                  (text, json.dumps(marks), task_id))

    def set_done(self, task_id: int, done: bool) -> None:
        with self.conn:
            self.conn.execute(
                "UPDATE tasks SET done = ?, done_at = ? WHERE id = ?",
                (int(done), _to_text(datetime.now()) if done else None, task_id),
            )

    def delete_task(self, task_id: int) -> None:
        with self.conn:
            self.conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))

    def clear_done(self) -> int:
        with self.conn:
            return self.conn.execute("DELETE FROM tasks WHERE done = 1").rowcount

    def _group(self, done: bool) -> List[sqlite3.Row]:
        return self.conn.execute("SELECT id, position FROM tasks WHERE done = ? ORDER BY position, id",
                                 (int(done),)).fetchall()

    def move(self, task_id: int, step: int) -> bool:
        """Move a task within its group (open or finished tasks); step < 0 moves it up."""
        task = self.get_task(task_id)
        if task is None or step == 0:
            return False
        ids = [r["id"] for r in self._group(task.done)]
        return self.move_to(task_id, ids.index(task_id) + step)

    def move_to(self, task_id: int, index: int) -> bool:
        """Put a task at `index` among the tasks of its group (open or finished tasks)."""
        task = self.get_task(task_id)
        if task is None:
            return False
        rows = self._group(task.done)
        ids = [r["id"] for r in rows]
        old, new = ids.index(task_id), max(0, min(index, len(ids) - 1))
        if old == new:
            return False
        ids.insert(new, ids.pop(old))
        positions: List[int] = []
        for r in rows:  # reuse the group's position values, made strictly increasing
            positions.append(r["position"] if not positions or r["position"] > positions[-1] else positions[-1] + 1)
        with self.conn:
            self.conn.executemany("UPDATE tasks SET position = ? WHERE id = ?", zip(positions, ids))
        return True

    # ------------------------------------------------------------- reminders
    def set_reminder(self, task_id: int, when: Optional[datetime]) -> None:
        with self.conn:
            self.conn.execute("UPDATE tasks SET remind_at = ?, reminded = 0 WHERE id = ?",
                              (_to_text(when), task_id))

    def due_reminders(self, now: datetime) -> List[Task]:
        rows = self.conn.execute(
            "SELECT * FROM tasks WHERE done = 0 AND reminded = 0 AND remind_at IS NOT NULL "
            "AND remind_at <= ? ORDER BY remind_at",
            (_to_text(now),),
        )
        return [self._task(r) for r in rows]

    def mark_reminded(self, task_id: int) -> None:
        with self.conn:
            self.conn.execute("UPDATE tasks SET reminded = 1 WHERE id = ?", (task_id,))

    # -------------------------------------------------------------- settings
    def get_setting(self, key: str, default: Any = None) -> Any:
        row = self.conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        if row is None:
            return default
        try:
            return json.loads(row[0])
        except ValueError:
            return default

    def set_setting(self, key: str, value: Any) -> None:
        with self.conn:
            self.conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
                              (key, json.dumps(value)))
