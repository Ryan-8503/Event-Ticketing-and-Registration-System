"""Synthetic fixture data and a deterministic walkthrough of the main flows."""

from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from .accounts import Accounts
from .attendance import Attendance
from .db import Database
from .discipline import Discipline
from .domain import ReviewKind, Role, RuleError, show_time
from .events import Events
from .insights import Insights
from .registration import Registrations

DEMO_PASSWORD = "Demo2026!"
FIXTURES = (
    ("reviewer", Role.REVIEWER, "初审学生", "", ""),
    ("organizer", Role.ORGANIZER, "活动组织者", "", ""),
    ("checker", Role.CHECKER, "活动检票员", "", ""),
    ("alice", Role.PARTICIPANT, "示例学生甲", "DEMO001", "示例学院"),
    ("bob", Role.PARTICIPANT, "示例学生乙", "DEMO002", "示例学院"),
    ("carol", Role.PARTICIPANT, "示例学生丙", "DEMO003", "示例学院"),
)


@dataclass(frozen=True, slots=True)
class Sample:
    event_id: int
    pool_id: int
    standby_id: int
    starts: int
    ends: int


class DemoClock:
    def __init__(self, value):
        self.value = value

    def __call__(self):
        return self.value


def seed(db):
    accounts = Accounts(db)
    events = Events(db)
    accounts.bootstrap("admin", DEMO_PASSWORD, "复审老师")
    admin = accounts.login("admin", DEMO_PASSWORD)
    for account, role, name, student_no, college in FIXTURES:
        accounts.create(admin, account, DEMO_PASSWORD, role, name, student_no, college)
    organizer = accounts.login("organizer", DEMO_PASSWORD)
    reviewer = accounts.login("reviewer", DEMO_PASSWORD)
    now = db.clock()
    event_id = events.create(
        organizer,
        "校园摄影分享会",
        "社团交流",
        "免费展映与作品交流",
        "仙林校区活动中心",
        "inside",
    )
    starts, ends = now + 7200, now + 10800
    session_id = events.add_session(
        organizer, event_id, "下午场", starts, ends, now + 3600, now + 5400, now + 5100
    )
    normal = events.add_category(organizer, event_id, "普通报名")
    volunteer = events.add_category(organizer, event_id, "志愿者")
    events.add_conflict(organizer, event_id, normal, volunteer)
    events.add_ticket(organizer, event_id, "免费电子票")
    pool_id = events.add_pool(organizer, session_id, normal, 1)
    standby_id = events.add_pool(organizer, session_id, volunteer, 2)
    events.assign_checker(organizer, event_id, "checker")
    review_id = events.submit(organizer, event_id, ReviewKind.PUBLISH)
    events.decide(reviewer, review_id, True)
    events.decide(admin, review_id, True)
    return Sample(event_id, pool_id, standby_id, starts, ends)


def announce(sample):
    print(f"演示活动 #{sample.event_id} 已发布，版本 1。")
    print(f"普通池 #{sample.pool_id} 名额 1，志愿者池 #{sample.standby_id} 名额 2。")
    print(f"示例活动开场：{show_time(sample.starts)}。")
    print("可登录：admin、reviewer、organizer、checker、alice、bob、carol")
    print(f"演示账号共用密码：{DEMO_PASSWORD}")


def walkthrough():
    with TemporaryDirectory(prefix="campus_demo_") as work:
        clock = DemoClock(1_800_000_000)
        db = Database(Path(work) / "walkthrough.sqlite3", clock)
        db.initialize()
        sample = seed(db)
        accounts = Accounts(db)
        reg = Registrations(db)
        attendance = Attendance(db)
        insights = Insights(db)
        discipline = Discipline(db)
        people = {
            name: accounts.login(name, DEMO_PASSWORD)
            for name in ("alice", "bob", "carol", "checker", "organizer", "admin")
        }
        alice, bob, carol = (people[name] for name in ("alice", "bob", "carol"))
        first = reg.apply(alice, sample.pool_id, 1, "alice-1")
        replay = reg.apply(alice, sample.pool_id, 1, "alice-1")
        second = reg.apply(bob, sample.pool_id, 1, "bob-1")
        print(f"1. 两级审核通过；甲 {first.state}；重复提交仍为记录 #{replay.id}")
        print(
            f"2. 乙满额时状态 {second.state}；本人同意后 {reg.join_waitlist(bob, second.id).state}"
        )
        reg.cancel(alice, first.id)
        offered = reg.queue(people["organizer"], sample.pool_id)
        print(
            f"3. 甲取消，乙获递补机会，保留名额={offered['held']}, 剩余={offered['available']}"
        )
        confirmed = reg.confirm(bob, second.id)
        print(f"4. 乙确认：{confirmed.state}，颁发有效凭证")
        reg.apply(carol, sample.standby_id, 1, "carol-1")
        token = reg.credential(bob, second.id)["token"]
        clock.value = sample.starts
        checked = attendance.check(people["checker"], sample.pool_id, token)
        duplicate = attendance.check(people["checker"], sample.pool_id, token)
        print(f"5. 首次验票 {checked['result']}，第二次 {duplicate['result']}")
        clock.value = sample.ends
        totals = insights.summary(people["organizer"], sample.event_id)["totals"]
        print(
            f"6. 结算：报名={totals['registered']}，到场={totals['arrived']}，缺席={totals['absent']}"
        )
        path = Path(work) / "roster.csv"
        count = insights.export(people["organizer"], sample.event_id, path)
        print(f"7. 导出名单：{count} 条")
        penalty = discipline.issue(people["admin"], "alice", "演示：管理员完成事实核对")
        appeal = discipline.appeal(alice, penalty, "演示：附新的事实依据")
        result = discipline.decide(people["admin"], appeal, True, "演示：撤销处罚")
        print(f"8. 处罚申诉：{result}")
        if first.id != replay.id or confirmed.state != "registered":
            raise RuleError("演示流程校验失败")
        if (totals["registered"], totals["arrived"], totals["absent"]) != (2, 1, 1):
            raise RuleError("演示统计校验失败")
