"""Integration tests using isolated SQLite databases and an adjustable clock."""

import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier

from campus.accounts import Accounts
from campus.attendance import Attendance
from campus.db import Database
from campus.demo import DEMO_PASSWORD, DemoClock, seed
from campus.discipline import Discipline
from campus.domain import EventState, ReviewKind, RuleError
from campus.events import Events
from campus.insights import Insights
from campus.registration import Registrations


class Workflows(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        directory = TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        cls.template = Database(
            Path(directory.name) / "template.sqlite3", DemoClock(1_800_000_000)
        )
        cls.template.initialize()
        cls.example = seed(cls.template)
        accounts = Accounts(cls.template)
        cls.actors = {
            name: accounts.login(name, DEMO_PASSWORD)
            for name in (
                "admin",
                "reviewer",
                "organizer",
                "checker",
                "alice",
                "bob",
                "carol",
            )
        }

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.work = Path(directory.name)
        self.clock = DemoClock(1_800_000_000)
        path = self.template.backup(self.work / "test.sqlite3")
        self.db = Database(path, self.clock)
        self.events = Events(self.db)
        self.reg = Registrations(self.db)
        self.attendance = Attendance(self.db)
        self.insights = Insights(self.db)
        self.discipline = Discipline(self.db)
        self.accounts = Accounts(self.db)
        self.event = self.example.event_id
        self.pool = self.example.pool_id
        self.volunteer = self.example.standby_id

    def signup(self, who, key=None, *, pool=None, version=1):
        return self.reg.apply(self.actors[who], pool or self.pool, version, key or who)

    def approve(self, review):
        self.events.decide(self.actors["reviewer"], review, True)
        self.events.decide(self.actors["admin"], review, True)

    def change_review(self, kind, **options):
        return self.events.submit(self.actors["organizer"], self.event, kind, **options)

    def cutoff(self, key):
        snapshot = self.events.details(self.actors["organizer"], self.event)
        return snapshot["sessions"][0][key]

    def test_search_finds_published_event_and_supports_filters(self):
        upcoming = self.events.search(
            self.actors["alice"],
            text="摄影",
            kind="inside",
            start=self.example.starts,
            end=self.example.starts,
        )
        self.assertEqual([row["id"] for row in upcoming], [self.event])
        self.assertEqual(self.events.search(self.actors["alice"], kind="outside"), [])

    def test_second_reviewer_cannot_skip_first_stage(self):
        review = self.change_review(ReviewKind.UPDATE, title="新的标题")
        with self.assertRaisesRegex(RuleError, "处理阶段"):
            self.events.decide(self.actors["admin"], review, True)
        self.assertEqual(
            self.events.review_detail(self.actors["admin"], review)["decisions"], []
        )
        self.assertEqual(
            self.insights.logs(self.actors["admin"], action="review_rejected")[0][
                "result"
            ],
            "rejected",
        )
        self.approve(review)
        detail = self.events.details(self.actors["alice"], self.event)["event"]
        self.assertEqual((detail["version"], detail["title"]), (2, "新的标题"))

    def test_update_pauses_signup_and_rejects_stale_version_on_release(self):
        review = self.change_review(ReviewKind.UPDATE, location="新活动地点")
        paused = self.signup("alice", "paused")
        self.assertEqual(paused.state, "failed")
        self.assertIn("暂停", paused.message)
        self.approve(review)
        stale = self.signup("alice", "stale")
        self.assertIn("版本", stale.message)
        self.assertEqual(self.signup("alice", "new", version=2).state, "registered")

    def test_rejected_review_restores_previous_version(self):
        review = self.change_review(ReviewKind.UPDATE, title="申请中的标题")
        self.events.decide(self.actors["reviewer"], review, False, "资料有误")
        old = self.events.details(self.actors["alice"], self.event)["event"]
        self.assertEqual(old["state"], EventState.PUBLISHED)
        self.assertEqual(old["version"], 1)
        self.assertNotEqual(old["title"], "申请中的标题")

    def test_duplicate_keys_and_second_click_do_not_reallocate(self):
        first = self.signup("alice")
        repeated = self.signup("alice")
        second_click = self.signup("alice", "another-click")
        self.assertEqual({first.id, repeated.id, second_click.id}, {first.id})
        self.assertEqual(first.state, "registered")
        with self.assertRaisesRegex(RuleError, "不同"):
            self.signup("alice", pool=self.volunteer)
        self.assertEqual(len(self.reg.mine(self.actors["alice"])), 1)

    def test_parallel_last_seat_never_oversells(self):
        gate = Barrier(2)

        def attempt(name):
            gate.wait(timeout=5)
            return self.signup(name)

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(attempt, ["alice", "bob"]))
        self.assertCountEqual(
            [result.state for result in results], ["registered", "applying"]
        )
        counts = self.reg.queue(self.actors["organizer"], self.pool)
        self.assertEqual((counts["occupied"], counts["available"]), (1, 0))

    def test_waitlist_is_opt_in_and_fifo_with_held_quota(self):
        alice, bob, carol = (
            self.signup(person) for person in ("alice", "bob", "carol")
        )
        self.assertEqual((bob.state, carol.state), ("applying", "applying"))
        self.assertEqual(
            self.reg.queue(self.actors["organizer"], self.pool)["queue"], []
        )
        self.reg.join_waitlist(self.actors["carol"], carol.id)
        self.clock.value += 1
        self.reg.join_waitlist(self.actors["bob"], bob.id)
        self.reg.cancel(self.actors["alice"], alice.id)
        before = self.reg.queue(self.actors["organizer"], self.pool)
        self.assertEqual(
            [(x["id"], x["state"]) for x in before["queue"]],
            [(carol.id, "offered"), (bob.id, "waiting")],
        )
        self.assertEqual(
            (before["occupied"], before["held"], before["available"]), (0, 1, 0)
        )
        self.assertEqual(
            self.reg.confirm(self.actors["carol"], carol.id).state, "registered"
        )
        after = self.reg.queue(self.actors["organizer"], self.pool)
        self.assertEqual(
            (after["occupied"], after["held"], after["available"]), (1, 0, 0)
        )

    def test_expiration_releases_seat_and_organizer_can_dispatch_next(self):
        first, second, third = (
            self.signup(person) for person in ("alice", "bob", "carol")
        )
        self.reg.join_waitlist(self.actors["bob"], second.id)
        self.reg.join_waitlist(self.actors["carol"], third.id)
        self.reg.cancel(self.actors["alice"], first.id)
        self.clock.value += 1800
        self.assertEqual(
            self.reg.confirm(self.actors["bob"], second.id).state, "cancelled"
        )
        result = self.reg.dispatch(self.actors["organizer"], self.pool)
        self.assertEqual(result["offered"], 1)
        self.assertEqual(
            self.reg.confirm(self.actors["carol"], third.id).state, "registered"
        )

    def test_signup_cutoff_is_checked_on_server(self):
        self.clock.value = self.cutoff("signup_end")
        result = self.signup("alice")
        self.assertEqual(
            (result.state, result.message), ("failed", "活动已截止，报名失败")
        )

    def test_categories_and_roles_are_checked(self):
        first = self.signup("alice")
        collision = self.signup("alice", "conflict", pool=self.volunteer)
        self.assertEqual(collision.state, "failed")
        self.assertIn("互斥", collision.message)
        with self.assertRaisesRegex(RuleError, "自己的"):
            self.reg.cancel(self.actors["bob"], first.id)
        with self.assertRaisesRegex(RuleError, "无权"):
            self.insights.logs(self.actors["alice"])

    def test_cancellation_pauses_checkin_then_revokes_credential_and_queue(self):
        first, second = self.signup("alice"), self.signup("bob")
        self.reg.join_waitlist(self.actors["bob"], second.id)
        token = self.reg.credential(self.actors["alice"], first.id)["token"]
        review = self.change_review(ReviewKind.CANCEL)
        self.assertIn("暂停", self.signup("carol", pool=self.volunteer).message)
        self.clock.value = self.example.starts
        self.assertEqual(
            self.attendance.check(self.actors["checker"], self.pool, token)["result"],
            "closed",
        )
        self.approve(review)
        self.assertEqual(self.reg.mine(self.actors["bob"])[0]["state"], "cancelled")
        with self.assertRaisesRegex(RuleError, "没有有效"):
            self.reg.credential(self.actors["alice"], first.id)
        inbox = self.accounts.inbox(self.actors["alice"])
        self.assertTrue(any("已取消" in row["content"] for row in inbox))
        self.assertEqual(
            self.insights.summary(self.actors["organizer"], self.event)["totals"][
                "registered"
            ],
            0,
        )

    def test_credential_scope_repeat_and_correction(self):
        booking = self.signup("alice")
        token = self.reg.credential(self.actors["alice"], booking.id)["token"]
        self.clock.value = self.example.starts
        checker = self.actors["checker"]
        self.assertEqual(
            self.attendance.check(checker, self.volunteer, token)["result"],
            "wrong_pool",
        )
        self.assertEqual(
            self.attendance.check(checker, self.pool, token)["result"], "accepted"
        )
        self.assertEqual(
            self.attendance.check(checker, self.pool, token)["result"], "duplicate"
        )
        with self.assertRaisesRegex(RuleError, "已签到"):
            self.reg.cancel(self.actors["alice"], booking.id)
        self.attendance.correct(checker, booking.id, "误扫凭证")
        self.assertEqual(
            self.attendance.check(checker, self.pool, token)["result"], "accepted"
        )

    def test_revoking_assignment_stops_checkin(self):
        self.events.revoke_checker(self.actors["organizer"], self.event, "checker")
        with self.assertRaisesRegex(RuleError, "检票权限"):
            self.attendance.check(self.actors["checker"], self.pool, "unknown")
        found = self.insights.logs(self.actors["admin"], action="checkin_rejected")
        self.assertEqual(found[0]["result"], "rejected")

    def test_post_event_absence_and_export_exclude_waitlisted(self):
        self.signup("alice")
        second = self.signup("bob")
        self.reg.join_waitlist(self.actors["bob"], second.id)
        self.clock.value = self.example.ends
        summary = self.insights.summary(self.actors["organizer"], self.event)["totals"]
        self.assertEqual((summary["registered"], summary["absent"]), (1, 1))
        output = self.work / "名单.csv"
        self.assertEqual(
            self.insights.export(self.actors["organizer"], self.event, output), 1
        )
        data = output.read_text(encoding="utf-8-sig")
        self.assertIn("DEMO001", data)
        self.assertIn("缺席", data)
        self.assertNotIn("DEMO002", data)

    def test_appeal_reversal_allows_new_signup(self):
        penalty = self.discipline.issue(self.actors["admin"], "alice", "核对的违规记录")
        self.assertIn("不能报名", self.signup("alice", "banned").message)
        appeal = self.discipline.appeal(self.actors["alice"], penalty, "请求重新核对")
        self.assertEqual(
            self.discipline.appeal(self.actors["alice"], penalty, "重复"), appeal
        )
        self.discipline.decide(self.actors["admin"], appeal, True, "复核后撤销")
        self.assertEqual(self.signup("alice", "unbanned").state, "registered")

    def test_snapshot_restores_registration_and_credential(self):
        booking = self.signup("alice")
        self.insights.backup(self.actors["admin"], self.work / "backup.sqlite3")
        restored = Registrations(Database(self.work / "backup.sqlite3", self.clock))
        expected = self.reg.credential(self.actors["alice"], booking.id)
        self.assertEqual(
            restored.credential(self.actors["alice"], booking.id), expected
        )


if __name__ == "__main__":
    unittest.main()
