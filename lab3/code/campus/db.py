"""Connection lifetime, SQLite transactions, audit and shared read queries."""

import sqlite3
from contextlib import closing, contextmanager
from importlib.resources import files
from pathlib import Path

from .domain import RuleError, unix_now

POOL_QUERY = """
    SELECT p.id, p.capacity, p.category_id, p.session_id,
           c.label AS signup_category, s.event_id, s.label AS session_label,
           s.starts, s.ends, s.signup_end, s.cancel_end, s.offer_end,
           e.title, e.state AS event_state, e.version, e.organizer_id
    FROM pools p
    JOIN sessions s ON s.id = p.session_id
    JOIN categories c ON c.id = p.category_id
    JOIN events e ON e.id = s.event_id
"""


class Database:
    def __init__(self, path, clock=unix_now):
        self.path = Path(path)
        self.clock = clock

    def connect(self):
        con = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys = ON")
        return con

    def initialize(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        schema = files("campus").joinpath("schema.sql").read_text(encoding="utf-8")
        with closing(self.connect()) as con:
            con.execute("PRAGMA journal_mode = WAL")
            con.executescript("BEGIN IMMEDIATE;\n" + schema + "\nCOMMIT;")

    @contextmanager
    def transaction(self, *, write=False):
        with closing(self.connect()) as con:
            con.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            try:
                yield con
            except BaseException:
                con.rollback()
                raise
            else:
                con.commit()

    @contextmanager
    def logged_write(self, actor, action, *, event_id=None, object_id=None):
        """Roll back rejected changes before persisting their audit result."""
        try:
            with self.transaction(write=True) as con:
                yield con
        except RuleError as error:
            with self.transaction(write=True) as con:
                known = event_id
                if (
                    known is not None
                    and not con.execute(
                        "SELECT 1 FROM events WHERE id=?", (known,)
                    ).fetchone()
                ):
                    known = None
                audit(
                    con,
                    actor,
                    self.clock(),
                    action,
                    event_id=known,
                    object_id=object_id,
                    details=str(error),
                    result="rejected",
                )
            raise

    def backup(self, destination):
        """Write an SQLite-consistent snapshot into a new file."""
        path = Path(destination)
        with path.open("xb"):
            pass
        try:
            with closing(self.connect()) as source:
                with closing(sqlite3.connect(path)) as target:
                    source.backup(target)
        except Exception:
            path.unlink()
            raise
        return path


def one(con, sql, values, message):
    row = con.execute(sql, values).fetchone()
    if row is None:
        raise RuleError(message)
    return row


def rows(con, sql, values=()):
    return [dict(row) for row in con.execute(sql, values)]


def event(con, event_id):
    return one(con, "SELECT * FROM events WHERE id = ?", (event_id,), "活动不存在")


def pool(con, pool_id):
    return one(con, POOL_QUERY + " WHERE p.id = ?", (pool_id,), "名额池不存在")


def registration(con, registration_id):
    return one(
        con,
        "SELECT * FROM registrations WHERE id = ?",
        (registration_id,),
        "报名记录不存在",
    )


def quota(con, pool_id):
    counts = con.execute(
        """SELECT state, COUNT(*) AS total FROM registrations
           WHERE pool_id = ? GROUP BY state""",
        (pool_id,),
    )
    by_state = {row["state"]: row["total"] for row in counts}
    return by_state.get("registered", 0), by_state.get("offered", 0)


def audit(
    con, actor, now, action, *, event_id=None, object_id=None, details="", result="ok"
):
    con.execute(
        """INSERT INTO audit(user_id,event_id,action,object_id,details,
                             result,created_at) VALUES(?,?,?,?,?,?,?)""",
        (
            actor.id if actor else None,
            event_id,
            action,
            object_id,
            details,
            result,
            now,
        ),
    )


def notify(con, user_id, now, content):
    con.execute(
        """INSERT INTO notifications(user_id,created_at,content)
           VALUES(?,?,?)""",
        (user_id, now, content),
    )
