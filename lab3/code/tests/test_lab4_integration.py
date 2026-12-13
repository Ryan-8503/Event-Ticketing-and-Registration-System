"""Exercise real SQLite transitions across project modules."""

import csv
import io
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from campus.accounts import Accounts
from campus.attendance import Attendance
from campus.console import Console
from campus.db import Database
from campus.demo import DEMO_PASSWORD, DemoClock, seed
from campus.events import Events
from campus.insights import Insights
from campus.registration import Registrations


class Lab4Integration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        directory = TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        template = Database(
            Path(directory.name) / "template.sqlite3", DemoClock(1_800_000_000)
        )
        template.initialize()
        cls.sample = seed(template)
        cls.template = template

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.clock = DemoClock(1_800_000_000)
        self.db = Database(
            self.template.backup(self.root / "trial.sqlite3"), self.clock
        )
        self.accounts = Accounts(self.db)
        self.reg = Registrations(self.db)
        self.organizer = self.accounts.login("organizer", DEMO_PASSWORD)
        self.alice = self.accounts.login("alice", DEMO_PASSWORD)
        self.bob = self.accounts.login("bob", DEMO_PASSWORD)
        self.carol = self.accounts.login("carol", DEMO_PASSWORD)

    def test_published_activity_to_roster(self):
        """Accounts → Events → Registrations → Attendance → Insights."""
        event_id, pool_id = self.sample.event_id, self.sample.pool_id
        approved = Events(self.db).details(self.alice, event_id)["event"]
        self.assertEqual((approved["state"], approved["version"]), ("published", 1))
        signup = self.reg.apply(self.alice, pool_id, 1, "alice-first")
        retry = self.reg.apply(self.alice, pool_id, 1, "alice-first")
        self.assertEqual((signup.state, retry.id), ("registered", signup.id))
        wait = self.reg.apply(self.bob, pool_id, 1, "bob-first")
        self.assertEqual(self.reg.join_waitlist(self.bob, wait.id).state, "waiting")
        self.reg.cancel(self.alice, signup.id)
        self.assertEqual(self.reg.confirm(self.bob, wait.id).state, "registered")
        token = self.reg.credential(self.bob, wait.id)["token"]
        self.clock.value = self.sample.starts
        checkins = Attendance(self.db)
        checker = self.accounts.login("checker", DEMO_PASSWORD)
        self.assertEqual(checkins.check(checker, pool_id, token)["result"], "accepted")
        self.assertEqual(checkins.check(checker, pool_id, token)["result"], "duplicate")
        insights = Insights(self.db)
        summary = insights.summary(self.organizer, event_id)["totals"]
        self.assertEqual((summary["registered"], summary["arrived"]), (1, 1))
        path = self.root / "roster.csv"
        self.assertEqual(insights.export(self.organizer, event_id, path), 1)
        with path.open(encoding="utf-8-sig", newline="") as handle:
            roster = list(csv.DictReader(handle))
        self.assertEqual([entry["学号"] for entry in roster], [self.bob.student_no])

    def test_fifo_with_equal_queue_timestamps(self):
        pool_id = self.sample.pool_id
        first = self.reg.apply(self.alice, pool_id, 1, "first")
        bob = self.reg.apply(self.bob, pool_id, 1, "second")
        carol = self.reg.apply(self.carol, pool_id, 1, "third")
        self.reg.join_waitlist(self.carol, carol.id)
        self.reg.join_waitlist(self.bob, bob.id)
        ids = [r["id"] for r in self.reg.queue(self.organizer, pool_id)["queue"]]
        self.assertEqual(ids, [carol.id, bob.id])
        self.reg.cancel(self.alice, first.id)
        entries = self.reg.queue(self.organizer, pool_id)["queue"]
        self.assertEqual(
            [(r["id"], r["state"]) for r in entries],
            [(carol.id, "offered"), (bob.id, "waiting")],
        )

    def test_seat_freed_before_candidate_joins(self):
        pool_id = self.sample.pool_id
        booked = self.reg.apply(self.alice, pool_id, 1, "first")
        potential = self.reg.apply(self.bob, pool_id, 1, "second")
        self.assertEqual(potential.state, "applying")
        self.reg.cancel(self.alice, booked.id)
        self.assertEqual(
            self.reg.join_waitlist(self.bob, potential.id).state, "offered"
        )
        self.assertEqual(self.reg.queue(self.organizer, pool_id)["held"], 1)
        self.assertEqual(self.reg.confirm(self.bob, potential.id).state, "registered")


class ConsoleInputTest(unittest.TestCase):
    def test_end_of_input_at_login_exits_without_traceback(self):
        shell = Console(None)
        messages = io.StringIO()
        with (
            patch("builtins.input", side_effect=["login example"]),
            patch("campus.console.getpass", side_effect=EOFError),
            redirect_stdout(messages),
        ):
            shell.run()
        self.assertIsNone(shell.actor)
        self.assertIn("输入结束，已退出。", messages.getvalue())
